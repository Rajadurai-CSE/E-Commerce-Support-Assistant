"""Shared paths for the dataset pipeline and its independently frozen runs."""

import re
from pathlib import Path

PIPELINE = Path(__file__).resolve().parent
ROOT = PIPELINE.parent


def run_directory(name="all-policies"):
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]*", name):
        raise ValueError("Run name must contain only letters, digits, underscores or hyphens")
    parent = (PIPELINE / "runs").resolve()
    directory = (parent / name).resolve()
    if directory.parent != parent:
        raise ValueError("Run directory must stay inside exp/runs")
    return directory
