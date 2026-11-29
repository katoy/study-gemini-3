from __future__ import annotations

import struct
import zipfile
from datetime import datetime
from pathlib import Path

import pytest
from openpyxl import load_workbook

from aircheck.core import catalog as catalog_mod
from aircheck.core.catalog import (
    ALL_SHEET_NAME,
    BUTTON_CAPTION,
    CATALOG_FILENAME,
    MACRO_ENTRY_POINT,
    format_duration,
    get_gsheet_macro_source,
    parse_recording_entry,
    probe_audio_duration,
    sanitize_sheet_name,
    scan_local_recordings,
    update_local_catalog,
    write_catalog_workbook_xlsx,
    write_catalog_xlsx,
)
from aircheck.core.vba_builder import ovba_compress


def test_parse_recording_entry_and_sheet_name_sanitization():
    # オリジナルアプリ形式: [局名]番組名_YYYYMMDDHHMMSS
    e1 = parse_recording_entry(
        "TBSラジオ/[TBSラジオ]朝の情報番組_20261129060000.m4a",
        size_bytes=2 * 1024 * 1024,
    )
    assert e1.station == "TBSラジオ"
    assert e1.recorded_at == "2026-11-29 06:00:00"
    assert e1.title == "朝の情報番組"
    assert e1.ext == "M4A"

    # 直下配置（局フォルダなし）・タイムフリー・重複連番付き
    e2 = parse_recording_entry("[文化放送]夜番組(TimeFree)_20261128220000_1.mp3", size_bytes=1024)
    assert e2.station == "文化放送"
    assert e2.title == "夜番組(TimeFree)"
    assert e2.recorded_at == "2026-11-28 22:00:00"
    assert e2.ext == "MP3"

    # 2階層サブフォルダ (らじる★らじる/聴き逃しサービス/...) のパース
    e_nested = parse_recording_entry(
        "らじる★らじる/聴き逃しサービス/[らじる★らじる 聴き逃しサービス]朗読・音風景 やなせたかし 第5回 晩年の詩_20250815192500.m4a",
        size_bytes=4096,
    )
    assert e_nested.station == "らじる★らじる 聴き逃しサービス"
    assert e_nested.title == "朗読・音風景 やなせたかし 第5回 晩年の詩"
    assert e_nested.recorded_at == "2025-08-15 19:25:00"

    # 旧形式 ([局名]_YYYYMMDDHHMMSS_番組名) も後方互換でパース可能
    e_legacy = parse_recording_entry("[文化放送]_20261128220000_旧形式番組.mp3", size_bytes=1024)
    assert e_legacy.station == "文化放送"
    assert e_legacy.title == "旧形式番組"
    assert e_legacy.recorded_at == "2026-11-28 22:00:00"

    # 不正日時・フォーマット外ファイルは fallback_mtime と「未分類」にフォールバック
    fb = datetime(2026, 11, 29, 7, 0, 0)
    e3 = parse_recording_entry("[TBS]不正日時_99999999999999.m4a", size_bytes=512, fallback_mtime=fb)
    assert e3.recorded_at == "2026-11-29 07:00:00"
    e4 = parse_recording_entry("memo.m4a", size_bytes=100, fallback_mtime=fb)
    assert e4.station == "未分類"
    assert e4.title == "memo"

    # シート名サニタイズ（禁止文字・空文字・31文字制限・重複）
    used: set[str] = set()
    assert sanitize_sheet_name("  ", used) == "未分類"
    assert sanitize_sheet_name("未分類", used) == "未分類_2"
    assert sanitize_sheet_name("A/B:C*D?E[F]G", used) == "A_B_C_D_E_F_G"
    long_name = "あ" * 40
    s1 = sanitize_sheet_name(long_name, used)
    s2 = sanitize_sheet_name(long_name, used)
    assert len(s1) == 31 and len(s2) == 31 and s1 != s2


def _make_minimal_mp4_with_duration(timescale: int, duration: int) -> bytes:
    """テスト用に moov/mvhd (version 0) を持つ最小 MP4 バイナリを生成する。"""
    mvhd_payload = struct.pack(">B3sIIII", 0, b"\x00\x00\x00", 0, 0, timescale, duration)
    mvhd_box = struct.pack(">I4s", 8 + len(mvhd_payload), b"mvhd") + mvhd_payload
    moov_box = struct.pack(">I4s", 8 + len(mvhd_box), b"moov") + mvhd_box
    ftyp_box = struct.pack(">I4s4sI", 16, b"ftyp", b"M4A ", 0)
    return ftyp_box + moov_box


def test_scan_and_update_local_catalog_excel(tmp_path: Path, monkeypatch):
    # 存在しないディレクトリは空リスト
    assert scan_local_recordings(tmp_path / "missing") == []

    # ラジオ局ごとのファイルと無関係ファイルを作成（1件は有効な MP4 mvhd で 1時間30分5秒）
    tbs_dir = tmp_path / "TBSラジオ"
    nhk_dir = tmp_path / "NHKラジオ第1"
    tbs_dir.mkdir()
    nhk_dir.mkdir()
    (tbs_dir / "[TBSラジオ]古い番組_20261128100000.m4a").write_bytes(b"a" * 2048)
    (tbs_dir / "[TBSラジオ]新しい番組_20261129060000.m4a").write_bytes(
        _make_minimal_mp4_with_duration(1000, 5405 * 1000)
    )
    (nhk_dir / "[NHKラジオ第1]ラジオ体操_20261129050000.mp3").write_bytes(b"c" * 1024)
    (tmp_path / "ignore.txt").write_text("not audio", encoding="utf-8")

    assert format_duration(None) == ""
    assert format_duration(5405.0) == "01:30:05"
    assert probe_audio_duration(tbs_dir / "[TBSラジオ]新しい番組_20261129060000.m4a") == 5405.0

    xlsm = update_local_catalog(tmp_path)
    assert xlsm == tmp_path / CATALOG_FILENAME
    assert xlsm.suffix == ".xlsm"
    assert xlsm.is_file()

    wb = load_workbook(xlsm, keep_vba=True)
    assert wb.sheetnames == [ALL_SHEET_NAME, "NHKラジオ第1", "TBSラジオ"]

    all_ws = wb[ALL_SHEET_NAME]
    assert [all_ws.cell(1, c).value for c in range(1, 7)] == [
        "放送日時",
        "ラジオ局",
        "番組名",
        "ファイル名",
        "長さ",
        "サイズ",
    ]
    assert all_ws.max_row == 4  # ヘッダ + 3 件
    # 日時降順（新しい順）で並んでいる
    assert all_ws.cell(2, 3).value == "新しい番組"
    assert all_ws.cell(2, 4).value == "[TBSラジオ]新しい番組_20261129060000.m4a"
    assert all_ws.cell(2, 5).value == "01:30:05"
    assert all_ws.cell(2, 6).number_format == '#,##0.00" MB"'
    assert all_ws.cell(3, 3).value == "ラジオ体操"
    assert all_ws.cell(4, 3).value == "古い番組"
    assert all_ws.freeze_panes == "A2"
    assert all_ws.row_dimensions[1].height == 26
    assert all_ws.column_dimensions["G"].width == 20

    tbs_ws = wb["TBSラジオ"]
    assert tbs_ws.max_row == 3
    assert tbs_ws.cell(2, 3).value == "新しい番組"
    assert tbs_ws.cell(2, 5).value == "01:30:05"
    assert tbs_ws.cell(3, 3).value == "古い番組"

    nhk_ws = wb["NHKラジオ第1"]
    assert nhk_ws.max_row == 2
    assert nhk_ws.cell(2, 4).value == "[NHKラジオ第1]ラジオ体操_20261129050000.mp3"
    wb.close()

    # マクロ (vbaProject.bin) と先頭シートの実行ボタン (vmlDrawing1.vml) が埋め込まれていること
    with zipfile.ZipFile(xlsm, "r") as zf:
        names = set(zf.namelist())
        assert "xl/vbaProject.bin" in names
        assert "xl/drawings/vmlDrawing1.vml" in names
        assert "xl/worksheets/_rels/sheet1.xml.rels" in names

        vba_bin = zf.read("xl/vbaProject.bin")
        assert vba_bin.startswith(b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1")

        vml_xml = zf.read("xl/drawings/vmlDrawing1.vml").decode("utf-8")
        assert f"<x:FmlaMacro>{MACRO_ENTRY_POINT}</x:FmlaMacro>" in vml_xml
        assert BUTTON_CAPTION in vml_xml
        assert 'ObjectType="Button"' in vml_xml

        ct_xml = zf.read("[Content_Types].xml").decode("utf-8")
        assert "application/vnd.ms-excel.sheet.macroEnabled.main+xml" in ct_xml
        assert "application/vnd.ms-office.vbaProject" in ct_xml
        assert "application/vnd.openxmlformats-officedocument.vmlDrawing" in ct_xml

        sheet1_xml = zf.read("xl/worksheets/sheet1.xml").decode("utf-8")
        assert 'codeName="Sheet1"' in sheet1_xml
        assert '<legacyDrawing r:id="rIdVml1"/>' in sheet1_xml

        wb_xml = zf.read("xl/workbook.xml").decode("utf-8")
        assert 'codeName="ThisWorkbook"' in wb_xml

    # scan_local_recordings で stat OSError が起きたファイルはスキップ
    orig_stat = Path.stat

    def _flaky_stat(self: Path, *args, **kwargs):
        if self.name.endswith(".mp3"):
            raise OSError("gone")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _flaky_stat)
    assert len(scan_local_recordings(tmp_path)) == 2
    monkeypatch.undo()

    # write_catalog_xlsx の保存失敗時に一時ファイルが残らないこと
    monkeypatch.setattr(catalog_mod.os, "replace", lambda _s, _d: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(OSError):
        write_catalog_xlsx([], tmp_path / "fail.xlsm")
    assert list(tmp_path.glob(".aircheck_catalog_*")) == []


def _ovba_decompress(blob: bytes) -> bytes:
    """Test helper implementing MS-OVBA 2.4.1.3.1 decompression."""
    assert blob[0] == 0x01
    pos = 1
    out = bytearray()
    while pos < len(blob):
        header = struct.unpack_from("<H", blob, pos)[0]
        pos += 2
        chunk_size = (header & 0x0FFF) + 1
        is_compressed = (header & 0x8000) != 0
        chunk_end = pos + chunk_size
        if not is_compressed:
            out.extend(blob[pos:chunk_end])
            pos = chunk_end
            continue
        chunk_start_out = len(out)
        while pos < chunk_end:
            flags = blob[pos]
            pos += 1
            for bit in range(8):
                if pos >= chunk_end:
                    break
                if flags & (1 << bit):
                    token = struct.unpack_from("<H", blob, pos)[0]
                    pos += 2
                    decompressed_offset = len(out) - chunk_start_out
                    bit_count = 4
                    while (1 << bit_count) < decompressed_offset:
                        bit_count += 1
                    length_mask = 0xFFFF >> bit_count
                    copy_len = (token & length_mask) + 3
                    copy_off = (token >> (16 - bit_count)) + 1
                    for _ in range(copy_len):
                        out.append(out[-copy_off])
                else:
                    out.append(blob[pos])
                    pos += 1
    return bytes(out)


def test_ovba_compress_roundtrip():
    # Repetitive multi-chunk text (> 4096 bytes)
    sample_text = ("Sub RebuildCatalog()\r\n    Dim x As Long\r\nEnd Sub\r\n" * 200).encode("cp932")
    assert len(sample_text) > 8192
    assert _ovba_decompress(ovba_compress(sample_text)) == sample_text

    # Incompressible 4096-byte chunk forces raw fallback (0x3FFF)
    incompressible = bytes((i * 73 + (i >> 3) * 19 + (i * i) % 251) & 0xFF for i in range(4096))
    compressed = ovba_compress(incompressible)
    assert _ovba_decompress(compressed) == incompressible


def test_gsheet_catalog_xlsx_and_gas_macro(tmp_path: Path, monkeypatch):
    entries = [
        parse_recording_entry("TBSラジオ/[TBSラジオ]朝番組_20261129060000.m4a", 2048),
    ]
    out = write_catalog_workbook_xlsx(entries, tmp_path / "gsheet.xlsx")
    assert out.is_file()
    with zipfile.ZipFile(out, "r") as zf:
        names = set(zf.namelist())
        assert "xl/vbaProject.bin" not in names
        assert "xl/drawings/vmlDrawing1.vml" not in names
    wb = load_workbook(out)
    assert wb.sheetnames == [ALL_SHEET_NAME, "TBSラジオ"]
    wb.close()

    gas = get_gsheet_macro_source()
    assert "function onOpen()" in gas
    assert "function rebuildCatalog()" in gas
    assert "DriveApp.getFileById" in gas
    assert "SpreadsheetApp.getActiveSpreadsheet()" in gas
    assert "readDriveMp4DurationSec_" in gas
    assert "parseMp4DurationBytes_" in gas

    monkeypatch.setattr(catalog_mod.os, "replace", lambda _s, _d: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        write_catalog_workbook_xlsx(entries, tmp_path / "fail_gs.xlsx")
    assert list(tmp_path.glob(".aircheck_gsheet_*")) == []
