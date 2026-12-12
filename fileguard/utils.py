"""Small shared helpers (formatting, path normalisation, categories)."""

from __future__ import annotations

import os
from pathlib import Path

# Extension -> human readable category. Used for the storage breakdown chart.
CATEGORY_MAP: dict[str, str] = {
    # images
    **{ext: "Images" for ext in (
        "jpg", "jpeg", "png", "gif", "bmp", "webp", "svg", "tif", "tiff",
        "heic", "heif", "avif", "ico", "raw", "cr2", "nef",
    )},
    # video
    **{ext: "Video" for ext in (
        "mp4", "mkv", "avi", "mov", "wmv", "flv", "webm", "m4v", "mpg",
        "mpeg", "3gp", "ogv",
    )},
    # audio
    **{ext: "Audio" for ext in (
        "mp3", "wav", "flac", "aac", "ogg", "m4a", "wma", "opus", "aiff", "mid",
    )},
    # documents
    **{ext: "Documents" for ext in (
        "pdf", "doc", "docx", "txt", "md", "rtf", "odt", "xls", "xlsx",
        "csv", "ppt", "pptx", "ods", "odp", "epub", "mobi", "pages", "numbers",
    )},
    # archives / disk images
    **{ext: "Archives" for ext in (
        "zip", "rar", "7z", "tar", "gz", "bz2", "xz", "zst", "iso", "dmg", "cab",
    )},
    # source code / config
    **{ext: "Code" for ext in (
        "py", "js", "mjs", "ts", "tsx", "jsx", "json", "html", "htm", "css",
        "scss", "java", "c", "h", "cpp", "hpp", "cs", "rs", "go", "rb", "php",
        "sh", "ps1", "sql", "yml", "yaml", "toml", "xml", "ini", "cfg", "bat",
    )},
    # installers / applications
    **{ext: "Installers" for ext in (
        "exe", "msi", "app", "deb", "rpm", "apk", "pkg", "jar",
    )},
}

TEXT_PREVIEW_EXTENSIONS = {
    "txt", "md", "csv", "json", "log", "yml", "yaml", "toml", "ini", "cfg",
    "py", "js", "ts", "html", "htm", "css", "xml", "sh", "bat", "ps1", "sql", "rst",
}


def categorize(extension: str) -> str:
    """Map a file extension (withleading dot or not) to a category name."""
    return CATEGORY_MAP.get(extension.lower().lstrip("."), "Other")


def human_size(num_bytes: float) -> str:
    """Format a byte count in a compact human readable form (1.4 MB)."""
    if num_bytes is None:
        return "-"
    num = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num) < 1024.0:
            if unit == "B":
                return f"{int(num)} {unit}"
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} PB"


def normalize_root(raw: str) -> Path:
    """Expand ~ and env vars, resolve to an absolute path."""
    expanded = os.path.expandvars(os.path.expanduser(str(raw).strip()))
    return Path(expanded).resolve()


def dedupe_roots(roots: list[Path]) -> list[Path]:
    """Drop duplicate roots and roots that are nested inside another root."""
    ordered = sorted({str(p) for p in roots})
    kept: list[Path] = []
    for candidate in ordered:
        cp = Path(candidate)
        if any(cp == k or k in cp.parents for k in kept):
            continue
        kept.append(cp)
    return kept
