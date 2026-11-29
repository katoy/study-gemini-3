"""保存先フォルダ内の録音ファイル一覧をマクロ付き Excel (.xlsm) で作成・更新するモジュール。

ラジオ局ごとにワークシート（タブ）を分け、先頭に全局をまとめた「一覧（すべて）」シートと
フォルダ内容から一覧を作り直すマクロ実行ボタンを配置する。
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import struct
import subprocess
import tempfile
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from aircheck.core.vba_builder import build_vba_project_bin, embed_macro_and_button

logger = logging.getLogger(__name__)

CATALOG_FILENAME = "AirCheck_録音一覧.xlsm"
GSHEET_CATALOG_FILENAME = "AirCheck_録音一覧.xlsx"
GSHEET_MACRO_FILENAME = "AirCheck_録音一覧_GAS.gs"
ALL_SHEET_NAME = "一覧（すべて）"
AUDIO_EXTENSIONS = frozenset({".m4a", ".mp3"})
MACRO_MODULE_NAME = "CatalogMacro"
MACRO_ENTRY_POINT = f"{MACRO_MODULE_NAME}.RebuildCatalog"
BUTTON_CAPTION = "一覧を再構築"

_RESOURCES_DIR = Path(__file__).resolve().parent.parent / "resources"
_MACRO_BAS_PATH = _RESOURCES_DIR / "catalog_macro.bas"
_MACRO_GS_PATH = _RESOURCES_DIR / "catalog_macro.gs"

# オリジナルアプリ形式: [局名]番組名_YYYYMMDDHHMMSS（重複時は末尾に _1 等）
_FILENAME_RE = re.compile(r"^\[(?P<station>[^\]]+)\](?P<title>.+)_(?P<ts>\d{14})(?:_\d+)?$")
# 旧形式との後方互換: [局名]_YYYYMMDDHHMMSS_番組名
_LEGACY_FILENAME_RE = re.compile(r"^\[(?P<station>[^\]]+)\]_(?P<ts>\d{14})_(?P<title>.+)$")
_SHEET_INVALID_RE = re.compile(r"[\[\]:*?/\\]+")

_HEADERS = ("放送日時", "ラジオ局", "番組名", "ファイル名", "長さ", "サイズ")


@dataclass(frozen=True, slots=True)
class RecordingEntry:
    """Excel 一覧の 1 行に対応する録音ファイル情報。"""

    station: str
    recorded_at: str  # "YYYY-MM-DD HH:MM:SS"
    title: str
    ext: str  # "M4A" / "MP3"
    size_bytes: int
    filename: str
    rel_path: str
    duration_sec: float | None = None


def format_duration(duration_sec: float | None) -> str:
    """秒数を HH:MM:SS 形式へ整形する（不明時は空文字）。"""
    if duration_sec is None or duration_sec <= 0:
        return ""
    total = int(round(duration_sec))
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}"


def parse_mp4_duration_bytes(blob: bytes) -> float | None:
    """MP4 / M4A バイナリ片（先頭または末尾チャンク）から mvhd の再生時間（秒）を抽出する。"""
    if not blob or len(blob) < 28:
        return None
    idx = 0
    while True:
        pos = blob.find(b"mvhd", idx)
        if pos < 4:
            if pos == -1:
                return None
            idx = pos + 4
            continue
        box_size = struct.unpack_from(">I", blob, pos - 4)[0]
        payload_start = pos + 4
        if box_size >= 28 and payload_start + 20 <= len(blob):
            version = blob[payload_start]
            if version == 0 and payload_start + 20 <= len(blob):
                timescale, duration = struct.unpack_from(">II", blob, payload_start + 12)
                if timescale > 0 and duration > 0:
                    return duration / timescale
            elif version == 1 and payload_start + 32 <= len(blob):
                timescale, duration = struct.unpack_from(">IQ", blob, payload_start + 20)
                if timescale > 0 and duration > 0:
                    return duration / timescale
        idx = pos + 4


def _read_mp4_duration(path: Path) -> float | None:
    """MP4 / M4A の moov/mvhd ボックスから再生時間（秒）を高速に読み取る。"""
    try:
        file_size = path.stat().st_size
        if file_size < 16:
            return None
        with path.open("rb") as fh:
            pos = 0
            while pos + 8 <= file_size:
                fh.seek(pos)
                hdr = fh.read(8)
                if len(hdr) < 8:
                    break
                box_size, box_type = struct.unpack(">I4s", hdr)
                header_len = 8
                if box_size == 1:
                    ext = fh.read(8)
                    if len(ext) < 8:
                        break
                    box_size = struct.unpack(">Q", ext)[0]
                    header_len = 16
                elif box_size == 0:
                    box_size = file_size - pos
                if box_size < header_len or pos + box_size > file_size:
                    break

                if box_type == b"moov":
                    end = pos + box_size
                    cpos = pos + header_len
                    while cpos + 8 <= end:
                        fh.seek(cpos)
                        chdr = fh.read(8)
                        if len(chdr) < 8:
                            break
                        csize, ctype = struct.unpack(">I4s", chdr)
                        cheader = 8
                        if csize == 1:
                            cext = fh.read(8)
                            if len(cext) < 8:
                                break
                            csize = struct.unpack(">Q", cext)[0]
                            cheader = 16
                        elif csize == 0:
                            csize = end - cpos
                        if csize < cheader or cpos + csize > end:
                            break
                        if ctype == b"mvhd":
                            payload = fh.read(min(csize - cheader, 32))
                            if not payload:
                                return None
                            version = payload[0]
                            if version == 0 and len(payload) >= 20:
                                timescale, duration = struct.unpack_from(">II", payload, 12)
                            elif version == 1 and len(payload) >= 32:
                                timescale, duration = struct.unpack_from(">IQ", payload, 20)
                            else:
                                return None
                            return duration / timescale if timescale > 0 and duration > 0 else None
                        cpos += csize
                    return None
                pos += box_size
    except OSError as exc:
        logger.debug("MP4 再生時間の読み取りに失敗しました (%s): %s", path, exc)
        return None
    return None


def probe_audio_duration(path: Path) -> float | None:
    """音声ファイル（.m4a / .mp3）の再生時間（秒）を取得する。"""
    if path.suffix.lower() == ".m4a":
        dur = _read_mp4_duration(path)
        if dur is not None:
            return dur

    ffprobe = shutil.which("ffprobe") or next(
        (p for p in ("/opt/homebrew/bin/ffprobe", "/usr/local/bin/ffprobe") if Path(p).is_file()),
        None,
    )
    if not ffprobe:
        return None
    try:
        res = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                "-i",
                str(path.resolve()),
            ],
            capture_output=True,
            text=True,
            timeout=3.0,
            check=False,
        )
        if res.returncode == 0:
            val = float(res.stdout.strip())
            if val > 0:
                return val
    except (OSError, subprocess.TimeoutExpired, ValueError) as exc:
        logger.debug("ffprobe による再生時間取得に失敗しました (%s): %s", path, exc)
        return None
    return None


def parse_recording_entry(
    rel_path: str,
    size_bytes: int,
    fallback_mtime: datetime | None = None,
    duration_sec: float | None = None,
) -> RecordingEntry:
    """相対パス（例: 'TBSラジオ/[TBSラジオ]番組_20261129060000.m4a'）から RecordingEntry を生成する。"""
    normalized = rel_path.replace("\\", "/").lstrip("/")
    p = Path(normalized)
    filename = p.name
    stem = p.stem
    ext = p.suffix.lstrip(".").upper() or "M4A"
    parent_station = " ".join(p.parts[:-1]) if len(p.parts) >= 2 else ""

    station = parent_station
    title = stem
    recorded_at = ""

    m = _FILENAME_RE.match(stem) or _LEGACY_FILENAME_RE.match(stem)
    if m:
        if not station or len(p.parts) >= 3:
            station = m.group("station")
        title = m.group("title")
        ts_raw = m.group("ts")
        try:
            dt = datetime.strptime(ts_raw, "%Y%m%d%H%M%S")
            recorded_at = dt.strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            recorded_at = ""

    if not recorded_at and fallback_mtime is not None:
        recorded_at = fallback_mtime.strftime("%Y-%m-%d %H:%M:%S")
    if not station:
        station = "未分類"

    return RecordingEntry(
        station=station,
        recorded_at=recorded_at,
        title=title,
        ext=ext,
        size_bytes=max(0, int(size_bytes)),
        filename=filename,
        rel_path=normalized,
        duration_sec=duration_sec,
    )


def scan_local_recordings(save_dir: Path) -> list[RecordingEntry]:
    """ローカル保存先フォルダ配下の録音ファイル（.m4a / .mp3）を走査して一覧を返す。"""
    root = save_dir.expanduser()
    if not root.is_dir():
        return []
    root_resolved = root.resolve()

    entries: list[RecordingEntry] = []
    for path in root.rglob("*"):
        if path.is_symlink() or not path.is_file() or path.suffix.lower() not in AUDIO_EXTENSIONS:
            continue
        try:
            resolved = path.resolve()
            if not resolved.is_relative_to(root_resolved):
                continue
            stat = path.stat()
        except OSError as exc:
            logger.warning("録音ファイルの属性取得に失敗しました (%s): %s", path, exc)
            continue
        rel = path.relative_to(root).as_posix()
        mtime = datetime.fromtimestamp(stat.st_mtime)
        dur = probe_audio_duration(path)
        entries.append(
            parse_recording_entry(rel, stat.st_size, fallback_mtime=mtime, duration_sec=dur)
        )
    return entries


def sanitize_sheet_name(name: str, used: set[str]) -> str:
    """Excel のシート名制約（禁止文字・31文字上限・重複不可）に適合する名前を返す。"""
    cleaned = _SHEET_INVALID_RE.sub("_", (name or "").strip()).strip("'")
    if not cleaned:
        cleaned = "未分類"
    base = cleaned[:31]
    candidate = base
    counter = 2
    while candidate.lower() in used:
        suffix = f"_{counter}"
        candidate = f"{base[: 31 - len(suffix)]}{suffix}"
        counter += 1
    used.add(candidate.lower())
    return candidate


def _sort_entries(entries: list[RecordingEntry]) -> list[RecordingEntry]:
    """録音日時の新しい順（降順）、同一日時はファイル名昇順で並べる。"""
    return sorted(entries, key=lambda e: (e.recorded_at, e.filename), reverse=True)


@lru_cache(maxsize=1)
def _catalog_vba_bin() -> bytes:
    """`catalog_macro.bas` から vbaProject.bin バイト列を生成してキャッシュする。"""
    source = _MACRO_BAS_PATH.read_text(encoding="utf-8")
    return build_vba_project_bin(MACRO_MODULE_NAME, source)


def get_gsheet_macro_source() -> str:
    """Google スプレッドシート用 Apps Script (`catalog_macro.gs`) のソースコードを返す。"""
    return _MACRO_GS_PATH.read_text(encoding="utf-8")


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_cell_text(value: str) -> str:
    """Excel / Google スプレッドシートの数式インジェクションを防ぐため先頭記号を無害化する。"""
    if value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def _populate_sheet(ws, entries: list[RecordingEntry], *, is_first_sheet: bool = False) -> None:
    header_font = Font(bold=True, color="1F2937")
    header_fill = PatternFill(fill_type="solid", start_color="DCE8F7", end_color="DCE8F7")

    ws.append(list(_HEADERS))
    for col_idx in range(1, len(_HEADERS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = Alignment(vertical="center")

    if is_first_sheet:
        ws.row_dimensions[1].height = 26

    for entry in _sort_entries(entries):
        size_mb = round(entry.size_bytes / (1024 * 1024), 2)
        ws.append(
            [
                sanitize_cell_text(entry.recorded_at),
                sanitize_cell_text(entry.station),
                sanitize_cell_text(entry.title),
                sanitize_cell_text(entry.filename),
                format_duration(entry.duration_sec),
                size_mb,
            ]
        )
        ws.cell(row=ws.max_row, column=6).number_format = '#,##0.00" MB"'

    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(_HEADERS))}{max(1, ws.max_row)}"

    # 見やすい列幅を自動調整（日本語の全角文字を考慮して余裕を持たせる）
    min_widths = (20, 18, 34, 38, 12, 14)
    for col_idx, min_w in enumerate(min_widths, start=1):
        max_len = min_w
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row, min_col=col_idx, max_col=col_idx):
            val = str(row[0].value or "")
            visual_len = sum(2 if ord(ch) > 127 else 1 for ch in val) + 2
            if visual_len > max_len:
                max_len = visual_len
        ws.column_dimensions[get_column_letter(col_idx)].width = min(max_len, 70)

    if is_first_sheet:
        # マクロ実行ボタン配置スペース（G1 セル）
        ws.column_dimensions["G"].width = 20


def _build_catalog_workbook(
    entries: list[RecordingEntry], *, reserve_button_space: bool
) -> Workbook:
    wb = Workbook()
    used_names: set[str] = set()

    all_ws = wb.active
    all_ws.title = sanitize_sheet_name(ALL_SHEET_NAME, used_names)
    _populate_sheet(all_ws, entries, is_first_sheet=reserve_button_space)

    grouped: dict[str, list[RecordingEntry]] = defaultdict(list)
    for entry in entries:
        grouped[entry.station].append(entry)

    for station_name in sorted(grouped.keys()):
        ws = wb.create_sheet(title=sanitize_sheet_name(station_name, used_names))
        _populate_sheet(ws, grouped[station_name])
    return wb


def write_catalog_workbook_xlsx(entries: list[RecordingEntry], output_path: Path) -> Path:
    """Google スプレッドシートへのインポート用に純粋な .xlsx ファイルを書き出す。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = _build_catalog_workbook(entries, reserve_button_space=False)

    fd, tmp_name = tempfile.mkstemp(
        prefix=".aircheck_gsheet_", suffix=".xlsx", dir=output_path.parent
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        wb.save(tmp_path)
        os.replace(tmp_path, output_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return output_path


def write_catalog_xlsx(entries: list[RecordingEntry], output_path: Path) -> Path:
    """録音一覧を「一覧（すべて）」＋ラジオ局ごとのシートに分けたマクロ付き Excel (.xlsm) として保存する。"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = _build_catalog_workbook(entries, reserve_button_space=True)

    fd_raw, tmp_raw_name = tempfile.mkstemp(
        prefix=".aircheck_catalog_raw_", suffix=".xlsx", dir=output_path.parent
    )
    os.close(fd_raw)
    tmp_raw_path = Path(tmp_raw_name)

    fd_xlsm, tmp_xlsm_name = tempfile.mkstemp(
        prefix=".aircheck_catalog_", suffix=".xlsm", dir=output_path.parent
    )
    os.close(fd_xlsm)
    tmp_xlsm_path = Path(tmp_xlsm_name)
    try:
        wb.save(tmp_raw_path)
        embed_macro_and_button(
            tmp_raw_path,
            tmp_xlsm_path,
            vba_bin=_catalog_vba_bin(),
            macro_name=MACRO_ENTRY_POINT,
            button_caption=BUTTON_CAPTION,
        )
        os.replace(tmp_xlsm_path, output_path)
    except Exception:
        tmp_xlsm_path.unlink(missing_ok=True)
        raise
    finally:
        tmp_raw_path.unlink(missing_ok=True)
    return output_path


def update_local_catalog(save_dir: Path) -> Path:
    """保存先フォルダ内の録音ファイルをスキャンし、AirCheck_録音一覧.xlsm を作成・更新する。"""
    root = save_dir.expanduser()
    entries = scan_local_recordings(root)
    return write_catalog_xlsx(entries, root / CATALOG_FILENAME)
