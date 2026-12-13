from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import (
    AreaInfo,
    OnDemandEpisode,
    OnDemandSeries,
    Program,
    RecordingStatus,
    ServiceType,
    Station,
)
from aircheck.core.timeutil import now_jst, today_jst
from aircheck.gui.main_window import MainWindow


def _has_ffmpeg_and_ffprobe() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


def _generate_local_hls_stream(out_dir: Path, duration_sec: int = 2) -> Path:
    """Generate a real local HLS playlist (.m3u8 + .ts) with AAC audio using ffmpeg."""
    playlist = out_dir / "stream.m3u8"
    cmd = [
        "ffmpeg",
        "-y",
        "-loglevel",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={duration_sec}",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        "-f",
        "hls",
        "-hls_time",
        "1",
        "-hls_list_size",
        "0",
        str(playlist),
    ]
    subprocess.run(cmd, check=True)
    return playlist


def _ffprobe_audio_info(media_path: Path) -> dict:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=codec_name,codec_type,channels:format=duration",
            "-of",
            "json",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(proc.stdout)


@pytest.mark.skipif(not _has_ffmpeg_and_ffprobe(), reason="ffmpeg/ffprobe required for E2E recording")
def test_e2e_gui_user_journey_and_real_recording(tmp_path: Path, monkeypatch):
    """End-to-end GUI flow: browse -> favorite -> persist -> ondemand -> real ffmpeg recording -> ffprobe."""
    app = QApplication.instance() or QApplication([])

    hls_dir = tmp_path / "hls"
    hls_dir.mkdir()
    hls_playlist = _generate_local_hls_stream(hls_dir, duration_sec=2)

    save_dir = tmp_path / "recordings"
    cfg_dir = tmp_path / "config"
    store = ConfigStore(config_dir=cfg_dir)
    store.save_settings(AppSettings(save_dir=str(save_dir)))

    now = now_jst()
    tbs = Station("TBS", "TBSラジオ", ServiceType.RADIKO, "JP13", timefree=True)
    nhk_r1 = Station("tokyo_r1", "NHKラジオ第１(東京)", ServiceType.RADIRU, "tokyo", stream_url=str(hls_playlist), channel_key="r1")
    live_prog = Program(
        station_id="TBS",
        station_name="TBSラジオ",
        service=ServiceType.RADIKO,
        title="E2Eテスト番組",
        start_time=now - timedelta(minutes=5),
        end_time=now + timedelta(minutes=25),
        performer="テスト出演者",
        can_timefree=True,
    )
    od_series = OnDemandSeries("s1", "c1", "E2E英会話", onair_date="11/28")
    od_episode = OnDemandEpisode(
        series_title="E2E英会話",
        episode_title="第1回テスト",
        stream_url=str(hls_playlist),
        onair_date="2026年11月28日",
        duration_sec=2,
    )

    win = MainWindow(config_store=store, auto_load=False)

    class SyncPool:
        def start(self, worker):
            worker.run()

    win.thread_pool = SyncPool()
    win.image_loader._pool = type("NoopPool", (), {"start": lambda self, _t: None})()

    monkeypatch.setattr(win.radiko, "detect_area", lambda: "JP13")
    monkeypatch.setattr(win.radiko, "get_stations", lambda _a: [tbs])
    monkeypatch.setattr(win.radiko, "get_programs_by_date", lambda _a, _d, station_id=None: [live_prog])
    monkeypatch.setattr(win.radiru, "list_areas", lambda include_all=False: [AreaInfo("all", "すべて", ServiceType.RADIRU)])
    monkeypatch.setattr(win.radiru, "get_stations", lambda _a: [nhk_r1])
    monkeypatch.setattr(win.radiru, "get_ondemand_series", lambda gogaku=False: [od_series])
    monkeypatch.setattr(win.radiru, "get_ondemand_episodes", lambda _s, _c: [od_episode])

    # 1. Start on Search tab, load radiko stations, click TBS card
    win._on_service_changed(ServiceType.RADIKO)
    assert win.search_tab.card_grid.count() == 1
    tbs_card = win.search_tab.card_grid._cards[0]
    click_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(10, 10),
        QPointF(10, 10),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    tbs_card.mousePressEvent(click_ev)
    assert win.tabs.currentWidget() is win.detail_tab
    assert win.detail_tab.station_title.text() == "TBSラジオ"
    assert win.detail_tab.program_table.rowCount() == 1

    # 2. Register favorite -> verify persistence across window restart
    win.detail_tab.fav_btn.click()
    assert win.my_radio_tab.count() == 1
    assert win.detail_tab.fav_btn.text() == "★ マイラジオ解除"

    win2 = MainWindow(config_store=store, auto_load=False)
    assert win2.tabs.currentIndex() == 0  # Starts on MyRadio when favorites exist
    assert win2.my_radio_tab.count() == 1
    win2.close()

    # 3. Switch to Radiru -> click On-Demand card -> click series -> trigger REAL ffmpeg recording
    win.tabs.setCurrentWidget(win.search_tab)
    win.search_tab.rb_radiru.setChecked(True)
    assert win.search_tab.card_grid.count() == 3  # NHK R1 + 聴き逃し + ゴガク
    ondemand_card = win.search_tab.card_grid._cards[1]
    ondemand_card.mousePressEvent(click_ev)
    assert win.detail_tab.series_table.rowCount() == 1

    win.detail_tab._on_series_row_clicked(0, 0)
    assert win.detail_tab.episode_table.rowCount() == 1

    # Click the real record button widget in row 0, col 1
    rec_btn = win.detail_tab.episode_table.cellWidget(0, 1)
    assert rec_btn is not None
    rec_btn.click()
    assert len(win._recording_dialogs) == 1

    rec_dlg = win._recording_dialogs[0]
    job = rec_dlg.job

    # Wait up to 10s for real ffmpeg recording of 2s HLS stream to complete
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        app.processEvents()
        if job.status in (RecordingStatus.FINISHED, RecordingStatus.ERROR):
            break
        time.sleep(0.05)

    app.processEvents()
    assert job.status == RecordingStatus.FINISHED, f"Recording failed: {job.progress}"
    assert job.output_path.exists()
    assert job.output_path.stat().st_size > 1000
    assert rec_dlg.info_label.text() == "録音を終了しました。"

    # Verify generated .m4a file is valid AAC audio via ffprobe
    probe = _ffprobe_audio_info(job.output_path)
    audio_streams = [s for s in probe["streams"] if s.get("codec_type") == "audio"]
    assert len(audio_streams) == 1
    assert audio_streams[0]["codec_name"] == "aac"
    assert float(probe["format"]["duration"]) >= 1.5

    win.close()
    app.processEvents()


def test_e2e_cli_subprocess_help():
    """Verify the CLI entrypoint executes cleanly in a real subprocess."""
    proc = subprocess.run(
        [sys.executable, "-m", "aircheck.cli", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0
    assert "stations" in proc.stdout
    assert "record-timefree" in proc.stdout
    assert "ondemand" in proc.stdout


def test_e2e_local_date_window():
    """Sanity check date windows match radiko/Radiru specs."""
    from aircheck.services.radiko import RadikoClient
    from aircheck.services.radiru import RadiruClient

    radiko_dates = RadikoClient.available_dates()
    radiru_dates = RadiruClient.available_dates()
    assert today_jst() in radiko_dates
    assert today_jst() in radiru_dates
