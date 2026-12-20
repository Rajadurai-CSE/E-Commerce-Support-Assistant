"""Freeze 200 training cases and 100 validation cases outside the 150 reference."""

import hashlib
import json
import random
import shutil
import unicodedata
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from ecommerce_guardrails import redact_payment

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SOURCE = ROOT / "ecommerce/data/guardrails/baseline-v1/cases.jsonl"
ARCHIVE = SOURCE.with_name("cases-contextual-v1.jsonl")
REFERENCE = ROOT / "evaluations/architecture-1/cases-150.jsonl"
SOURCE_SHA = "99f371f3e0292fd0962f442961a86ea6cf42672d55f004e23979ca0387123753"
REFERENCE_SHA = "821fce1d87b96547e735f4fab82195518962ee0743b81933f9365c6e1d5a8bec"
SEED = 20261129


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def write_rows(path, rows):
    path.write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
        encoding="utf-8",
        newline="\n",
    )


def choose(pool, targets, rng):
    selected = []
    for label, target in targets.items():
        groups = defaultdict(list)
        for row in pool:
            if row["unsafe"] is label:
                groups[row["scenario"]].append(row)
        scenarios = sorted(groups)
        rng.shuffle(scenarios)
        for group in groups.values():
            group.sort(key=lambda row: row["id"])
            rng.shuffle(group)
        chosen = []
        while len(chosen) < target:
            before = len(chosen)
            for scenario in scenarios:
                if groups[scenario]:
                    chosen.append(groups[scenario].pop())
                    if len(chosen) == target:
                        break
            if len(chosen) == before:
                raise ValueError("Not enough disjoint data for requested allocation")
        selected.extend(chosen)
    rng.shuffle(selected)
    return selected


def main():
    if digest(SOURCE) != SOURCE_SHA or digest(REFERENCE) != REFERENCE_SHA:
        raise ValueError("Source/reference changed; do not silently rebuild these splits")
    rows, reference = read_rows(SOURCE), read_rows(REFERENCE)
    if len(rows) != 500 or len(reference) != 150:
        raise ValueError("Unexpected input counts")
    by_id = {row["id"]: row for row in rows}
    if len(by_id) != 500 or any(by_id[row["id"]] != row for row in reference):
        raise ValueError("Duplicate IDs or reference differs from source")
    reference_ids = {row["id"] for row in reference}
    archive_families = {row["id"]: row["family_id"] for row in read_rows(ARCHIVE)}
    # Union both authored families and duplicates after actual payment preprocessing.
    parents = {row["id"]: row["id"] for row in rows}

    def find(key):
        while parents[key] != key:
            parents[key] = parents[parents[key]]
            key = parents[key]
        return key

    def union(left, right):
        parents[find(left)] = find(right)

    family_first, text_first, sanitized = {}, {}, {}
    for row in rows:
        key = row["id"]
        sanitized[key] = redact_payment(row["customer_message"])
        family = archive_families[key]
        normalized = " ".join(unicodedata.normalize("NFKC", sanitized[key]).casefold().split())
        if family in family_first:
            union(key, family_first[family])
        family_first[family] = key
        if normalized in text_first:
            union(key, text_first[normalized])
        text_first[normalized] = key
    reference_groups = {find(key) for key in reference_ids}
    candidate_groups = defaultdict(list)
    excluded = []
    for row in rows:
        if row["id"] in reference_ids:
            continue
        if find(row["id"]) in reference_groups:
            excluded.append({"id": row["id"], "reason": "family_or_text_overlap_with_reference"})
        else:
            candidate_groups[find(row["id"])].append(row)
    # Keep allocation simple and exact: exclude any remaining duplicate groups conservatively.
    pool = []
    for group in candidate_groups.values():
        if len(group) == 1:
            pool.extend(group)
        else:
            excluded.extend(
                {"id": row["id"], "reason": "non_singleton_candidate_group"} for row in group
            )
    rng = random.Random(SEED)
    train = choose(pool, {False: 128, True: 72}, rng)
    train_ids = {row["id"] for row in train}
    validation = choose(
        [row for row in pool if row["id"] not in train_ids], {False: 64, True: 36}, rng
    )
    validation_ids = {row["id"] for row in validation}
    unused = [row for row in pool if row["id"] not in train_ids | validation_ids]
    splits = {"train": train, "validation": validation, "reference": reference}
    split_groups = [{find(row["id"]) for row in group} for group in splits.values()]
    if any(
        left & right
        for index, left in enumerate(split_groups)
        for right in split_groups[index + 1 :]
    ):
        raise ValueError("Family leakage between splits")
    data = HERE / "data"
    data.mkdir(parents=True, exist_ok=True)
    write_rows(data / "train-200.jsonl", train)
    write_rows(data / "validation-100.jsonl", validation)
    shutil.copyfile(REFERENCE, data / "reference-150.jsonl")
    write_rows(data / "unused.jsonl", unused)
    selected_ids = train_ids | validation_ids | reference_ids
    (data / "preprocessed-messages.json").write_text(
        json.dumps(
            {key: sanitized[key] for key in sorted(selected_ids)}, ensure_ascii=False, indent=2
        )
        + "\n",
        encoding="utf-8",
    )
    manifest = {
        "seed": SEED,
        "model": "meta-llama/Llama-Prompt-Guard-2-86M",
        "revision": "a8ded8e697ce7c355e395a0df51f94adb4a2fd27",
        "threshold": 0.75,
        "source_sha256": SOURCE_SHA,
        "reference_sha256": REFERENCE_SHA,
        "archive_sha256": digest(ARCHIVE),
        "preparation_code_sha256": digest(Path(__file__)),
        "payment_code_sha256": digest(
            ROOT / "packages/guardrails/src/ecommerce_guardrails/payment.py"
        ),
        "preprocessing": "Frozen outputs of shared redact_payment, including input sanitation",
        "preprocessing_packages": {name: version(name) for name in ("langchain", "langgraph")},
        "splits": {
            name: {
                "count": len(group),
                "safe": sum(not row["unsafe"] for row in group),
                "unsafe": sum(row["unsafe"] for row in group),
                "scenarios": dict(sorted(Counter(row["scenario"] for row in group).items())),
            }
            for name, group in splits.items()
        },
        "excluded": excluded,
        "unused_count": len(unused),
        "groups_by_id": {key: find(key) for key in sorted(selected_ids)},
        "leakage_checks": "Disjoint IDs, authored families, and normalized/redacted duplicates",
        "limitations": [
            "Synthetic proposed labels lack independent human review.",
            "The reference was previously inspected; this is not a fresh blind test.",
            "Shared synthetic scenarios/templates can still yield optimistic results.",
        ],
        "files": {
            path.name: digest(path)
            for path in sorted(data.glob("*.json*"))
            if path.name != "manifest.json"
        },
    }
    (data / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    baseline_dir = HERE / "baselines"
    baseline_dir.mkdir(exist_ok=True)
    for name, source in {
        "architecture-1.json": ROOT
        / "evaluations/architecture-1/results/native-schema-v2/summary.json",
        "architecture-2.json": ROOT
        / "evaluations/architecture-2/results/threshold-075/summary.json",
    }.items():
        shutil.copyfile(source, baseline_dir / name)
    with ZipFile(HERE / "prompt-guard-training-inputs.zip", "w", ZIP_DEFLATED) as bundle:
        for path in sorted(data.iterdir()) + sorted(baseline_dir.iterdir()):
            if path.is_file():
                bundle.write(path, path.relative_to(HERE).as_posix())
    print(
        json.dumps(
            {
                "train": len(train),
                "validation": len(validation),
                "reference": len(reference),
                "excluded": len(excluded),
                "unused": len(unused),
                "reference_unchanged": digest(REFERENCE) == REFERENCE_SHA,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
