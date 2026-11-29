from __future__ import annotations

import os
import stat
import time
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from PySide6.QtWidgets import QApplication
from pytest_httpx import HTTPXMock

from aircheck import cli as cli_mod
from aircheck.core import config as config_mod
from aircheck.core.config import AppSettings, ConfigStore, _atomic_write_text
from aircheck.core.filename import build_recording_path, sanitize_filename
from aircheck.core.models import OutputFormat, RecordingStatus, ServiceType
from aircheck.gui.widgets import image_cache as image_cache_mod
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.media import hls_prefetch as hp
from aircheck.media import player as player_mod
from aircheck.media import recorder as recorder_mod
from aircheck.media.player import RadioPlayer, _format_header_csv, _format_header_lines
from aircheck.media.recorder import RadioRecorder, build_ffmpeg_command
from aircheck.services.radiko import RadikoClient, RadikoError


def test_filename_security_sanitization(tmp_path: Path):
    # 制御文字・ヌルバイトを除去する
    assert sanitize_filename("番組\x00名\x1fテスト") == "番組_名_テスト"
    # 拡張子・局名からのパストラバーサルを防止する
    out = build_recording_path(tmp_path, "TBS", "番組", "../../evil.sh", timestamp=datetime(2026, 11, 28, 10, 0))
    assert out.parent == tmp_path / "TBS"
    assert out.suffix == ".evilsh"
    out_trav = build_recording_path(tmp_path, "../../evil", "番組", "m4a", timestamp=datetime(2026, 11, 28, 10, 0))
    assert out_trav.parent.parent == tmp_path
    out_empty = build_recording_path(tmp_path, "TBS", "番組", "...", timestamp=datetime(2026, 11, 28, 10, 0))
    assert out_empty.suffix == ".m4a"


def test_config_atomic_write_permissions_and_cleanup(tmp_path: Path, monkeypatch):
    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path / "rec")))
    mode = stat.S_IMODE(store.settings_file.stat().st_mode)
    assert mode == 0o600

    # os.replace 失敗時に一時ファイルが残らないこと
    monkeypatch.setattr(config_mod.os, "replace", lambda _s, _d: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        _atomic_write_text(tmp_path / "fail.json", "{}")
    assert list(tmp_path.glob(".fail.json.*.tmp")) == []


def test_recorder_and_player_injection_guards(tmp_path: Path, monkeypatch):
    # ffmpeg コマンド: 不正 URL（空・ハイフン始まり）と CRLF ヘッダ注入を拒否
    with pytest.raises(ValueError):
        build_ffmpeg_command("ffmpeg", "", tmp_path / "a.m4a", OutputFormat.M4A)
    with pytest.raises(ValueError):
        build_ffmpeg_command("ffmpeg", "-evil", tmp_path / "a.m4a", OutputFormat.M4A)
    with pytest.raises(ValueError):
        build_ffmpeg_command(
            "ffmpeg",
            "https://example.com/a.m3u8",
            tmp_path / "a.m4a",
            OutputFormat.M4A,
            headers={"X-Test": "ok\r\nInjected: yes"},
        )

    # プレイヤー: 不正ヘッダ（CRLF / カンマ）とハイフン始まり URL を拒否
    with pytest.raises(ValueError):
        _format_header_lines({"X-A": "1\n2"})
    with pytest.raises(ValueError):
        _format_header_csv({"X-A": "1,X-Evil: 2"})

    player = RadioPlayer()
    with pytest.raises(ValueError):
        player.play("-evil-option")


def test_player_vlc_launch_failure_cleans_up_ffmpeg(monkeypatch):
    terminated: list[bool] = []
    closed: list[bool] = []

    class FakeStdout:
        def close(self):
            closed.append(True)

    class FakeFfmpegProc:
        def __init__(self):
            self.stdout = FakeStdout()

        def terminate(self):
            terminated.append(True)

        def wait(self, timeout=None):
            return 0

    calls = 0

    def fake_popen(cmd, **kw):
        nonlocal calls
        calls += 1
        if calls == 1:
            return FakeFfmpegProc()
        raise FileNotFoundError("vlc not found")

    monkeypatch.setattr(player_mod.subprocess, "Popen", fake_popen)
    player = RadioPlayer(ffmpeg_path="ffmpeg", vlc_path="/missing/vlc")
    with pytest.raises(FileNotFoundError):
        player._launch_vlc("/missing/vlc", "https://example.com/a.m3u8", "T", {"X-Radiko-AuthToken": "tok"})
    assert terminated == [True]
    assert closed == [True]


def test_recorder_prefetch_popen_oserror_marks_job_error(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(recorder_mod, "prefetch_hls_vod", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        recorder_mod.subprocess,
        "Popen",
        lambda *_a, **_kw: (_ for _ in ()).throw(FileNotFoundError("ffmpeg missing")),
    )
    rec = RadioRecorder(ffmpeg_path="/no/such/ffmpeg")
    job = rec.start_recording(
        title="NoFfmpeg",
        station_name="NHK",
        service=ServiceType.RADIRU_ONDEMAND,
        stream_url="https://nhk.example/od.m3u8",
        output_path=tmp_path / "od.m4a",
    )
    for _ in range(100):
        if job.status == RecordingStatus.ERROR:
            break
        time.sleep(0.01)
    assert job.status == RecordingStatus.ERROR
    assert job.progress is not None and "ffmpeg" in job.progress.error_message


def test_hls_prefetch_security_limits_and_origin_header_isolation(httpx_mock: HTTPXMock, tmp_path: Path, monkeypatch):
    # 同一ホストのみに認証ヘッダを送り、別ホストには送らない
    assert hp._headers_for_url("https://a.example/seg.aac", "a.example", {"X-Auth": "1"}) == {"X-Auth": "1"}
    assert hp._headers_for_url("https://evil.example/seg.aac", "a.example", {"X-Auth": "1"}) is None
    assert hp._headers_for_url("https://a.example/seg.aac", None, {"X-Auth": "1"}) is None

    # 不正な拡張子は .ts にフォールバック
    assert hp._segment_suffix("https://cdn.example/a.tar.gz") == ".gz"
    assert hp._segment_suffix("https://cdn.example/a.weird_ext!") == ".ts"

    # 単一セグメントサイズ上限超過で例外送出
    monkeypatch.setattr(hp, "MAX_SEGMENT_BYTES", 4)
    m3u8 = tmp_path / "big.m3u8"
    m3u8.write_text("#EXTM3U\n#EXTINF:5.0,\nhttps://cdn.example/big.aac\n#EXT-X-ENDLIST\n", encoding="utf-8")
    httpx_mock.add_response(url="https://cdn.example/big.aac", content=b"12345678")
    with httpx.Client() as client:
        with pytest.raises(ValueError, match="上限"):
            hp.prefetch_hls_vod(str(m3u8), client=client)


def test_radiko_auth_invalid_offset_and_invalid_timefree_range(httpx_mock: HTTPXMock):
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={"x-radiko-authtoken": "tok", "x-radiko-keyoffset": "abc", "x-radiko-keylength": "16"},
    )
    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        with pytest.raises(RadikoError, match="invalid key"):
            client.authenticate()

    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={"x-radiko-authtoken": "tok", "x-radiko-keyoffset": "999", "x-radiko-keylength": "16"},
    )
    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)
        with pytest.raises(RadikoError, match="out-of-range"):
            client.authenticate()

        # 開始時刻 >= 終了時刻のタイムフリーはエラー
        t = datetime(2026, 11, 28, 10, 0)
        with pytest.raises(RadikoError):
            client.get_timefree_stream("TBS", t, t)
        with pytest.raises(RadikoError):
            client.get_timefree_record_source("TBS", t, t)


def test_image_loader_scheme_guard_size_limit_and_inflight_cleanup(httpx_mock: HTTPXMock, tmp_path: Path, monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])

    loader = ImageLoader(cache_dir=tmp_path)

    class SyncPool:
        def start(self, task):
            task.run()

    loader._pool = SyncPool()

    # http/https 以外のスキームは拒否
    assert loader.request("file:///etc/passwd") is None
    assert loader._in_flight == set()

    # サイズ上限超過時は破棄し、_in_flight / _tasks が確実に解放される
    monkeypatch.setattr(image_cache_mod, "MAX_IMAGE_BYTES", 4)
    httpx_mock.add_response(url="https://img.example/huge.png", content=b"12345678")
    loader.request("https://img.example/huge.png")
    app.processEvents()
    assert "https://img.example/huge.png" not in loader._in_flight
    assert len(loader._tasks) == 0


def test_cli_handles_invalid_timefree_range_and_errors(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path))
    # ft >= to
    rc = cli_mod.main(
        ["record-timefree", "--station", "TBS", "--ft", "20261128100000", "--to", "20261128090000"]
    )
    assert rc == 1
    assert "エラー:" in capsys.readouterr().err

    # 未知ハンドラ分岐の安全性
    monkeypatch.setattr(cli_mod, "_COMMANDS", {})
    assert cli_mod.main(["ondemand"]) == 0


def test_review_fixes_security_netutil_catalog_and_limits(tmp_path: Path):
    """レビュー対応で追加したセキュリティ・レート制御・メモリ上限・エラー処理の回帰テスト。"""
    from openpyxl import load_workbook

    from aircheck.core.catalog import (
        RecordingEntry,
        sanitize_cell_text,
        scan_local_recordings,
        write_catalog_workbook_xlsx,
    )
    from aircheck.core.models import RecordingJob
    from aircheck.core.netutil import (
        compute_retry_delay,
        is_retryable_status,
        same_origin,
        validate_public_http_url,
    )
    from aircheck.services.gdrive import validate_gdrive_folder_path
    from aircheck.services.radiko import RadikoClient
    from aircheck.services.radiru import RadiruClient

    # 1. SSRF / URL 検証 & オリジン比較 & リトライ判定
    assert validate_public_http_url("https://example.com/a.m3u8") == "https://example.com/a.m3u8"
    for bad_url in (
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal",
        "http://localhost:8080/x",
        "http://[::1]/x",
        "file:///etc/passwd",
        "-evil",
    ):
        with pytest.raises(ValueError):
            validate_public_http_url(bad_url)

    assert same_origin("https://a.example/x", "https://a.example:443/y") is True
    assert same_origin("https://a.example/x", "http://a.example/y") is False
    assert is_retryable_status(429) is True
    assert is_retryable_status(503) is True
    assert is_retryable_status(404) is False
    assert compute_retry_delay(0, "2", cap=5.0) == 2.0

    # 2. Excel / GAS 数式インジェクション対策 & シンボリックリンク除外
    assert sanitize_cell_text("=IMPORTDATA(\"http://evil\")").startswith("'")
    assert sanitize_cell_text("+1+1").startswith("'")
    assert sanitize_cell_text("-cmd").startswith("'")
    assert sanitize_cell_text("@SUM(A1)").startswith("'")
    assert sanitize_cell_text("通常の番組名") == "通常の番組名"

    out_xlsx = tmp_path / "cat.xlsx"
    write_catalog_workbook_xlsx(
        [
            RecordingEntry(
                station="TBS",
                recorded_at="2026-11-29 10:00:00",
                title="=HYPERLINK(\"http://evil\")",
                ext="M4A",
                size_bytes=1024,
                filename="=evil.m4a",
                rel_path="TBS/=evil.m4a",
            )
        ],
        out_xlsx,
    )
    wb = load_workbook(out_xlsx)
    ws = wb.active
    assert str(ws.cell(row=2, column=3).value).startswith("'")
    assert str(ws.cell(row=2, column=4).value).startswith("'")

    # シンボリックリンクは scan_local_recordings で無視される
    outside = tmp_path / "outside.m4a"
    outside.write_bytes(b"dummy")
    rec_dir = tmp_path / "recs"
    rec_dir.mkdir()
    (rec_dir / "link.m4a").symlink_to(outside)
    assert scan_local_recordings(rec_dir) == []

    # 3. RecordingJob.headers が repr に露出しないこと
    job = RecordingJob(
        job_id="j1",
        title="T",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "a.m4a",
        headers={"X-Radiko-AuthToken": "SUPER_SECRET_TOKEN"},
    )
    assert "SUPER_SECRET_TOKEN" not in repr(job)

    # 4. Google Drive フォルダパス検証
    assert validate_gdrive_folder_path("AirCheck/Sub") == "AirCheck/Sub"
    for bad_folder in ("../escape", "bad:colon", "-flag", "a\\b"):
        with pytest.raises(ValueError):
            validate_gdrive_folder_path(bad_folder)

    # 5. radiko / radiru 入力検証（パストラバーサル拒否）
    r_client = RadikoClient()
    try:
        with pytest.raises(ValueError):
            r_client.get_stations("../evil")
        with pytest.raises(ValueError):
            r_client.get_live_stream("../evil")
    finally:
        r_client.close()

    n_client = RadiruClient()
    try:
        n_client._areas_cache = {"tokyo": type("A", (), {"area_id": "tokyo", "area_name": "東京", "area_key": "130"})()}  # type: ignore[assignment]
        n_client._areas_cached_at = time.monotonic()
        with pytest.raises(ValueError):
            n_client.get_programs_by_date("tokyo", "../evil", datetime(2026, 11, 29).date())
    finally:
        n_client.close()
