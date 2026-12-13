"""Regression tests for concurrent recordings and cross-screen updates."""

from __future__ import annotations

import os
import queue
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from openpyxl import load_workbook
from PySide6.QtWidgets import QApplication

from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import RecordingStatus, SaveTarget, ServiceType, Station
from aircheck.gui.main_window import MainWindow
from aircheck.media import recorder as recorder_mod
from aircheck.media.hls_prefetch import prefetch_hls_vod
from aircheck.media.recorder import RadioRecorder
from aircheck.services.recording_output import postprocess_recording


def test_simultaneous_prefetch_claims_distinct_paths_and_cancel_cleans_placeholders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: queue.Queue[None] = queue.Queue()

    def wait_for_cancel(_url, *, cancel_event, **_kwargs):
        started.put(None)
        cancel_event.wait(timeout=2)
        return None

    monkeypatch.setattr(recorder_mod, "prefetch_hls_vod", wait_for_cancel)
    recorder = RadioRecorder()
    target = tmp_path / "same.m4a"
    kwargs = dict(
        title="同じ番組",
        station_name="NHK",
        service=ServiceType.RADIRU_ONDEMAND,
        stream_url="https://example.com/episode.m3u8",
        output_path=target,
        auto_rename=True,
    )
    first = recorder.start_recording(**kwargs)
    second = recorder.start_recording(**kwargs)
    started.get(timeout=2)
    started.get(timeout=2)
    assert first.output_path != second.output_path
    assert first.output_path.exists() and second.output_path.exists()

    recorder.stop_all()
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline and (
        first.status != RecordingStatus.CANCELED or second.status != RecordingStatus.CANCELED
    ):
        time.sleep(0.01)
    assert first.status == second.status == RecordingStatus.CANCELED
    assert not first.output_path.exists() and not second.output_path.exists()

    target.write_bytes(b"existing recording")
    with pytest.raises(FileExistsError):
        recorder.start_recording(**{**kwargs, "auto_rename": False})
    assert target.read_bytes() == b"existing recording"


@pytest.mark.parametrize(
    "tag",
    [
        '#EXT-X-MAP:URI="init.mp4"',
        "#EXT-X-BYTERANGE:100@0",
        "#EXT-X-DISCONTINUITY",
    ],
)
def test_prefetch_defers_hls_features_it_cannot_preserve(tmp_path: Path, tag: str) -> None:
    playlist = tmp_path / "complex.m3u8"
    playlist.write_text(
        f"#EXTM3U\n{tag}\n#EXTINF:4.0,\nhttps://example.com/seg.m4s\n#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )
    assert prefetch_hls_vod(str(playlist)) is None


def test_old_detail_request_cannot_restore_previous_station(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    win = MainWindow(config_store=ConfigStore(tmp_path), auto_load=False)
    pending = []
    monkeypatch.setattr(win, "_run_async", lambda _fn, ok, _err=None: pending.append(ok))
    live = Station("TBS", "TBS", ServiceType.RADIKO, "JP13")
    ondemand = Station("od", "聴き逃し", ServiceType.RADIRU_ONDEMAND, "tokyo")
    try:
        win._open_station_detail(live)
        win._open_station_detail(ondemand)
        pending[0]([])
        assert win.detail_tab._station == ondemand
        assert win.detail_tab.stack.currentIndex() == 1

        win._open_station_detail(live)
        pending[1]([])
        assert win.detail_tab._station == live
        assert win.detail_tab.stack.currentIndex() == 0
    finally:
        win.close()


def test_completed_recording_uses_selected_destination(tmp_path: Path) -> None:
    save_dir = tmp_path / "save"
    save_dir.mkdir()
    store = ConfigStore(tmp_path / "config")
    settings = AppSettings(save_dir=str(save_dir))
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    local_audio = outside / "test.mp3"
    local_audio.write_bytes(b"audio")
    postprocess_recording(local_audio, station_name="TBS", settings=settings, store=store)
    assert (outside / "AirCheck_録音一覧.xlsm").is_file()

    class FakeDrive:
        def __init__(self):
            self.uploads = []
            self.catalogs = []

        def upload_file(self, path, *, folder_name, subfolder=""):
            self.uploads.append((path.name, folder_name, subfolder))

        def update_catalog(self, *, folder_name, known_durations=None):
            self.catalogs.append(folder_name)

    drive = FakeDrive()
    settings.save_target = SaveTarget.GDRIVE.value
    remote_audio = save_dir / "remote.mp3"
    remote_audio.write_bytes(b"audio")
    postprocess_recording(
        remote_audio, station_name="TBS", settings=settings, store=store, client=drive
    )
    assert drive.uploads == [("remote.mp3", "AirCheck", "TBS")]
    assert drive.catalogs == ["AirCheck"]
    assert not remote_audio.exists()

    settings.gdrive_keep_local = True
    remote_audio.write_bytes(b"audio")
    postprocess_recording(
        remote_audio, station_name="TBS", settings=settings, store=store, client=drive
    )
    assert remote_audio.exists()
    assert (save_dir / "AirCheck_録音一覧.xlsm").is_file()

    outside_remote = outside / "remote-outside.mp3"
    outside_remote.write_bytes(b"audio")
    postprocess_recording(
        outside_remote, station_name="TBS", settings=settings, store=store, client=drive
    )
    assert outside_remote.exists()
    catalog = load_workbook(outside / "AirCheck_録音一覧.xlsm")
    assert any(
        cell.value == outside_remote.name
        for row in catalog.worksheets[0].iter_rows()
        for cell in row
    )
    catalog.close()
