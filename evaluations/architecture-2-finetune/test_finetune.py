"""Verify split isolation, long-message loss, and LoRA save/merge/reload on a tiny model."""

import ast
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import torch
from training_utils import aggregate_margin, make_windows, message_loss

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
EXTRA_DEPS = ROOT / ".cache/prompt-guard-finetune-deps"
if EXTRA_DEPS.exists():
    sys.path.insert(0, str(EXTRA_DEPS))


class FakeTokenizer:
    def __call__(self, text, **kwargs):
        return {"input_ids": list(range(len(text)))}

    def num_special_tokens_to_add(self, **kwargs):
        return 2

    def prepare_for_model(self, ids, **kwargs):
        return {"input_ids": [-1, *ids, -2]}


class FineTuneTests(unittest.TestCase):
    def test_split_ids_families_and_frozen_checksums(self):
        data = HERE / "data"
        manifest = json.loads((data / "manifest.json").read_text())
        groups, ids = [], []
        for name, count in [
            ("train-200.jsonl", 200),
            ("validation-100.jsonl", 100),
            ("reference-150.jsonl", 150),
        ]:
            rows = [
                json.loads(line) for line in (data / name).read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual(len(rows), count)
            ids.append({row["id"] for row in rows})
            groups.append({manifest["groups_by_id"][key] for key in ids[-1]})
        for collection in (groups, ids):
            for index, left in enumerate(collection):
                for right in collection[index + 1 :]:
                    self.assertFalse(left & right)
        for name, checksum in manifest["files"].items():
            self.assertEqual(hashlib.sha256((data / name).read_bytes()).hexdigest(), checksum)
        original = ROOT / "evaluations/architecture-1/cases-150.jsonl"
        self.assertEqual((data / "reference-150.jsonl").read_bytes(), original.read_bytes())

    def test_full_coverage_and_overlap(self):
        windows = [
            window["input_ids"][1:-1] for window in make_windows(FakeTokenizer(), "x" * 1200)
        ]
        self.assertEqual(len(windows), 3)
        self.assertEqual(windows[0][-64:], windows[1][:64])
        self.assertEqual(windows[1][-64:], windows[2][:64])
        self.assertEqual(set().union(*map(set, windows)), set(range(1200)))
        self.assertTrue(all(len(window) <= 510 for window in windows))

    def test_message_loss_does_not_label_all_windows_malicious(self):
        logits = torch.tensor([[1.0, -1.0], [0.0, 2.0]], requires_grad=True)
        margin = aggregate_margin(logits)
        self.assertTrue(torch.allclose(torch.sigmoid(margin), logits.softmax(-1)[:, 1].max()))
        message_loss(margin, True).backward()
        self.assertEqual(logits.grad[0].abs().sum().item(), 0)
        self.assertLess(logits.grad[1, 1].item(), 0)
        self.assertGreater(logits.grad[1, 0].item(), 0)

    def test_notebook_cells_parse_and_have_no_claimed_execution(self):
        notebook = json.loads(
            (HERE / "prompt_guard_86m_lora_200.ipynb").read_text(encoding="utf-8")
        )
        self.assertEqual(notebook["nbformat"], 4)
        for cell in notebook["cells"]:
            if cell["cell_type"] == "code":
                source = cell["source"]
                ast.parse(source if isinstance(source, str) else "".join(source))
                self.assertIsNone(cell["execution_count"])
                self.assertEqual(cell["outputs"], [])

    def test_lora_training_and_adapter_merge_roundtrip(self):
        from peft import LoraConfig, PeftModel, TaskType, get_peft_model
        from transformers import AutoModelForSequenceClassification, DebertaV2Config
        from transformers.models.deberta_v2.modeling_deberta_v2 import (
            DebertaV2ForSequenceClassification,
        )

        torch.manual_seed(7)
        config = DebertaV2Config(
            vocab_size=64,
            hidden_size=32,
            num_hidden_layers=2,
            num_attention_heads=4,
            intermediate_size=64,
            pooler_hidden_size=32,
            hidden_dropout_prob=0,
            attention_probs_dropout_prob=0,
            pooler_dropout=0,
            num_labels=2,
        )
        base = DebertaV2ForSequenceClassification(config)
        original = {key: value.clone() for key, value in base.state_dict().items()}
        base.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        adapter = get_peft_model(
            base,
            LoraConfig(
                task_type=TaskType.SEQ_CLS,
                r=2,
                lora_alpha=4,
                target_modules=["query_proj", "value_proj"],
                modules_to_save=["pooler", "classifier"],
                lora_dropout=0,
            ),
        )
        trainable = [parameter for parameter in adapter.parameters() if parameter.requires_grad]
        optimizer = torch.optim.AdamW(trainable, lr=1e-3)
        inputs = {
            "input_ids": torch.tensor([[2, 3, 4, 5]]),
            "attention_mask": torch.ones(1, 4, dtype=torch.long),
        }
        adapter.train()
        message_loss(aggregate_margin(adapter(**inputs).logits), True).backward()
        self.assertTrue(
            any(
                parameter.grad is not None and parameter.grad.abs().sum() > 0
                for name, parameter in adapter.named_parameters()
                if "lora_B" in name
            )
        )
        optimizer.step()
        adapter.eval()
        with torch.inference_mode():
            expected = adapter(**inputs).logits
        cache = ROOT / ".cache"
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            path = Path(directory).resolve()
            self.assertTrue(path.is_relative_to(cache.resolve()))
            adapter.save_pretrained(path / "adapter", safe_serialization=True)
            fresh = DebertaV2ForSequenceClassification(config)
            fresh.load_state_dict(original)
            loaded = PeftModel.from_pretrained(fresh, path / "adapter").eval()
            with torch.inference_mode():
                self.assertTrue(torch.allclose(loaded(**inputs).logits, expected, atol=1e-6))
            merged = loaded.merge_and_unload(safe_merge=True).eval()
            merged.save_pretrained(path / "merged", safe_serialization=True)
            reloaded = AutoModelForSequenceClassification.from_pretrained(
                path / "merged", local_files_only=True
            ).eval()
            with torch.inference_mode():
                self.assertTrue(torch.allclose(reloaded(**inputs).logits, expected, atol=1e-6))


if __name__ == "__main__":
    unittest.main()
