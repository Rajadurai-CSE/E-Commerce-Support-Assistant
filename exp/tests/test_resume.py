"""Offline regression checks for preserved progress and request-free resume checks."""

import contextlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PIPELINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PIPELINE))

import run_dataset as dataset
from run_paths import run_directory


class ResumeTests(unittest.TestCase):
    def test_run_name_cannot_escape_runs_directory(self):
        for name in ["../outside", "..", "C:/outside", "all-policies/other"]:
            with self.assertRaises(ValueError):
                run_directory(name)

    def test_cache_only_miss_cannot_construct_a_client(self):
        with tempfile.TemporaryDirectory(dir=PIPELINE) as temporary:
            with patch.object(dataset, "DATA", Path(temporary)), patch.object(dataset, "CACHE_ONLY", True), \
                    patch.object(dataset, "get_llm", side_effect=AssertionError("Network path reached")):
                with self.assertRaises(dataset.CacheMiss):
                    dataset.ask("not-cached", "prompt", {}, dataset.Generation)
                self.assertEqual(list(Path(temporary).rglob("*")), [])

    def test_interrupted_resume_keeps_all_previous_labels(self):
        source = run_directory("all-policies")
        with tempfile.TemporaryDirectory(dir=PIPELINE) as temporary:
            run = Path(temporary)
            (run / "data").mkdir()
            shutil.copytree(source / "prompts", run / "prompts")
            for name in ["snapshot.json", "questions.json", "pools.json", "annotations.json", "manifest.json"]:
                shutil.copy2(source / "data" / name, run / "data" / name)
            before = json.loads((run / "data/annotations.json").read_text(encoding="utf-8"))
            by_question = {row["question_id"]: row for row in before["annotations"]}
            calls = 0

            def succeed_once_then_fail(name, questions, *args):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return [by_question[q["question_id"]] for q in questions]
                raise RuntimeError("Simulated interruption before unfinished work completes")

            with patch.object(dataset, "HERE", run), patch.object(dataset, "DATA", run / "data"), \
                    patch.object(dataset, "PROMPTS", run / "prompts"), patch.object(dataset, "CACHE_ONLY", False), \
                    patch.object(dataset, "MODEL", before["model"]), patch.object(dataset, "USE_COMPACT", True), \
                    patch.object(dataset, "label_group", side_effect=succeed_once_then_fail), \
                    patch.object(dataset, "get_llm", side_effect=AssertionError("Network path reached")), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(ValueError):
                    dataset.annotate(1)
            after = json.loads((run / "data/annotations.json").read_text(encoding="utf-8"))
            self.assertEqual(after["annotations"], before["annotations"])


if __name__ == "__main__":
    unittest.main()
