from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from aircheck.core import logging_setup, models, timeutil
from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import OutputFormat, Program, ServiceType
from aircheck.media.recorder import build_ffmpeg_command
from aircheck.services.radiko import RadikoClient

JST = ZoneInfo("Asia/Tokyo")


def test_now_jst():
    # ローカルのタイムゾーンに関係なく JST の naive datetime を返す
    expected = datetime.now(JST).replace(tzinfo=None)
    actual = timeutil.now_jst()
    assert actual.tzinfo is None
    assert abs(actual - expected) < timedelta(seconds=5)


def test_today_jst(monkeypatch):
    monkeypatch.setattr(timeutil, "now_jst", lambda: datetime(2026, 11, 28, 23, 59))
    assert timeutil.today_jst() == date(2026, 11, 28)


def test_program_on_air_uses_jst(monkeypatch):
    prog = Program(
        station_id="TBS",
        station_name="TBS",
        service=ServiceType.RADIKO,
        title="T",
        start_time=datetime(2026, 11, 28, 8, 0),
        end_time=datetime(2026, 11, 28, 9, 0),
    )
    monkeypatch.setattr(models, "now_jst", lambda: datetime(2026, 11, 28, 8, 30))
    assert prog.is_on_air is True
    assert prog.is_past is False
    monkeypatch.setattr(models, "now_jst", lambda: datetime(2026, 11, 28, 9, 0))
    assert prog.is_on_air is False
    assert prog.is_past is True


def test_available_dates_use_jst(monkeypatch):
    from aircheck.services import radiko as radiko_mod
    from aircheck.services import radiru as radiru_mod

    monkeypatch.setattr(radiko_mod, "today_jst", lambda: date(2026, 11, 28))
    monkeypatch.setattr(radiru_mod, "today_jst", lambda: date(2026, 11, 28))
    assert RadikoClient.available_dates()[-1] == date(2026, 11, 28)
    assert radiru_mod.RadiruClient.available_dates()[1] == date(2026, 11, 28)


def test_load_settings_backs_up_corrupt_file(tmp_path: Path, caplog):
    store = ConfigStore(config_dir=tmp_path)
    store.ensure_dir()
    store.settings_file.write_text("{bad json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        settings = store.load_settings()
    assert isinstance(settings, AppSettings)
    backups = list(tmp_path.glob("settings.json.broken-*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == "{bad json"
    assert not store.settings_file.exists()
    assert "settings.json" in caplog.text


def test_load_favorites_backs_up_corrupt_file(tmp_path: Path, caplog):
    store = ConfigStore(config_dir=tmp_path)
    store.ensure_dir()
    store.favorites_file.write_text("{bad json", encoding="utf-8")
    with caplog.at_level(logging.WARNING):
        assert store.load_favorites() == []
    assert len(list(tmp_path.glob("favorites.json.broken-*"))) == 1
    assert "favorites.json" in caplog.text


def test_backup_corrupt_file_rename_failure(tmp_path: Path, monkeypatch, caplog):
    store = ConfigStore(config_dir=tmp_path)
    store.ensure_dir()
    store.settings_file.write_text("{bad json", encoding="utf-8")

    def _fail(self, target):
        raise OSError("read-only")

    monkeypatch.setattr(Path, "rename", _fail)
    with caplog.at_level(logging.ERROR):
        assert isinstance(store.load_settings(), AppSettings)
    assert "退避に失敗" in caplog.text


def test_build_ffmpeg_command_has_reconnect(tmp_path: Path):
    cmd = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "a.m4a",
        output_format=OutputFormat.M4A,
    )
    idx_input = cmd.index("-i")
    for opt in ("-reconnect", "-reconnect_on_network_error", "-reconnect_on_http_error"):
        assert opt in cmd
        assert cmd.index(opt) < idx_input
    assert "-reconnect_streamed" not in cmd
    assert cmd[cmd.index("-reconnect_delay_max") + 1] == "30"

    # ローカルファイル入力では http 用オプションを付けない（ffmpeg がエラーになるため）
    local = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url=str(tmp_path / "stream.m3u8"),
        output_path=tmp_path / "b.m4a",
        output_format=OutputFormat.M4A,
    )
    assert "-reconnect" not in local


def test_setup_logging(tmp_path: Path):
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        log_file = logging_setup.setup_logging(tmp_path / "logs")
        assert log_file == tmp_path / "logs" / "aircheck.log"
        # httpx のリクエストごとの INFO ログは抑制する
        assert logging.getLogger("httpx").level == logging.WARNING
        # 2 回呼んでもハンドラは重複しない
        logging_setup.setup_logging(tmp_path / "logs")
        ours = [h for h in root.handlers if isinstance(h, RotatingFileHandler) and h not in before]
        assert len(ours) == 1
        logging.getLogger("aircheck.test").warning("hello")
        ours[0].flush()
        assert "hello" in log_file.read_text(encoding="utf-8")
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_setup_logging_default_dir(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path))
    root = logging.getLogger()
    before = list(root.handlers)
    try:
        assert logging_setup.setup_logging() == tmp_path / "logs" / "aircheck.log"
    finally:
        for h in list(root.handlers):
            if h not in before:
                root.removeHandler(h)
                h.close()


def test_detect_area_fallback_logs_warning(httpx_mock, caplog):
    httpx_mock.add_response(url="https://radiko.jp/area", text="<html>no area</html>")
    client = RadikoClient()
    try:
        with caplog.at_level(logging.WARNING):
            assert client.detect_area() == "JP13"
    finally:
        client.close()
    assert "JP13" in caplog.text


def test_logout_failure_logs_warning(httpx_mock, caplog):
    httpx_mock.add_exception(httpx.ConnectError("down"))
    client = RadikoClient()
    try:
        with caplog.at_level(logging.WARNING):
            client.logout()
    finally:
        client.close()
    assert client.is_premium is False
    assert "ログアウト" in caplog.text


def test_get_live_stream_parses_url_elements(httpx_mock):
    # 2026-11 時点の radiko は <item> ではなく <url> 要素でストリーム一覧を返す
    httpx_mock.add_response(
        url="https://radiko.jp/v2/api/auth1",
        headers={
            "x-radiko-authtoken": "tok",
            "x-radiko-keyoffset": "0",
            "x-radiko-keylength": "16",
        },
    )
    httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="JP13,Tokyo\n")
    httpx_mock.add_response(
        url="https://radiko.jp/v2/station/stream_smh_multi/TBS.xml",
        text="""<?xml version="1.0" encoding="UTF-8" ?>
        <urls>
          <url areafree="0">
            <playlist_create_url>https://example.radiko/b.m3u8</playlist_create_url>
          </url>
          <url areafree="1">
            <playlist_create_url>https://example.radiko/c.m3u8</playlist_create_url>
          </url>
        </urls>""",
    )
    client = RadikoClient()
    try:
        url, headers = client.get_live_stream("TBS", areafree=True)
    finally:
        client.close()
    assert url == "https://example.radiko/c.m3u8"
    assert headers == {"X-Radiko-AuthToken": "tok"}


def test_build_ffmpeg_command_local_playlist_whitelist(tmp_path: Path):
    # ローカルの m3u8（中身は https のセグメント）を読むため protocol_whitelist を指定する
    playlist = tmp_path / "tf.m3u8"
    cmd = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url=str(playlist),
        output_path=tmp_path / "a.m4a",
        output_format=OutputFormat.M4A,
    )
    idx = cmd.index("-protocol_whitelist")
    assert cmd[idx + 1] == "file,http,https,tcp,tls,crypto"
    assert idx < cmd.index("-i")
    # 無劣化（コーデックコピー）のまま
    assert cmd[cmd.index("-acodec") + 1] == "copy"
    remote = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "b.m4a",
        output_format=OutputFormat.M4A,
    )
    assert "-protocol_whitelist" not in remote
