from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

_INVALID_CHARS_RE = re.compile(r'[\x00-\x1f\x7f\\/:*?"<>|]+')
_MULTI_SPACE_RE = re.compile(r"\s+")
_SAFE_EXT_RE = re.compile(r"[^a-z0-9]+")


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """Replace OS-unsafe characters and trim whitespace."""
    cleaned = _INVALID_CHARS_RE.sub("_", name or "").strip(" .")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    if not cleaned:
        cleaned = "untitled"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned


def build_recording_path(
    save_dir: Path,
    station_name: str,
    title: str,
    ext: str,
    timestamp: datetime | None = None,
    is_timefree: bool = False,
) -> Path:
    """Build a collision-free recording output path （[局名]_日時_番組名 形式）."""
    ts = (timestamp or datetime.now()).strftime("%Y%m%d%H%M%S")
    safe_station = sanitize_filename(station_name, max_length=40)
    safe_title = sanitize_filename(title, max_length=100)
    tf_suffix = "(TimeFree)" if is_timefree else ""
    clean_ext = _SAFE_EXT_RE.sub("", (ext or "").lower()) or "m4a"

    base_name = f"[{safe_station}]_{ts}_{safe_title}{tf_suffix}"
    candidate = save_dir / f"{base_name}.{clean_ext}"
    counter = 1
    while candidate.exists():
        candidate = save_dir / f"{base_name}_{counter}.{clean_ext}"
        counter += 1
    return candidate
