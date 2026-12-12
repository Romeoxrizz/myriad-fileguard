"""HTTP API tests against a real server on an ephemeral loopback port."""

from __future__ import annotations

import json
import time
from pathlib import Path


def wait_for_scan(server, scan_id, timeout=30.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        status, payload, _ = server.json(f"/api/scan/{scan_id}")
        assert status == 200, payload
        state = payload["progress"]["state"]
        if state in ("done", "error", "cancelled"):
            return payload["progress"]
        time.sleep(0.05)
    raise AssertionError("scan did not finish in time")


def test_health_needs_no_token(server):
    status, payload, _ = server.json("/api/health", token=False)
    assert status == 200 and payload["ok"] is True


def test_api_rejects_missing_token(server):
    status, payload, _ = server.json("/api/bootstrap", token=False)
    assert status == 403
    assert "token" in payload["error"].lower()


def test_api_rejects_wrong_token(server):
    status, _, _ = server.request(
        "/api/bootstrap", headers={"X-FileGuard-Token": "nope"}, token=False
    )
    assert status == 403


def test_unexpected_host_header_rejected(server):
    status, _, _ = server.request("/api/health", headers={"Host": "evil.example.com"}, token=False)
    assert status == 403


def test_static_index_injects_token(server):
    status, body, headers = server.request("/", token=False)
    assert status == 200
    text = body.decode()
    assert "__FILEGUARD_TOKEN__" not in text
    assert server.token in text


def test_path_traversal_blocked(server):
    status, _, _ = server.request("/static/../../api.py", token=False)
    assert status == 404


def test_bootstrap_payload_shape(server):
    status, payload, _ = server.json("/api/bootstrap")
    assert status == 200
    assert payload["app"]["version"]
    assert "large_threshold_mb" in payload["settings"]
    assert isinstance(payload["suggestions"], list)


def test_scan_requires_roots(server):
    status, payload, _ = server.json("/api/scan", "POST", {"roots": []})
    assert status == 400
    assert "folder" in payload["error"].lower()


def test_scan_rejects_nonexistent_root(server, tmp_path):
    status, payload, _ = server.json(
        "/api/scan", "POST", {"roots": [str(tmp_path / "does-not-exist")]}
    )
    assert status == 400


def test_full_scan_flow(server, tree):
    status, payload, _ = server.json("/api/scan", "POST", {
        "roots": [str(tree)],
        "options": {"large_threshold": 150_000, "min_size": 1},
    })
    assert status == 202, payload
    scan_id = payload["scan_id"]

    progress = wait_for_scan(server, scan_id)
    assert progress["state"] == "done", progress

    status, result_payload, _ = server.json(f"/api/scan/{scan_id}/result")
    assert status == 200
    result = result_payload["result"]
    assert result["duplicates"]["group_count"] == 1
    assert result["duplicates"]["group_count"] == 1
    assert result["large_files"]["count"] == 1
    assert "files" not in result  # flat list is not shipped in the result payload


def test_files_paging_and_filtering(server, tree):
    _, payload, _ = server.json("/api/scan", "POST", {"roots": [str(tree)]})
    scan_id = payload["scan_id"]
    wait_for_scan(server, scan_id)

    status, page, _ = server.json(f"/api/scan/{scan_id}/files?limit=2&sort=size")
    assert status == 200
    assert len(page["items"]) == 2
    assert page["items"][0]["size"] >= page["items"][1]["size"]
    assert page["has_more"] is True

    status, filtered, _ = server.json(f"/api/scan/{scan_id}/files?q=report")
    assert status == 200
    assert all("report" in item["name"].lower() for item in filtered["items"])

    status, dup_only, _ = server.json(f"/api/scan/{scan_id}/files?kind=duplicates")
    assert status == 200
    assert dup_only["total"] == 3


def test_export_formats(server, tree):
    _, payload, _ = server.json("/api/scan", "POST", {"roots": [str(tree)]})
    scan_id = payload["scan_id"]
    wait_for_scan(server, scan_id)

    for fmt, marker in (("json", b'"duplicates"'), ("csv", b"section,path"), ("markdown", b"# Myriad FileGuard")):
        status, body, headers = server.request(f"/api/scan/{scan_id}/export?format={fmt}")
        assert status == 200, fmt
        assert marker in body, fmt
        assert "attachment" in headers.get("Content-Disposition", "")

    status, _, _ = server.request(f"/api/scan/{scan_id}/export?format=xml")
    assert status == 400


def test_unknown_scan_id_returns_404(server):
    status, payload, _ = server.json("/api/scan/deadbeef")
    assert status == 404


def test_settings_round_trip_and_validation(server):
    status, payload, _ = server.json("/api/settings", "POST", {"theme": "light", "large_threshold_mb": 25})
    assert status == 200
    assert payload["settings"]["theme"] == "light"
    assert payload["settings"]["large_threshold_mb"] == 25

    status, payload, _ = server.json("/api/settings", "POST", {"theme": "neon"})
    assert status == 400

    status, payload, _ = server.json("/api/settings", "POST", {"large_threshold_mb": 0})
    assert status == 400

    status, payload, _ = server.json("/api/settings", "POST", {"large_threshold_mb": "abc"})
    assert status == 400

    status, payload, _ = server.json("/api/settings", "POST", {"excluded_dirs": ["sub/dir"]})
    assert status == 400


def test_browse_lists_folders(server, tree):
    status, payload, _ = server.json("/api/browse", "POST", {"path": str(tree)})
    assert status == 200
    assert payload["path"] == str(tree)
    assert [f["name"] for f in payload["folders"]] == ["sub"]

    status, payload, _ = server.json("/api/browse", "POST", {"path": str(tree / "ghost")})
    assert status == 404


def test_file_details_and_preview(server, tree):
    status, payload, _ = server.json(f"/api/file?path={tree / 'notes.md'}")
    assert status == 200
    assert payload["file"]["name"] == "notes.md"
    assert payload["preview"]["available"] is True
    assert "# notes" in payload["preview"]["text"]

    status, payload, _ = server.json(f"/api/file?path={tree / 'big.bin'}")
    assert status == 200
    assert payload["preview"] is None  # .bin is not offered for text preview

    status, _, _ = server.json(f"/api/file?path={tree / 'missing.txt'}")
    assert status == 404

    status, _, _ = server.json("/api/file")
    assert status == 400
