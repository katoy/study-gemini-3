"""Core / CLI / App モジュールの未カバー分岐を網羅するテスト。"""

from __future__ import annotations

import json
import logging
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
from keyring.errors import KeyringError

from aircheck import app as app_mod
from aircheck import cli as cli_mod
from aircheck.core import catalog as catalog_mod
from aircheck.core import config as config_mod
from aircheck.core import logging_setup as log_mod
from aircheck.core import netutil as net_mod
from aircheck.core import vba_builder as vba_mod
from aircheck.core.config import ConfigStore, _sanitize_ui_scale


def test_netutil_full_coverage(monkeypatch):
    # 空 URL
    with pytest.raises(ValueError):
        net_mod.validate_public_http_url("")
    # ホスト名なし
    with pytest.raises(ValueError):
        net_mod.validate_public_http_url("https:///path")
    # allowed_hosts 一致・不一致
    assert net_mod.validate_public_http_url("https://sub.nhk.or.jp/a", allowed_hosts=("nhk.or.jp",)) == "https://sub.nhk.or.jp/a"
    with pytest.raises(ValueError):
        net_mod.validate_public_http_url("https://evil.example/a", allowed_hosts=("nhk.or.jp",))

    # resolve_dns=True: プライベート IP を返したら拒否、不正 IP 文字列スキップ、パブリック IP は許可、OSError は無視
    monkeypatch.setattr(
        net_mod.socket,
        "getaddrinfo",
        lambda host, port: [
            (0, 0, 0, "", ("not-an-ip", 443)),
            (0, 0, 0, "", ("127.0.0.1", 443)),
        ],
    )
    with pytest.raises(ValueError, match="禁止された IP"):
        net_mod.validate_public_http_url("https://rebind.example/a", resolve_dns=True)

    monkeypatch.setattr(
        net_mod.socket,
        "getaddrinfo",
        lambda host, port: [(0, 0, 0, "", ("93.184.216.34", 80))],
    )
    assert net_mod.validate_public_http_url("http://public.example/a", resolve_dns=True) == "http://public.example/a"

    monkeypatch.setattr(
        net_mod.socket,
        "getaddrinfo",
        lambda host, port: (_ for _ in ()).throw(OSError("dns down")),
    )
    assert net_mod.validate_public_http_url("https://offline.example/a", resolve_dns=True) == "https://offline.example/a"

    # same_origin: 欠損 URL は False
    assert net_mod.same_origin("not-a-url", "https://a.example") is False
    # compute_retry_delay: 無効な Retry-After は指数バックオフ＋ジッターへフォールバック
    delay = net_mod.compute_retry_delay(1, "invalid-date", base=0.5, cap=5.0)
    assert 1.0 <= delay <= 1.25


def test_catalog_mp4_edges_and_ffprobe(tmp_path: Path, monkeypatch):
    # parse_mp4_duration_bytes: 空・短すぎ・先頭近傍 mvhd・version 1・不正サイズ
    assert catalog_mod.parse_mp4_duration_bytes(b"short") is None
    assert catalog_mod.parse_mp4_duration_bytes(b"mvhd" + b"\x00" * 30) is None
    # version 1 mvhd
    mvhd_v1_payload = bytes([1, 0, 0, 0]) + b"\x00" * 16 + struct.pack(">IQ", 1000, 5000)
    mvhd_v1_box = struct.pack(">I4s", 8 + len(mvhd_v1_payload), b"mvhd") + mvhd_v1_payload
    assert catalog_mod.parse_mp4_duration_bytes(mvhd_v1_box) == pytest.approx(5.0)

    # _read_mp4_duration: 16 bytes 未満
    tiny = tmp_path / "tiny.m4a"
    tiny.write_bytes(b"12345")
    assert catalog_mod._read_mp4_duration(tiny) is None

    # 64-bit extended box size (box_size == 1) + moov 内の 64-bit mvhd (version 1) + box_size == 0
    mvhd_v1_ext = struct.pack(">I4sQ", 1, b"mvhd", 16 + len(mvhd_v1_payload)) + mvhd_v1_payload
    moov_ext = struct.pack(">I4sQ", 1, b"moov", 16 + len(mvhd_v1_ext)) + mvhd_v1_ext
    f_ext = tmp_path / "ext.m4a"
    f_ext.write_bytes(moov_ext)
    assert catalog_mod._read_mp4_duration(f_ext) == pytest.approx(5.0)

    # box_size == 0 (残り全体が moov) & 子に未知バージョン mvhd
    bad_ver_mvhd = struct.pack(">I4s", 8 + 20, b"mvhd") + bytes([9]) + b"\x00" * 19
    moov_zero = struct.pack(">I4s", 0, b"moov") + struct.pack(">I4s", 0, b"free")
    f_zero = tmp_path / "zero.m4a"
    f_zero.write_bytes(moov_zero)
    assert catalog_mod._read_mp4_duration(f_zero) is None

    f_badv = tmp_path / "badv.m4a"
    f_badv.write_bytes(struct.pack(">I4s", 8 + len(bad_ver_mvhd), b"moov") + bad_ver_mvhd)
    assert catalog_mod._read_mp4_duration(f_badv) is None

    # 途中切れヘッダ / 破損サイズ / OSError
    for idx, blob in enumerate(
        (
            struct.pack(">I4s", 1, b"ftyp") + b"\x00" * 4,  # 64bit 拡張途中切れ
            struct.pack(">I4s", 4, b"ftyp") + b"\x00" * 20,  # box_size < 8
            struct.pack(">I4s", 24, b"moov") + struct.pack(">I4s", 1, b"mvhd") + b"\x00" * 4,  # 子 64bit 途中切れ
            struct.pack(">I4s", 24, b"moov") + struct.pack(">I4s", 4, b"mvhd") + b"\x00" * 8,  # 子 csize < 8
            struct.pack(">I4s", 16, b"moov") + struct.pack(">I4s", 8, b"mvhd"),  # 空 mvhd payload
            struct.pack(">I4s", 12, b"moov") + b"xxxx",  # 子ヘッダ不足
        )
    ):
        p = tmp_path / f"corrupt_{idx}.m4a"
        p.write_bytes(blob)
        assert catalog_mod._read_mp4_duration(p) is None

    assert catalog_mod._read_mp4_duration(tmp_path / "missing.m4a") is None

    # probe_audio_duration: ffprobe なし / 成功 / タイムアウト
    mp3 = tmp_path / "a.mp3"
    mp3.write_bytes(b"ID3" + b"\x00" * 20)
    monkeypatch.setattr(catalog_mod.shutil, "which", lambda _n: None)
    orig_is_file = Path.is_file
    monkeypatch.setattr(
        Path,
        "is_file",
        lambda self: False if str(self).endswith("ffprobe") else orig_is_file(self),
    )
    assert catalog_mod.probe_audio_duration(mp3) is None

    monkeypatch.setattr(catalog_mod.shutil, "which", lambda _n: "/usr/bin/ffprobe")
    monkeypatch.setattr(
        catalog_mod.subprocess,
        "run",
        lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout="123.45\n", stderr=""),
    )
    assert catalog_mod.probe_audio_duration(mp3) == pytest.approx(123.45)

    monkeypatch.setattr(
        catalog_mod.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired("ffprobe", 3.0)),
    )
    assert catalog_mod.probe_audio_duration(mp3) is None

    # scan_local_recordings: stat OSError 分岐
    rec_dir = tmp_path / "scan_err"
    rec_dir.mkdir()
    bad_file = rec_dir / "x.m4a"
    bad_file.write_bytes(b"123")
    orig_stat = Path.stat

    def _boom_stat(self, *a, **kw):
        if self == bad_file:
            raise OSError("perm")
        return orig_stat(self, *a, **kw)

    monkeypatch.setattr(Path, "stat", _boom_stat)
    assert catalog_mod.scan_local_recordings(rec_dir) == []


def test_config_and_logging_edge_cases(tmp_path: Path, monkeypatch):
    # _sanitize_ui_scale: bool
    assert _sanitize_ui_scale(True) == 1.0
    assert _sanitize_ui_scale(-1.0) == 1.0

    # ensure_dir chmod OSError
    store = ConfigStore(config_dir=tmp_path / "cfg")
    monkeypatch.setattr(config_mod.os, "chmod", lambda *_a: (_ for _ in ()).throw(OSError("no chmod")))
    store.ensure_dir()

    # KeyringError ログ記録分岐
    monkeypatch.setattr(config_mod.keyring, "get_password", lambda *_a: (_ for _ in ()).throw(KeyringError("k")))
    monkeypatch.setattr(config_mod.keyring, "set_password", lambda *_a: (_ for _ in ()).throw(KeyringError("k")))
    monkeypatch.setattr(config_mod.keyring, "delete_password", lambda *_a: (_ for _ in ()).throw(KeyringError("k")))
    assert store.get_radiko_password("u@e") == ""
    assert store.set_radiko_password("u@e", "pw") is False
    store.delete_radiko_password("u@e")

    # favorites.json: ルートが dict → 退避 / 要素に非 dict や不正 service あり → 個別スキップ
    store.favorites_file.write_text('{"not": "list"}', encoding="utf-8")
    assert store.load_favorites() == []
    assert list(store.config_dir.glob("favorites.json.broken-*"))

    store.favorites_file.write_text(
        json.dumps(["not-a-dict", {"station_id": "X", "name": "X", "service": "unknown"}]),
        encoding="utf-8",
    )
    assert store.load_favorites() == []

    # logging_setup: chmod OSError 分岐
    monkeypatch.setattr(log_mod.os, "chmod", lambda *_a: (_ for _ in ()).throw(OSError("no chmod")))
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        log_file = log_mod.setup_logging(log_dir=tmp_path / "logs")
        assert log_file.exists()
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_vba_builder_edge_cases(tmp_path: Path):
    # 不正な VBA 識別子
    with pytest.raises(ValueError):
        vba_mod.build_vba_project_bin("123bad", "Sub A()\nEnd Sub")
    with pytest.raises(ValueError):
        vba_mod.build_vba_project_bin("bad-name", "Sub A()\nEnd Sub")

    # _build_cfb DIFAT 上限超過
    big_blob = b"\x00" * (110 * 128 * 512)
    with pytest.raises(ValueError, match="DIFAT"):
        vba_mod._build_cfb([("Root Entry", 5, b"", [1]), ("Big", 2, big_blob, [])])

    # ovba_compress: 非圧縮チャンクフォールバック（ランダムな非圧縮データ 4096B）
    import random

    incompressible = random.Random(0).randbytes(4096)
    comp = vba_mod.ovba_compress(incompressible)
    assert comp[0] == 0x01 and len(comp) == 1 + 2 + 4096

    # パッチ系ヘルパのエッジケース（既に置換済み / rId 既存 / sheetViews なし）
    ct = '<Types><Default Extension="vml" ContentType="x"/><Override PartName="/xl/vbaProject.bin" ContentType="y"/></Types>'
    assert vba_mod._patch_content_types(ct) == ct

    wb_xml = '<workbook><workbookPr codeName="ThisWorkbook"/></workbook>'
    assert 'codeName="ThisWorkbook"' in vba_mod._patch_workbook_xml(wb_xml)
    wb_xml2 = "<workbook><sheets/></workbook>"
    assert '<workbookPr codeName="ThisWorkbook"/>' in vba_mod._patch_workbook_xml(wb_xml2)

    wb_rels = '<Relationships><Relationship Id="rIdVba1" Type="x" Target="vbaProject.bin"/></Relationships>'
    assert vba_mod._patch_workbook_rels(wb_rels) == wb_rels

    sh_xml = (
        '<worksheet xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<sheetPr codeName="Sheet1"/><sheetData/><legacyDrawing r:id="rIdVml1"/></worksheet>'
    )
    assert vba_mod._patch_sheet1_xml(sh_xml) == sh_xml
    sh_xml2 = "<worksheet><sheetData/></worksheet>"
    patched_sh2 = vba_mod._patch_sheet1_xml(sh_xml2)
    assert '<sheetPr codeName="Sheet1"/>' in patched_sh2 and '<legacyDrawing r:id="rIdVml1"/>' in patched_sh2

    sh_rels = '<Relationships><Relationship Id="rIdVml1" Type="x" Target="../drawings/vmlDrawing1.vml"/></Relationships>'
    assert vba_mod._patch_sheet1_rels(sh_rels) == sh_rels

    # embed_macro_and_button: xl/worksheets/_rels/sheet1.xml.rels が既存の場合
    src_xlsx = tmp_path / "in.xlsx"
    dst_xlsm = tmp_path / "out.xlsm"
    with zipfile.ZipFile(src_xlsx, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types></Types>")
        zf.writestr("xl/workbook.xml", "<workbook><sheets/></workbook>")
        zf.writestr("xl/_rels/workbook.xml.rels", "<Relationships></Relationships>")
        zf.writestr("xl/worksheets/sheet1.xml", "<worksheet><sheetData/></worksheet>")
        zf.writestr("xl/worksheets/_rels/sheet1.xml.rels", "<Relationships></Relationships>")
    vba_mod.embed_macro_and_button(
        src_xlsx,
        dst_xlsm,
        vba_bin=b"VBA",
        macro_name="CatalogMacro.RebuildCatalog",
        button_caption="再構築",
    )
    assert dst_xlsm.is_file()


def test_app_excepthook_and_cli_error_branches(tmp_path: Path, monkeypatch, capsys):
    # _install_excepthook: KeyboardInterrupt と一般例外
    seen: list[type] = []
    orig_hook = sys.excepthook
    monkeypatch.setattr(sys, "excepthook", lambda t, v, tb: seen.append(t))
    app_mod._install_excepthook()
    sys.excepthook(KeyboardInterrupt, KeyboardInterrupt(), None)
    sys.excepthook(RuntimeError, RuntimeError("boom"), None)
    assert seen == [KeyboardInterrupt, RuntimeError]
    monkeypatch.setattr(sys, "excepthook", orig_hook)

    # cli: --duration <= 0 & 予期しない例外 (RuntimeError)
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path))
    assert cli_mod.main(["record", "--station", "TBS", "--duration", "0"]) == 1
    assert "エラー:" in capsys.readouterr().err

    monkeypatch.setitem(cli_mod._COMMANDS, "ondemand", lambda _a, _s: (_ for _ in ()).throw(RuntimeError("unexpected")))
    assert cli_mod.main(["ondemand"]) == 1
    assert "予期しないエラー:" in capsys.readouterr().err
