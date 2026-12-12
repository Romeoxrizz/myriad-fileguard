"""Delete-plan and quarantine lifecycle tests."""

from __future__ import annotations

import time
from pathlib import Path


def test_prepare_delete_validates_paths(server, tree):
    target = tree / "notes.md"
    status, payload, _ = server.json(
        "/api/delete/prepare", "POST", {"paths": [str(target), str(tree / "ghost.txt")]}
    )
    assert status == 200
    assert payload["file_count"] == 1
    assert payload["files"][0]["path"] == str(target.resolve())
    assert len(payload["rejected"]) == 1
    assert payload["token"]


def test_prepare_delete_rejects_empty(server):
    status, payload, _ = server.json("/api/delete/prepare", "POST", {"paths": []})
    assert status == 400


def test_confirm_delete_moves_file_to_quarantine(server, tree):
    target = tree / "notes.md"
    assert target.exists()

    status, prep, _ = server.json("/api/delete/prepare", "POST", {"paths": [str(target)]})
    token = prep["token"]

    status, conf, _ = server.json("/api/delete/confirm", "POST", {"token": token, "confirm": True})
    assert status == 200
    assert conf["moved"] == 1
    assert not target.exists()  # moved away from original location

    status, quar, _ = server.json("/api/quarantine")
    assert status == 200
    assert quar["stats"]["file_count"] == 1
    batch_id = quar["batches"][0]["id"]

    # Restore the file
    status, restored, _ = server.json("/api/quarantine/restore", "POST", {"batch_id": batch_id})
    assert status == 200
    assert target.exists()
    assert target.read_text().startswith("# notes")


def test_restore_conflict_does_not_overwrite(server, tree):
    target = tree / "notes.md"
    target.write_text("v1")
    _, prep, _ = server.json("/api/delete/prepare", "POST", {"paths": [str(target)]})
    server.json("/api/delete/confirm", "POST", {"token": prep["token"], "confirm": True})

    # create a new file in its place before restoring
    target.write_text("v2")

    _, quar, _ = server.json("/api/quarantine")
    batch_id = quar["batches"][0]["id"]
    _, res, _ = server.json("/api/quarantine/restore", "POST", {"batch_id": batch_id})
    assert target.read_text() == "v2"  # untouched
    assert len(res["renamed"]) == 1
    renamed = Path(res["renamed"][0])
    assert renamed.exists()
    assert renamed.read_text() == "v1"


def test_purge_batch_permanently(server, tree):
    target = tree / "notes.md"
    _, prep, _ = server.json("/api/delete/prepare", "POST", {"paths": [str(target)]})
    server.json("/api/delete/confirm", "POST", {"token": prep["token"], "confirm": True})

    _, quar, _ = server.json("/api/quarantine")
    batch_id = quar["batches"][0]["id"]

    status, purged, _ = server.json("/api/quarantine/purge", "POST", {"batch_id": batch_id, "confirm": True})
    assert status == 200
    assert purged["purged"] == batch_id

    status, quar_after, _ = server.json("/api/quarantine")
    assert quar_after["stats"]["file_count"] == 0
