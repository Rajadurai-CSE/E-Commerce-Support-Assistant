"""Start the two local APIs; Ctrl+C stops only the processes started here.

Run from the repository: uv run --locked --all-packages python scripts/run_demo.py
This launcher does not migrate or seed the database.
"""

import argparse
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
HOST = "127.0.0.1"


def application_environment(project: str) -> dict[str, str]:
    path = ROOT / project / "backend" / ".env"
    if not path.is_file():
        raise ValueError(f"Create {project}/backend/.env before starting the demo.")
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


def ensure_free(port: int) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if os.name == "nt":
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind((HOST, port))
        except OSError:
            raise ValueError(
                f"Port {port} is unavailable. Stop its existing server or choose another port."
            ) from None


def wait_for_server(process: subprocess.Popen, port: int) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"The server on port {port} exited during startup.")
        try:
            with urlopen(f"http://{HOST}:{port}/api/v1/health", timeout=1) as response:
                if response.status == 200:
                    return
        except (URLError, TimeoutError, OSError):
            time.sleep(0.2)
    raise RuntimeError(f"The server on port {port} did not become responsive within 20 seconds.")


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        process.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
        process.wait(timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commerce-port", type=int, default=8000)
    parser.add_argument("--support-port", type=int, default=8001)
    args = parser.parse_args()
    ports = {"ecommerce": args.commerce_port, "support": args.support_port}
    if len(set(ports.values())) != 2 or any(not 1 <= port <= 65535 for port in ports.values()):
        parser.error("Choose two different ports between 1 and 65535.")
    try:
        environments = {project: application_environment(project) for project in ports}
        for port in ports.values():
            ensure_free(port)
    except ValueError as exc:
        parser.error(str(exc))

    # Overrides are child-process-only, so alternate ports need no edits to saved .env files.
    environments["ecommerce"]["ECOMMERCE_SUPPORT_API_URL"] = f"http://{HOST}:{args.support_port}"
    environments["support"]["SUPPORT_COMMERCE_API_URL"] = f"http://{HOST}:{args.commerce_port}"
    children: list[subprocess.Popen] = []
    try:
        for project, port in ports.items():
            options = (
                {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == "nt"
                else {"start_new_session": True}
            )
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "--no-access-log",
                    f"{project}_api.main:app",
                    "--host",
                    HOST,
                    "--port",
                    str(port),
                ],
                cwd=ROOT,
                env=environments[project],
                **options,
            )
            children.append(process)
        for process, port in zip(children, ports.values(), strict=True):
            wait_for_server(process, port)
        print(f"\nStorefront: http://{HOST}:{args.commerce_port}")
        print(f"Support:    http://{HOST}:{args.support_port}")
        print("Both APIs are responding. Press Ctrl+C to stop this demo.", flush=True)
        while True:
            for process in children:
                if process.poll() is not None:
                    raise RuntimeError("One API stopped. Stopping the other demo API too.")
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\nStopping demo servers…", flush=True)
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"Demo could not continue: {exc}", file=sys.stderr)
        return 1
    finally:
        for process in reversed(children):
            stop_server(process)


if __name__ == "__main__":
    raise SystemExit(main())
