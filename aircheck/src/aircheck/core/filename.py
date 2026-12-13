from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path

_INVALID_CHARS_RE = re.compile(r'[\x00-\x1f\x7f\\/:*?"<>|]+')
_MULTI_SPACE_RE = re.compile(r"\s+")
_SAFE_EXT_RE = re.compile(r"[^a-z0-9]+")

# 特定のサービス・局に対する複数階層のフォルダ分類マップ
_STATION_SUBFOLDER_MAP: dict[str, tuple[str, ...]] = {
    "らじる★らじる 聴き逃しサービス": ("らじる★らじる", "聴き逃しサービス"),
}


def sanitize_filename(name: str, max_length: int = 120) -> str:
    """Replace OS-unsafe characters and trim whitespace."""
    cleaned = _INVALID_CHARS_RE.sub("_", name or "").strip(" .")
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned)
    if not cleaned:
        cleaned = "untitled"
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" .")
    return cleaned


def station_subfolder_parts(station_name: str) -> tuple[str, ...]:
    """放送局名に対応する保存先サブフォルダの階層タプルを返す。"""
    mapped = _STATION_SUBFOLDER_MAP.get(station_name)
    if mapped:
        return tuple(sanitize_filename(part, max_length=40) for part in mapped)
    return (sanitize_filename(station_name, max_length=40),)


def station_subfolder_rel(station_name: str) -> str:
    """放送局名に対応する '/' 区切りの保存先サブフォルダパスを返す。"""
    return "/".join(station_subfolder_parts(station_name))


def build_recording_path(
    save_dir: Path,
    station_name: str,
    title: str,
    ext: str,
    timestamp: datetime | None = None,
    is_timefree: bool = False,
) -> Path:
    """Build a collision-free recording output path（<分類フォルダ>/[局名]番組名_日時 形式）."""
    ts = (timestamp or datetime.now()).strftime("%Y%m%d%H%M%S")
    safe_station = sanitize_filename(station_name, max_length=40)
    safe_title = sanitize_filename(title, max_length=100)
    tf_suffix = "(TimeFree)" if is_timefree else ""
    clean_ext = _SAFE_EXT_RE.sub("", (ext or "").lower()) or "m4a"

    station_dir = save_dir.joinpath(*station_subfolder_parts(station_name))
    base_name = f"[{safe_station}]{safe_title}{tf_suffix}_{ts}"
    candidate = station_dir / f"{base_name}.{clean_ext}"
    counter = 1
    while candidate.exists():
        candidate = station_dir / f"{base_name}_{counter}.{clean_ext}"
        counter += 1
    return candidate


def reserve_recording_path(path: Path, *, auto_rename: bool = False) -> Path:
    """Exclusively claim an output name before any asynchronous download begins."""
    path.parent.mkdir(parents=True, exist_ok=True)
    candidate = path
    counter = 1
    while True:
        try:
            fd = os.open(candidate, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if not auto_rename:
                raise
            candidate = path.with_name(f"{path.stem}_{counter}{path.suffix}")
            counter += 1
        else:
            os.close(fd)
            return candidate
