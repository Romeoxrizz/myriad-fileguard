"""Formatting helpers and the protected-path guards."""

from __future__ import annotations

from pathlib import Path

import pytest

from fileguard.safety import is_protected_path, validate_delete_target
from fileguard.utils import categorize, dedupe_roots, human_size, normalize_root


@pytest.mark.parametrize(
    "value,expected",
    [(0, "0 B"), (512, "512 B"), (1024, "1.0 KB"), (1536, "1.5 KB"), (5 * 1024 ** 3, "5.0 GB")],
)
def test_human_size(value, expected):
    assert human_size(value) == expected


@pytest.mark.parametrize(
    "ext,expected",
    [(".PNG", "Images"), ("mp4", "Video"), ("pdf", "Documents"), ("zip", "Archives"), ("weird", "Other"), (".py", "Code")],
)
def test_categorize(ext, expected):
    assert categorize(ext) == expected


def test_dedupe_roots_drops_nested_children(tmp_path: Path):
    parent = tmp_path / "parent"
    child = parent / "child"
    child.mkdir(parents=True)
    other = tmp_path / "other"
    other.mkdir()
    result = dedupe_roots([parent, child, other, parent])
    # Sorted for determinism; the nested child must be dropped either way.
    assert sorted(result) == sorted([parent, other])


def test_normalize_root_expands_home():
    assert str(normalize_root("~")).startswith("/")


@pytest.mark.skipif(__import__("os").name == "nt", reason="POSIX paths only")
def test_protected_system_paths():
    assert is_protected_path("/etc")
    assert is_protected_path("/etc/hosts")
    assert is_protected_path("/usr/bin")


def test_user_paths_are_not_protected(tmp_path: Path):
    assert not is_protected_path(tmp_path)


def test_validate_delete_target_rejects_missing(tmp_path: Path):
    ok, reason = validate_delete_target(tmp_path / "ghost.txt")
    assert not ok and "does not exist" in reason


def test_validate_delete_target_rejects_directory(tmp_path: Path):
    ok, reason = validate_delete_target(tmp_path)
    assert not ok and "regular file" in reason


def test_validate_delete_target_accepts_normal_file(tmp_path: Path):
    target = tmp_path / "ok.txt"
    target.write_text("hello")
    ok, reason = validate_delete_target(target)
    assert ok and reason == "OK"
