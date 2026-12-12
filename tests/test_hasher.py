"""Hash helper behaviour."""

from __future__ import annotations

from pathlib import Path

from fileguard.hasher import compute_full_sha256, compute_quick_hash


def test_full_hash_matches_reference(tmp_path: Path):
    import hashlib

    target = tmp_path / "a.bin"
    payload = b"hello fileguard"
    target.write_bytes(payload)
    assert compute_full_sha256(target) == hashlib.sha256(payload).hexdigest()


def test_full_hash_of_missing_file_returns_none(tmp_path: Path):
    assert compute_full_sha256(tmp_path / "nope.bin") is None


def test_identical_small_files_share_quick_hash(tmp_path: Path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_bytes(b"same bytes")
    b.write_bytes(b"same bytes")
    assert compute_quick_hash(a) == compute_quick_hash(b)


def test_different_files_differ_in_quick_hash(tmp_path: Path):
    a = tmp_path / "a.txt"
    b = tmp_path / "b.txt"
    a.write_bytes(b"one")
    b.write_bytes(b"two")
    assert compute_quick_hash(a) != compute_quick_hash(b)


def test_large_file_uses_head_and_tail(tmp_path: Path):
    a = tmp_path / "big-a.bin"
    b = tmp_path / "big-b.bin"
    head = b"H" * (32 * 1024)
    payload = b"M" * (256 * 1024)
    a.write_bytes(head + payload + b"T" * (32 * 1024))
    b.write_bytes(head + payload + b"T" * (32 * 1024))
    assert compute_quick_hash(a) == compute_quick_hash(b)

    # same size and same tail, different middle -> quick hash may match, full must not
    c = tmp_path / "big-c.bin"
    c.write_bytes(head + b"N" * (256 * 1024) + b"T" * (32 * 1024))
    assert compute_full_sha256(a) != compute_full_sha256(c)


def test_cancel_check_aborts_hashing(tmp_path: Path):
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * (2 * 1024 * 1024))
    assert compute_full_sha256(big, cancel_check=lambda: True) is None
