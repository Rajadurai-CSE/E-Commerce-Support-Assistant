"""Offline validation of a frozen run, its saved labels, and optional Excel export."""

import argparse
import hashlib
import json
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter

from run_paths import run_directory


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def check_no_answers(value):
    if isinstance(value, dict):
        assert not {"reference_answer", "proposed_reference_answer", "reference_answer_status",
                    "review_status"}.intersection(value), "Unexpected answer or review fields"
        for child in value.values():
            check_no_answers(child)
    elif isinstance(value, list):
        for child in value:
            check_no_answers(child)


def check_workbook(path, questions, labels, chunks):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    expected = [["Question ID", "Source section", "Source chunk ID", "Question", "Question type"],
                ["Question ID", "Chunk ID", "Chunk text", "LLM relevance", "Reason and evidence"]]
    values = [[[q["question_id"], q["source_heading"], q["source_chunk_id"], q["question"],
                q["question_type"]] for q in questions], []]
    for question in questions:
        for judgment in sorted(labels[question["question_id"]]["judgments"],
                               key=lambda row: (-row["relevance"], chunks[row["chunk_id"]]["alias"])):
            quote = judgment["evidence_quote"]
            reason = judgment["reason"] + ("\n\nEvidence: “" + quote + "”" if quote else "")
            values[1].append([question["question_id"], judgment["chunk_id"],
                              chunks[judgment["chunk_id"]]["content"], str(judgment["relevance"]), reason])
    with zipfile.ZipFile(path) as archive:
        book = ET.fromstring(archive.read("xl/workbook.xml"))
        names = [row.attrib["name"] for row in book.findall("m:sheets/m:sheet", ns)]
        assert names == ["Questions", "Evidence"]
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(row.itertext()) for row in
                       ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", ns)]

        def value(cell):
            node = cell.find("m:v", ns)
            if cell.attrib.get("t") == "s":
                return strings[int(node.text)]
            if cell.attrib.get("t") == "inlineStr":
                return "".join(cell.find("m:is", ns).itertext())
            return node.text if node is not None else None

        for index in [0, 1]:
            sheet = ET.fromstring(archive.read(f"xl/worksheets/sheet{index + 1}.xml"))
            rows = sheet.findall("m:sheetData/m:row", ns)
            header = next(row for row in rows if row.attrib["r"] == "6")
            assert [value(cell) for cell in header] == expected[index]
            data_rows = [row for row in rows if int(row.attrib["r"]) >= 7]
            assert len(data_rows) == len(values[index])
            for row, expected_row in zip(data_rows, values[index], strict=True):
                cells = {cell.attrib["r"]: value(cell) for cell in row}
                assert [cells.get(f"{column}{row.attrib['r']}") for column in "ABCDE"] == expected_row
            assert not sheet.findall(".//m:c[@t='e']", ns)
    return {"sheets": names, "excel_data_rows": [len(rows) for rows in values],
            "excel_values_match_source_records": True}


def verify(run, allow_incomplete=False, workbook=None):
    data = run / "data"

    def read(name):
        return json.loads((data / name).read_text(encoding="utf-8"))

    snapshot, generated, pooled, annotations, manifest, embeddings = [read(name) for name in [
        "snapshot.json", "questions.json", "pools.json", "annotations.json", "manifest.json", "embeddings.json"
    ]]
    assert manifest["human_review_required"] is False and manifest["reference_answers"] is False
    assert manifest["generation_model"] == generated["model"]
    assert manifest["annotation_model"] == annotations["model"]
    assert len({item["snapshot_id"] for item in [snapshot, generated, pooled, annotations, manifest, embeddings]}) == 1
    assert digest(snapshot["chunks"]) == snapshot["corpus_sha256"]
    assert digest(generated["questions"]) == generated["question_set_sha256"]
    assert len({item["question_set_sha256"] for item in [generated, pooled, annotations, manifest]}) == 1
    for name, expected_hash in manifest["prompt_sha256"].items():
        assert hashlib.sha256((run / "prompts" / name).read_bytes()).hexdigest() == expected_hash, name
    chunks = {chunk["chunk_id"]: chunk for chunk in snapshot["chunks"]}
    assert len(chunks) == len(snapshot["chunks"]) == len(embeddings["vectors"])
    assert len({len(vector) for vector in embeddings["vectors"]}) == 1
    questions = generated["questions"]
    by_question = {q["question_id"]: q for q in questions}
    assert len(by_question) == len(questions) == len(chunks) * 6
    coverage = Counter(q["source_chunk_id"] for q in questions)
    assert set(coverage) == set(chunks) and set(coverage.values()) == {6}
    for chunk_id in chunks:
        assert Counter(q["question_type"] for q in questions if q["source_chunk_id"] == chunk_id) == {
            "direct": 2, "paraphrase": 2, "scenario": 2}
    for question in questions:
        assert question["evidence_quotes"]
        assert all(quote and quote in chunks[question["source_chunk_id"]]["content"] for quote in question["evidence_quotes"])
    check_no_answers(generated)
    check_no_answers(annotations)
    pools = {row["question_id"]: row for row in pooled["pools"]}
    labels = {row["question_id"]: row for row in annotations["annotations"]}
    assert len(pools) == len(pooled["pools"]) == len(questions)
    assert set(pools) == set(by_question) and set(labels) <= set(by_question)
    assert len(labels) == len(annotations["annotations"])
    pending = sorted(set(by_question) - set(labels))
    if not allow_incomplete or manifest["status"] == "complete_llm_labeled":
        assert not pending, "Annotation incomplete; use --allow-incomplete to validate saved progress"
    grade_counts, labeled_pairs, total_pairs = Counter(), 0, 0
    for question in questions:
        qid = question["question_id"]
        pool = pools[qid]
        candidates = pool["candidate_ids"]
        assert question["source_chunk_id"] in candidates
        assert len(candidates) == len(set(candidates)) and set(candidates) <= set(chunks)
        assert pool["unjudged_chunk_count"] == len(chunks) - len(candidates)
        total_pairs += len(candidates)
        if qid not in labels:
            continue
        judgments = labels[qid]["judgments"]
        assert len(judgments) == len(candidates) and {j["chunk_id"] for j in judgments} == set(candidates)
        for judgment in judgments:
            assert type(judgment["relevance"]) is int and judgment["relevance"] in [0, 1, 2]
            quote = judgment["evidence_quote"]
            assert not quote or quote in chunks[judgment["chunk_id"]]["content"]
            assert judgment["relevance"] != 2 or quote
            grade_counts[str(judgment["relevance"])] += 1
        labeled_pairs += len(judgments)
    if not pending:
        assert labeled_pairs == manifest["evidence_pair_count"]
    checkpoint_questions = set()
    checkpoint_files = list((data / "completed_batches" / annotations["model"].replace("/", "-")).glob("*.json"))
    for path in checkpoint_files:
        checkpoint = json.loads(path.read_text(encoding="utf-8"))
        for row in checkpoint["annotations"]:
            assert row == labels[row["question_id"]], f"Checkpoint differs from labels: {path.name}"
            checkpoint_questions.add(row["question_id"])
    assert checkpoint_questions == set(labels), "Saved labels must all have resumable completed checkpoints"
    report = {"run": run.name, "snapshot_id": snapshot["snapshot_id"], "policies": manifest["policy_count"],
              "source_chunks": len(chunks), "questions": len(questions), "labeled_questions": len(labels),
              "pending_questions": len(pending), "labeled_pairs": labeled_pairs, "pooled_pairs": total_pairs,
              "completed_checkpoint_files": len(checkpoint_files), "label_counts": dict(grade_counts),
              "all_evidence_quotes_exact": True, "label_provenance": "LLM-generated",
              "ragas_retrieval_metrics_run": False}
    migration = run / "migration.json"
    if migration.exists():
        preserved = json.loads(migration.read_text(encoding="utf-8"))["preserved_files"]
        # Core run files legitimately change when labeling resumes; use this check
        # once during consolidation, not as a permanent freeze of run progress.
        report["migration_inventory_files"] = len(preserved)
    if workbook:
        assert not pending, "Cannot validate a final workbook while labels are incomplete"
        report.update(check_workbook(run / workbook, questions, labels, chunks))
    (data / "verification.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", default="all-policies")
    parser.add_argument("--allow-incomplete", action="store_true")
    parser.add_argument("--workbook", help="Optional workbook filename inside the run directory")
    args = parser.parse_args()
    print(json.dumps(verify(run_directory(args.run), args.allow_incomplete, args.workbook), indent=2))
