"""Run the frozen experiment using credentials loaded into the process environment."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def environment():
    values = dict(os.environ)
    key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("ECOMMERCE_GOOGLE_API_KEY")
    if not key:
        raise ValueError("Google API key is absent from the process environment")
    values.update(
        GOOGLE_API_KEY=key,
        PROMPTFOO_DISABLE_TELEMETRY="1",
        PROMPTFOO_CONFIG_DIR=str(ROOT / ".cache/promptfoo"),
        PROMPTFOO_LOG_LEVEL="warn",
    )
    return values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=["preflight", "smoke", "remaining", "all"])
    args = parser.parse_args()
    try:
        env = environment()
    except ValueError as exc:
        print(str(exc))
        return 1
    if args.phase == "preflight":
        try:
            request = Request(
                "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.5-flash-lite",
                headers={"x-goog-api-key": env["GOOGLE_API_KEY"]},
            )
            with urlopen(request, timeout=30) as response:
                model = json.load(response)
            print(
                json.dumps(
                    {
                        "model": model["name"],
                        "supported_actions": model.get("supportedGenerationMethods", []),
                    }
                )
            )
            return 0
        except Exception as exc:
            print(
                json.dumps(
                    {
                        "preflight": "failed",
                        "error_type": type(exc).__name__,
                        "status_code": exc.code if isinstance(exc, HTTPError) else None,
                    }
                )
            )
            return 1
    manifest = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
    results = HERE / "results" / manifest.get("result_subdirectory", "")
    results.mkdir(parents=True, exist_ok=True)
    Path(env["PROMPTFOO_CONFIG_DIR"]).mkdir(parents=True, exist_ok=True)
    lock = results / "runner.lock"
    try:
        descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        print("Another evaluation runner owns the experiment lock.")
        return 1
    try:
        os.write(descriptor, str(os.getpid()).encode())
        os.close(descriptor)
        cli = HERE / "node_modules/promptfoo/dist/src/entrypoint.js"
        if not cli.is_file():
            print("Install the pinned evaluation dependency first.")
            return 1
        command = [
            "node",
            str(cli),
            "eval",
            "-c",
            str(HERE / f"{args.phase}.json"),
            "--no-cache",
            "--max-concurrency",
            "1",
            "--no-progress-bar",
            "--no-table",
            "--output",
            str(results / f"{args.phase}.json"),
            str(results / f"{args.phase}.csv"),
            str(results / f"{args.phase}.html"),
        ]
        return subprocess.run(command, cwd=HERE, env=env, check=False).returncode
    finally:
        lock.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())
