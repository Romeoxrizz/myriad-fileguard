"""End-to-end scanner and duplicate detection tests."""

from __future__ import annotations

from pathlib import Path

from fileguard.scanner import ScanJob, ScanOptions, resolve_roots


def test_resolve_roots_rejects_empty():
    import pytest
    with pytest.raises(ValueError):
        resolve_roots([])
    with pytest.raises(ValueError):
        resolve_roots("not-a-list")


def test_scanner_finds_exact_duplicates(tree: Path):
    options = ScanOptions(min_size=1, large_threshold=50_000, verify_duplicates=True)
    job = ScanJob([tree], options)
    job.run()
    assert job.state == "done"
    result = job.result
    assert result is not None

    dups = result["duplicates"]
    assert dups["group_count"] == 1
    group = dups["groups"][0]
    # report.txt, report copy.txt, sub/report (2).txt
    assert group["count"] == 3
    paths = {f["name"] for f in group["files"]}
    assert "report.txt" in paths
    assert "report copy.txt" in paths
    assert "report (2).txt" in paths
    # fake has different bytes despite same size
    assert "report-fake.txt" not in paths


def test_large_files_threshold_respected(tree: Path):
    options = ScanOptions(min_size=1, large_threshold=150_000)
    job = ScanJob([tree], options)
    job.run()
    large = job.result["large_files"]
    assert large["count"] == 1
    assert large["items"][0]["name"] == "big.bin"


def test_scanner_skips_excluded_dirs(tree: Path):
    hidden = tree / ".git"
    hidden.mkdir()
    (hidden / "report-inside-git.txt").write_bytes(b"alpha content " * 100)
    options = ScanOptions(min_size=1, excluded_dirs={".git"})
    job = ScanJob([tree], options)
    job.run()
    names = {f["name"] for f in job.result["files"]}
    assert "report-inside-git.txt" not in names


def test_scanner_can_be_cancelled(tree: Path):
    job = ScanJob([tree], ScanOptions())
    job.cancel_event.set()
    job.run()
    assert job.state == "cancelled"
