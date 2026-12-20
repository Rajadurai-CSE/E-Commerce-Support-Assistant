"""Apply owned migrations and seed fictional demo data through the existing CLIs.

Run from the repository: uv run --locked --all-packages python scripts/setup_demo.py
The database must already exist. This command never creates roles or resets data.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def application_environment(project: str) -> dict[str, str]:
    """Load one application's file without inheriting the other application's secrets."""
    path = ROOT / project / "backend" / ".env"
    if not path.is_file():
        raise ValueError(f"Create {project}/backend/.env before running setup.")
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("ECOMMERCE_", "SUPPORT_")) and key != "GOOGLE_API_KEY"
    }
    environment.update(
        {
            key: value
            for key, value in dotenv_values(path, interpolate=False).items()
            if value is not None
        }
    )
    environment["PYTHONUNBUFFERED"] = "1"
    return environment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        environments = {
            project: application_environment(project) for project in ("ecommerce", "support")
        }
    except ValueError as exc:
        parser.error(str(exc))
    steps = [
        ("ecommerce", "upgrade"),
        ("support", "upgrade"),
        ("ecommerce", "seed"),
        ("support", "seed"),
        ("ecommerce", "knowledge"),
    ]
    for project, action in steps:
        print(f"\n{project}: {action}", flush=True)
        try:
            result = subprocess.run(
                [sys.executable, "-m", f"{project}_api.cli", action],
                cwd=ROOT,
                env=environments[project],
                check=False,
            )
        except KeyboardInterrupt:
            print("\nSetup interrupted. Completed steps can be safely rerun.")
            return 130
        except OSError:
            print("Could not start the maintenance command. Run uv sync --locked --all-packages.")
            return 1
        if result.returncode:
            print(f"Setup stopped at {project}: {action}. Fix the reported issue and rerun.")
            return result.returncode
    print("\nDemo data and policy/checkpoint storage are ready. No model API call was made.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
