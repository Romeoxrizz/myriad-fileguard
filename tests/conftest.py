"""Shared pytest fixtures: isolated data dir, temp trees, live server."""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fileguard import api as api_module  # noqa: E402


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    """Point FILEGUARD_DATA_DIR at a temp folder and reset module state."""
    target = tmp_path / "appdata"
    target.mkdir()
    monkeypatch.setenv("FILEGUARD_DATA_DIR", str(target))
    api_module.STATE = None
    yield target
    api_module.STATE = None


def make_tree(base: Path) -> Path:
    """Build a small, deterministic file tree with known duplicates."""
    base.mkdir(parents=True, exist_ok=True)
    (base / "report.txt").write_bytes(b"alpha content " * 100)
    (base / "report copy.txt").write_bytes(b"alpha content " * 100)
    sub = base / "sub"
    sub.mkdir()
    (sub / "report (2).txt").write_bytes(b"alpha content " * 100)
    # same size, different bytes -> must NOT be a duplicate
    (base / "report-fake.txt").write_bytes(b"omega content " * 100)
    # unique small files
    (base / "notes.md").write_bytes(b"# notes\nhello\n")
    (base / "empty-a.bin").write_bytes(b"")
    (base / "empty-b.bin").write_bytes(b"")
    # a "large" file relative to a tiny threshold
    (base / "big.bin").write_bytes(b"Z" * 200_000)
    return base


@pytest.fixture()
def tree(tmp_path) -> Path:
    return make_tree(tmp_path / "scan-root")


class LiveServer:
    """A real HTTP server on an ephemeral loopback port."""

    def __init__(self):
        api_module.STATE = None
        state = api_module.get_state()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        self.port = port
        self.token = state.token
        self.httpd = api_module.ThreadingHTTPServer(("127.0.0.1", port), api_module.FileGuardHandler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def start(self):
        self.thread.start()
        return self

    def stop(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    def request(self, path, method="GET", payload=None, token=True, headers=None):
        url = f"http://127.0.0.1:{self.port}{path}"
        data = None
        hdrs = dict(headers or {})
        if token:
            hdrs["X-FileGuard-Token"] = self.token
        if payload is not None:
            data = json.dumps(payload).encode()
            hdrs["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                body = resp.read()
                return resp.status, body, dict(resp.headers)
        except urllib.error.HTTPError as exc:
            return exc.code, exc.read(), dict(exc.headers)

    def json(self, path, method="GET", payload=None, token=True):
        status, body, headers = self.request(path, method, payload, token)
        parsed = json.loads(body.decode()) if body else None
        return status, parsed, headers


@pytest.fixture()
def server(data_dir):
    live = LiveServer().start()
    yield live
    live.stop()
