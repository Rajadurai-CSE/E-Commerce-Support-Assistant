"""Freeze prior probes and build a self-contained GPU Colab notebook, without model downloads."""

import ast
import hashlib
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def main():
    def literal(text):
        # Adjacent Python literals preserve exact embedded data without giant lines.
        return (
            "(\n"
            + "".join("    " + repr(text[i : i + 40]) + "\n" for i in range(0, len(text), 40))
            + ")"
        )

    source = ROOT / "evaluations/retrieval"
    probes = json.loads((source / "reranker-investigation.json").read_text(encoding="utf-8"))
    trace = json.loads((source / "returns-paraphrase-trace.json").read_text(encoding="utf-8"))
    models = json.loads((HERE / "models.json").read_text(encoding="utf-8"))
    models = [{key: row[key] for key in ("name", "model_id", "revision")} for row in models]
    assert len(models) == 4 and all(re.fullmatch("[a-f0-9]{40}", row["revision"]) for row in models)
    inputs = {
        "version": 1,
        "intent_family": "return-eligibility",
        "target_chunk_id": trace["candidates"][0]["chunk_id"],
        "query_variants": [
            {key: row[key] for key in ("id", "query", "intervention")}
            for row in probes["query_variants_same_original_passage"]
        ],
        "passage_variants": [
            {key: row[key] for key in ("id", "passage", "intervention")}
            for row in probes["passage_variants_same_original_query"]
        ],
        "candidates": [
            {key: row[key] for key in ("chunk_id", "heading_path", "content")}
            for row in trace["candidates"]
        ],
        "source_sha256": {
            name: hashlib.sha256((source / name).read_bytes()).hexdigest()
            for name in ("reranker-investigation.json", "returns-paraphrase-trace.json")
        },
    }
    assert len(inputs["query_variants"]) == 9 and len(inputs["passage_variants"]) == 8
    (HERE / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n", encoding="utf-8")
    cells = []

    def markdown(text):
        cells.append({"cell_type": "markdown", "metadata": {}, "source": text.strip() + "\n"})

    def code(text):
        ast.parse(text)
        cells.append(
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": None,
                "outputs": [],
                "source": text.strip() + "\n",
            }
        )

    markdown("""# Controlled reranker comparison on Colab

Prepared notebook; results appear only after execution. Run all on CPU, or select a T4 GPU
if one is available. The completed comparison used Colab CPU because GPU allocation failed.
The four pinned models are MiniLM L6 (baseline), MiniLM L12, Mixedbread XSmall and BGE Base.
The experiment freezes exactly the previous nine customer-query variants, eight passage variants,
and nine original candidate passages. Inputs are embedded; no second upload, database, secret,
Hugging Face login, Gemini call, training or paid runtime is needed. Public model weights are
downloaded into the temporary Colab runtime; they are not included in the result export.

This is a sensitivity investigation of **one intent family**, not a general benchmark. Some
variants change category or eligibility information, and are not equivalent paraphrases.
We compare ranks, within-model score changes and latency. Raw scores and a universal zero
cutoff cannot be used to compare calibrated confidence across different rerankers.
The live application, policy sources and embedding index are not changed.
""")
    markdown("## 1. Install experiment packages, preserving Colab's CUDA PyTorch")
    code("""import subprocess
import sys
subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet",
    "transformers==4.57.6", "huggingface-hub==0.36.2",
    "safetensors==0.6.2", "sentencepiece==0.2.1"])
print("Dependencies ready; existing CUDA-enabled PyTorch retained.")
""")
    markdown("## 2. Runtime configuration and frozen inputs")
    code(
        """import json
from datetime import UTC, datetime
from pathlib import Path
import torch

REQUIRE_GPU = False  # Set True only when a GPU is required and available.
BATCH_SIZE = 8
TIMING_REPEATS = 7
if REQUIRE_GPU and not torch.cuda.is_available():
    raise RuntimeError("Choose Runtime > Change runtime type > T4 GPU, then Run all.")
RUN = Path("/content") / ("reranker-comparison-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ"))
print({"gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
       "torch": torch.__version__, "output": str(RUN)})
"""
        + f"\nINPUTS = json.loads{literal(json.dumps(inputs))}\n"
        + f"MODELS = json.loads{literal(json.dumps(models))}\n"
        + 'print({"models": [x["name"] for x in MODELS], '
        '"query_variants": len(INPUTS["query_variants"]), '
        '"passage_variants": len(INPUTS["passage_variants"]), '
        '"fixed_candidates": len(INPUTS["candidates"])})\n'
    )
    markdown(
        "## 3. Reproducible scoring and reporting code\n\n"
        "All executable helper code is embedded below."
    )
    runner_source = (HERE / "experiment.py").read_text(encoding="utf-8")
    code(runner_source.split('"""', 2)[2].lstrip())
    markdown("""## 4. Run all four models sequentially

All models use float32, the same full query/passage strings and batch size eight. GPU timing
is synchronized when CUDA is available. Overflows are rejected instead of truncated.
Two warmups precede seven timing
repeats. Each completed model is saved immediately. Downloads and model loading are timed
separately. GPU measurements must not be compared directly with earlier CPU latency.
""")
    code(
        "RUN.mkdir(parents=True, exist_ok=True)\n"
        f"(RUN / 'experiment.py').write_text({literal(runner_source)}, encoding='utf-8')\n"
        + """REPORT = run_comparison(INPUTS, MODELS, RUN, batch_size=BATCH_SIZE,
                        repeats=TIMING_REPEATS, require_gpu=REQUIRE_GPU)
"""
    )
    markdown("## 5. Compare ranks, timing and wording sensitivity")
    code("""import pandas as pd
display(pd.read_csv(RUN / "summary.csv"))
query_scores = pd.read_csv(RUN / "query-variants.csv")
display(query_scores.pivot(index="id", columns="model", values="target_raw_logit"))
display(query_scores.pivot(index="id", columns="model", values="target_rank"))
print("Raw logits are model-specific diagnostics. "
      "Rank stability on one intent does not establish general accuracy.")
""")
    markdown("""## 6. Download the reports

The ZIP contains JSON, CSVs, frozen inputs/model pins, environment details and this experiment's
code. It excludes model weights, caches and credentials. Also save the executed notebook using
File > Download > Download .ipynb. Retain the Colab GPU name when comparing latency.
""")
    code("""import shutil
from google.colab import files
archive = shutil.make_archive(str(RUN), "zip", RUN)
print("Report archive:", archive)
files.download(archive)
""")
    for i, cell in enumerate(cells):
        cell["id"] = f"rerank-compare-{i:02d}"
    notebook = {
        "nbformat": 4,
        "nbformat_minor": 5,
        "cells": cells,
        "metadata": {
            "colab": {"name": "reranker_comparison.ipynb", "provenance": []},
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
    }
    destination = HERE / "reranker_comparison.ipynb"
    destination.write_text(
        json.dumps(notebook, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    print(f"Built {destination.name}: {len(cells)} cells, all Python cells parsed")


if __name__ == "__main__":
    main()
