"""Settings persistence, quarantine manifests and delete-plan tokens."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from fileguard.store import DeletePlans, Quarantine, Settings


def test_settings_round_trip(tmp_path: Path):
    path = tmp_path / "settings.json"
    s = Settings(theme="light", large_threshold_mb=120, excluded_dirs=["Backup"])
    s.save(path)

    loaded = Settings.load(path)
    assert loaded.theme == "light"
    assert loaded.large_threshold_mb == 120
    assert loaded.excluded_dirs == ["Backup"]


def test_settings_tolerates_corrupt_file(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text("{not json")
    assert Settings.load(path).theme == "system"


def test_settings_clamps_bad_values(tmp_path: Path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"theme": "neon", "large_threshold_mb": -5}))
    loaded = Settings.load(path)
    assert loaded.theme == "system"
    assert loaded.large_threshold_mb >= 1


def test_quarantine_move_and_restore(tmp_path: Path):
    source = tmp_path / "original.txt"
    source.write_text("keep me")
    quarantine = Quarantine(tmp_path / "q")

    batch = quarantine.add_batch([{"path": str(source)}])
    assert batch["file_count"] == 1
    assert not source.exists()
    assert quarantine.stats()["file_count"] == 1

    result = quarantine.restore(batch["id"])
    assert source.exists() and source.read_text() == "keep me"
    assert result["failed"] == []
    assert quarantine.stats()["batch_count"] == 0


def test_quarantine_rejects_missing_file(tmp_path: Path):
    quarantine = Quarantine(tmp_path / "q")
    batch = quarantine.add_batch([{"path": str(tmp_path / "ghost.txt")}])
    assert batch["file_count"] == 0
    assert batch["failed"][0]["error"]


def test_quarantine_rejects_path_traversal(tmp_path: Path):
    quarantine = Quarantine(tmp_path / "q")
    with pytest.raises(ValueError):
        quarantine.restore("../../etc")


def test_quarantine_purge(tmp_path: Path):
    source = tmp_path / "bye.txt"
    source.write_text("data")
    quarantine = Quarantine(tmp_path / "q")
    batch = quarantine.add_batch([{"path": str(source)}])

    result = quarantine.purge(batch["id"])
    assert result["file_count"] == 1
    assert not (tmp_path / "q" / batch["id"]).exists()


def test_delete_plan_is_single_use():
    plans = DeletePlans(ttl=60)
    plan = plans.prepare([{"path": "/tmp/x", "size": 10}])
    assert plans.take(plan["token"])["file_count"] == 1
    with pytest.raises(ValueError):
        plans.take(plan["token"])


def test_delete_plan_expires():
    plans = DeletePlans(ttl=0)
    plan = plans.prepare([{"path": "/tmp/x", "size": 1}])
    time.sleep(0.01)
    with pytest.raises(ValueError):
        plans.take(plan["token"])
