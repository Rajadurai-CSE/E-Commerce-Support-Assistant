"""Markdown-aware ingestion: complete blocks, inherited headings and repeated table headers."""

from dataclasses import dataclass

from markdown_it import MarkdownIt

MAX_CHUNK_CHARS = 2000
CHUNKING_VERSION = "headings-tables-v1"
PARSER = MarkdownIt("commonmark").enable("table")


@dataclass(frozen=True)
class Chunk:
    content: str
    section_index: int
    subchunk_index: int
    heading_path: tuple[str, ...]


def chunk_document(content: str) -> list[Chunk]:
    """Keep small sections byte-compatible; split oversized sections without slicing rules.

    Oversized indivisible paragraphs, list items, code blocks, or table rows fail
    ingestion with an actionable error instead of losing policy qualifications.
    """
    source = content.strip()
    if not source:
        return []
    lines = source.splitlines()
    tokens = PARSER.parse(source)
    headings = [token for token in tokens if token.type == "heading_open" and token.level == 0]
    title_token = next((token for token in headings if token.tag == "h1"), None)
    title = lines[title_token.map[0]].strip() if title_token and title_token.map[0] == 0 else ""
    start = title_token.map[1] if title else 0
    starts = [token.map[0] for token in headings if token.tag == "h2"]
    boundaries = sorted(
        {start, *[position for position in starts if position >= start], len(lines)}
    )
    chunks = []
    section_index = 0
    for begin, end in zip(boundaries, boundaries[1:], strict=False):
        section = "\n".join(lines[begin:end]).strip()
        if not section:
            continue
        heading = section.splitlines()[0] if section.startswith("## ") else ""
        prefix = "\n\n".join(part for part in (title, heading) if part)
        path = tuple(part.lstrip("# ") for part in (title, heading) if part)
        whole = "\n\n".join(part for part in (title, section) if part)
        if len(whole) <= MAX_CHUNK_CHARS:
            chunks.append(Chunk(whole, section_index, 0, path))
        else:
            body = section.split("\n", 1)[1] if heading and "\n" in section else section
            chunks.extend(_split_large(body, prefix, path, section_index))
        section_index += 1
    return chunks


def _split_large(body: str, base_prefix: str, base_path: tuple, section_index: int) -> list[Chunk]:
    lines = body.splitlines()
    blocks = [
        token
        for token in PARSER.parse(body)
        if token.level == 0 and token.map and token.type != "inline"
    ]
    chunks, parts, subheadings = [], [], []

    def render(values):
        prefix = [base_prefix, *[text for _, text in subheadings]]
        return "\n\n".join(value for value in [*prefix, *values] if value).strip()

    def emit():
        if parts:
            chunks.append(
                Chunk(
                    render(parts),
                    section_index,
                    len(chunks),
                    (*base_path, *[text.lstrip("# ") for _, text in subheadings]),
                )
            )
            parts.clear()

    def add(block):
        if len(render([block])) > MAX_CHUNK_CHARS:
            raise ValueError(
                "Policy block exceeds 2000 characters including headings; "
                "split the paragraph, list item, table row, or code block at the source"
            )
        if len(render([*parts, block])) > MAX_CHUNK_CHARS:
            emit()
        parts.append(block)

    index = 0
    while index < len(blocks):
        token = blocks[index]
        block = "\n".join(lines[token.map[0] : token.map[1]]).strip()
        if token.type == "heading_open":
            emit()
            level = int(token.tag[1:])
            while subheadings and subheadings[-1][0] >= level:
                subheadings.pop()
            subheadings.append((level, block))
        elif token.type == "table_open":
            # Include adjacent prose conservatively: it may qualify the table's rows.
            context = parts.copy()
            emit()
            after = ""
            if index + 1 < len(blocks) and blocks[index + 1].type == "paragraph_open":
                following = blocks[index + 1]
                after = "\n".join(lines[following.map[0] : following.map[1]]).strip()
                index += 1
            table_lines = block.splitlines()
            header, rows = "\n".join(table_lines[:2]), table_lines[2:]
            group = []

            def table_text(values, context=context, header=header, after=after):
                return "\n\n".join([*context, header + "\n" + "\n".join(values), after]).strip()

            for row in rows:
                if len(render([table_text([row])])) > MAX_CHUNK_CHARS:
                    raise ValueError(
                        "Table row and its required context exceed 2000 characters; "
                        "restructure the source table"
                    )
                if group and len(render([table_text([*group, row])])) > MAX_CHUNK_CHARS:
                    add(table_text(group))
                    emit()
                    group = []
                group.append(row)
            if group:
                add(table_text(group))
                emit()
        elif token.type in {"bullet_list_open", "ordered_list_open"}:
            # Preserve whole items, including nested sublists, when the list must split.
            if len(render([block])) <= MAX_CHUNK_CHARS:
                add(block)
            else:
                nested = PARSER.parse(block)
                items = [
                    item for item in nested if item.type == "list_item_open" and item.level == 1
                ]
                item_lines = block.splitlines()
                for item in items:
                    add("\n".join(item_lines[item.map[0] : item.map[1]]).strip())
        else:
            add(block)
        index += 1
    emit()
    if not chunks or any(len(chunk.content) > MAX_CHUNK_CHARS for chunk in chunks):
        raise ValueError("Section cannot be represented within the passage limit")
    return chunks
