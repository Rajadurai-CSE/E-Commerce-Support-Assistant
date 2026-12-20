"""Real HTTP smoke check on an ephemeral port; always stop the test-owned server."""

import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen

from sqlalchemy import Engine


def test_real_http_catalog_and_docs(pg_engine: Engine, tmp_path: Path) -> None:
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    with (tmp_path / "preview.log").open("w", encoding="utf-8") as output:
        server = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "ecommerce_api.main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            stdout=output,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        try:
            for _ in range(40):
                if server.poll() is not None:
                    raise AssertionError("The test-owned HTTP server exited before readiness")
                try:
                    with urlopen(base + "/api/v1/ready", timeout=2) as response:
                        assert json.load(response)["status"] == "ready"
                    break
                except URLError:
                    time.sleep(0.1)
            else:
                raise AssertionError("The HTTP server did not become ready")
            with urlopen(base + "/api/v1/products", timeout=5) as response:
                assert json.load(response)["total"] >= 30
            with urlopen(base + "/docs", timeout=5) as response:
                assert response.status == 200
            with urlopen(base + "/", timeout=5) as response:
                assert b"STILL." in response.read()
            with urlopen(base + "/openapi.json", timeout=5) as response:
                assert "/api/v1/products" in json.load(response)["paths"]
        finally:
            server.terminate()
            try:
                server.wait(timeout=5)
            except subprocess.TimeoutExpired:
                server.kill()
                server.wait(timeout=5)
