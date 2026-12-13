"""Failure and race cases that protect the coverage gate."""

from __future__ import annotations

import io
import os
import struct
import subprocess
import threading
import time
from pathlib import Path

import httpx
import pytest
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aircheck import app as app_mod
from aircheck import cli as cli_mod
from aircheck.core import catalog as catalog_mod
from aircheck.core import vba_builder as vba_mod
from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import (
    AreaInfo,
    OnDemandSeries,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    SaveTarget,
    ServiceType,
    Station,
)
from aircheck.gui.main_window import MainWindow
from aircheck.gui.recording_dialog import RecordingDialog
from aircheck.gui.tabs.station_detail_tab import StationDetailTab
from aircheck.gui.widgets import image_cache as image_mod
from aircheck.gui.widgets.image_cache import ImageLoader, _ImageFetchTask
from aircheck.media import hls_prefetch as hls_mod
from aircheck.media import recorder as recorder_mod
from aircheck.media.recorder import RadioRecorder
from aircheck.services import gdrive as gdrive_mod
from aircheck.services import recording_output as output_mod
from aircheck.services.gdrive import GDriveError, GoogleDriveClient


def test_gui_entrypoint_loads_dependencies_only_when_needed(monkeypatch, tmp_path: Path) -> None:
    from PySide6 import QtGui, QtWidgets

    from aircheck.gui import main_window as window_mod
    from aircheck.gui.widgets import mac_controls

    events: list[str] = []

    class FakeApp:
        def __init__(self, _argv):
            events.append("app")

        def setApplicationName(self, _name):
            pass

        def setOrganizationName(self, _name):
            pass

        def setWindowIcon(self, _icon):
            pass

        def exec(self):
            return 0

    class FakeWindow:
        def show(self):
            events.append("window")

    icon = tmp_path / "app.png"
    icon.write_bytes(b"icon")
    monkeypatch.setattr(QtWidgets, "QApplication", FakeApp)
    monkeypatch.setattr(QtGui, "QIcon", lambda _path: object())
    monkeypatch.setattr(window_mod, "MainWindow", FakeWindow)
    monkeypatch.setattr(window_mod, "APP_ICON_PATH", icon)
    monkeypatch.setattr(mac_controls, "apply_app_style", lambda _app: events.append("style"))
    for symbol in ("QApplication", "QIcon", "APP_ICON_PATH", "MainWindow", "apply_app_style"):
        monkeypatch.setattr(app_mod, symbol, None)
    monkeypatch.setattr(app_mod, "setup_logging", lambda: None)
    monkeypatch.setattr(app_mod, "_install_excepthook", lambda: None)

    assert app_mod.main([]) == 0
    assert events == ["app", "style", "window"]


def test_cli_recording_destination_callbacks_and_timefree_cleanup(
    tmp_path: Path, monkeypatch
) -> None:
    store = ConfigStore(tmp_path)
    settings = AppSettings(save_dir=str(tmp_path))
    monkeypatch.setattr(cli_mod, "ConfigStore", lambda: store)
    processed: list[tuple[Path, str]] = []
    monkeypatch.setattr(
        cli_mod,
        "postprocess_recording",
        lambda path, *, station_name, **_kw: processed.append((path, station_name)),
    )
    local_upload, local_recorded = cli_mod._recording_callbacks(settings, "TBS")
    assert local_upload is None and local_recorded is not None
    local_recorded(tmp_path / "local.m4a")

    settings.save_target = SaveTarget.GDRIVE.value
    monkeypatch.setattr(cli_mod, "require_recording_destination", lambda *_args: None)
    remote_upload, remote_recorded = cli_mod._recording_callbacks(settings, "NHK")
    assert remote_upload is not None and remote_recorded is None
    remote_upload(tmp_path / "remote.m4a")
    assert processed == [(tmp_path / "local.m4a", "TBS"), (tmp_path / "remote.m4a", "NHK")]

    class FakeRadiko:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def close(self):
            pass

        def get_timefree_record_source(self, *_args):
            return str(tmp_path / "aircheck-tf-test.m3u8"), {}

    class FailingRecorder:
        def __init__(self, **_kwargs):
            pass

        def start_recording(self, **_kwargs):
            raise FileExistsError("existing recording")

    cleaned: list[str] = []
    monkeypatch.setattr(cli_mod, "RadikoClient", FakeRadiko)
    monkeypatch.setattr(cli_mod, "RadioRecorder", FailingRecorder)
    monkeypatch.setattr(cli_mod, "_cleanup_temp_playlist", cleaned.append)
    args = cli_mod._build_parser().parse_args(
        ["record-timefree", "--station", "TBS", "--ft", "20261128080000", "--to", "20261128090000"]
    )
    with pytest.raises(FileExistsError, match="existing recording"):
        cli_mod._cmd_record_timefree(args, settings)
    assert cleaned == [str(tmp_path / "aircheck-tf-test.m3u8")]


def test_catalog_handles_truncated_reads_and_outside_paths(tmp_path: Path, monkeypatch) -> None:
    bad = tmp_path / "race.m4a"
    bad.write_bytes(b"x" * 48)
    orig_open = Path.open
    contents = [
        b"",  # top-level box header disappears after stat
        struct.pack(">I4s", 1, b"ftyp") + b"short",  # extended size is truncated
        struct.pack(">I4s", 20, b"moov") + b"short",  # child box header is truncated
        struct.pack(">I4s", 32, b"moov") + struct.pack(">I4s", 1, b"mvhd") + b"short",
    ]
    for blob in contents:
        monkeypatch.setattr(
            Path, "open", lambda self, *a, _blob=blob, **kw: io.BytesIO(_blob) if self == bad else orig_open(self, *a, **kw)
        )
        assert catalog_mod._read_mp4_duration(bad) is None
    monkeypatch.setattr(Path, "open", orig_open)

    invalid_mvhd = struct.pack(">I4s", 28, b"mvhd") + b"\x09" + b"\x00" * 19
    assert catalog_mod.parse_mp4_duration_bytes(invalid_mvhd) is None

    folder = tmp_path / "recordings"
    folder.mkdir()
    audio = folder / "show.m4a"
    audio.write_bytes(b"content")
    orig_resolve = Path.resolve
    monkeypatch.setattr(
        Path,
        "resolve",
        lambda self, *a, **kw: tmp_path / "outside" / self.name
        if self == audio
        else orig_resolve(self, *a, **kw),
    )
    assert catalog_mod.scan_local_recordings(folder) == []


def test_empty_vba_stream_has_no_sector_chain() -> None:
    blob = vba_mod._build_cfb(
        [("Root Entry", 5, b"", [1]), ("Empty", 2, b"", [])]
    )
    assert blob[:8] == bytes.fromhex("D0CF11E0A1B11AE1")


def test_gdrive_destination_preflight_and_known_duration(tmp_path: Path, monkeypatch) -> None:
    store = ConfigStore(tmp_path / "config")
    settings = AppSettings(save_dir=str(tmp_path), save_target=SaveTarget.GDRIVE.value)

    class FakeDrive:
        def __init__(self, *, config_path: Path, rclone_path: str):
            assert config_path == store.rclone_config_file
            assert rclone_path == settings.rclone_path
            self.connected = False
            self.uploaded: list[tuple[Path, str]] = []
            self.durations: dict[str, float] | None = None

        def is_connected(self):
            return self.connected

        def upload_file(self, path: Path, *, folder_name: str, subfolder: str):
            self.uploaded.append((path, subfolder))

        def update_catalog(self, *, folder_name: str, known_durations=None):
            self.durations = known_durations

    monkeypatch.setattr(output_mod, "GoogleDriveClient", FakeDrive)
    drive = output_mod.gdrive_client(settings, store)
    with pytest.raises(GDriveError, match="接続されていません"):
        output_mod.require_recording_destination(settings, store)
    drive.connected = True
    monkeypatch.setattr(output_mod, "gdrive_client", lambda *_args: drive)
    output_mod.require_recording_destination(settings, store)

    audio = tmp_path / "show.m4a"
    audio.write_bytes(b"audio")
    monkeypatch.setattr(output_mod, "probe_audio_duration", lambda _path: 42.5)
    output_mod.postprocess_recording(
        audio, station_name="TBS", settings=settings, store=store, client=drive
    )
    assert drive.uploaded == [(audio, "TBS")]
    assert drive.durations == {"TBS/show.m4a": 42.5}


def test_gui_ignores_callbacks_from_older_views(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    win = MainWindow(config_store=ConfigStore(tmp_path), auto_load=False)
    pending = []
    monkeypatch.setattr(
        win, "_run_async", lambda fn, success, error=None: pending.append((fn, success, error))
    )
    monkeypatch.setattr(win.radiko, "list_areas", lambda **_kw: [])
    try:
        win._on_service_changed(ServiceType.RADIKO)
        win._on_service_changed(ServiceType.RADIRU)
        pending[0][1]("JP13")  # stale area detection
        win._on_service_changed(ServiceType.RADIKO)
        pending[1][1]([AreaInfo("tokyo", "東京", ServiceType.RADIRU)])

        first_area = AreaInfo("JP13", "東京", ServiceType.RADIKO)
        second_area = AreaInfo("JP14", "神奈川", ServiceType.RADIKO)
        win._on_area_changed(first_area)
        win._on_area_changed(second_area)
        pending[-2][1]([])  # stale station list

        station = Station("TBS", "TBS", ServiceType.RADIKO, "JP13")
        win._load_station_programs(station, win.radiko.available_dates()[0])
        win._load_station_programs(station, win.radiko.available_dates()[0])
        pending[-2][2]("old program error")

        ondemand = Station("od", "聴き逃し", ServiceType.RADIRU_ONDEMAND, "tokyo")
        win._load_ondemand_series(ondemand, gogaku=False)
        win._load_ondemand_series(ondemand, gogaku=False)
        pending[-2][2]("old series error")

        series = OnDemandSeries("site", "corner", "番組")
        win._load_ondemand_episodes(series)
        win._load_ondemand_episodes(series)
        pending[-2][1]([])  # stale episode result
        pending[-2][2]("old episode error")
    finally:
        win.close()


def test_gui_worker_result_after_close_is_ignored(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    win = MainWindow(config_store=ConfigStore(tmp_path), auto_load=False)
    workers = []

    class HoldingPool:
        def start(self, worker):
            workers.append(worker)

        def waitForDone(self, _timeout):
            return True

    win.thread_pool = HoldingPool()
    called: list[str] = []
    try:
        win._run_async(lambda: 1, lambda _value: called.append("success"))
        win._run_async(lambda: 1, lambda _value: None, lambda _msg: called.append("error"))
        win._closing = True
        workers[0].signals.finished.emit(1)
        workers[1].signals.error.emit("failure")
        assert called == []
    finally:
        win.close()


def test_header_image_can_be_loaded_immediately(monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    detail = StationDetailTab()
    pixmap = QPixmap(8, 8)
    monkeypatch.setattr(detail._image_loader, "get_cached", lambda _url: None)
    monkeypatch.setattr(detail._image_loader, "request", lambda _url: pixmap)
    applied = []
    monkeypatch.setattr(detail, "_apply_header_pixmap", applied.append)
    try:
        detail._set_header_image("https://example.com/logo.png", debounce=False)
        assert applied == [pixmap]
    finally:
        detail.close()


def test_recording_dialog_tolerates_destroyed_qt_signal(tmp_path: Path) -> None:
    import shiboken6

    app = QApplication.instance() or QApplication([])
    assert app is not None
    job = RecordingJob(
        job_id="dead-dialog",
        title="番組",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/live.m3u8",
        output_path=tmp_path / "recording.m4a",
    )
    dialog = RecordingDialog(object(), job)
    shiboken6.delete(dialog)
    dialog.handle_progress_from_thread(RecordingProgress(job.job_id, RecordingStatus.FINISHED))


def test_image_cache_handles_disk_and_download_failures(tmp_path: Path, monkeypatch) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    cache_file = tmp_path / "cache.img"
    cache_file.write_bytes(b"cached")
    task = _ImageFetchTask("https://img.example/image.png", cache_file)
    orig_read_bytes = Path.read_bytes
    monkeypatch.setattr(
        Path,
        "read_bytes",
        lambda self: (_ for _ in ()).throw(OSError("disk unavailable"))
        if self == cache_file
        else orig_read_bytes(self),
    )
    assert task._read_cache() is None
    monkeypatch.setattr(Path, "read_bytes", orig_read_bytes)

    monkeypatch.setattr(image_mod, "MAX_IMAGE_BYTES", 4)

    class StreamingResponse:
        status_code = 200
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def iter_bytes(self, _chunk_size):
            yield b"12345"

    class StreamingClient:
        def stream(self, *_args):
            return StreamingResponse()

    large_task = _ImageFetchTask(
        "https://img.example/large.png", tmp_path / "large.img", StreamingClient()
    )
    assert large_task._fetch() is False
    assert not (tmp_path / "large.img").exists()

    expired = tmp_path / "expired.img"
    expired.write_bytes(b"old")
    old_time = time.time() - image_mod.CACHE_TTL_SEC - 100
    os.utime(expired, (old_time, old_time))
    original_unlink = Path.unlink
    monkeypatch.setattr(
        Path,
        "unlink",
        lambda self, *a, **kw: (_ for _ in ()).throw(OSError("locked"))
        if self == expired
        else original_unlink(self, *a, **kw),
    )
    loader = ImageLoader(cache_dir=tmp_path)
    assert expired.exists()
    monkeypatch.setattr(Path, "unlink", original_unlink)
    original_glob = Path.glob
    monkeypatch.setattr(
        Path,
        "glob",
        lambda self, *a, **kw: (_ for _ in ()).throw(OSError("scan failed"))
        if self == tmp_path
        else original_glob(self, *a, **kw),
    )
    loader._purge_expired_disk_cache()
    monkeypatch.setattr(Path, "glob", original_glob)

    class FailingHttp:
        def close(self):
            raise RuntimeError("closed transport")

    loader._http = FailingHttp()
    loader.close()


def test_image_cache_rejects_invalid_url_and_ignores_late_signals(tmp_path: Path) -> None:
    app = QApplication.instance() or QApplication([])
    assert app is not None
    loader = ImageLoader(cache_dir=tmp_path)
    assert loader.request("file:///private/image.png") is None
    class LatePool:
        def start(self, task):
            loader._closed = True
            task.signals.loaded.emit(task.url, b"image")
            task.signals.failed.emit(task.url)
            task.signals.finished.emit(task.url)

        def clear(self):
            pass

        def waitForDone(self, _timeout):
            pass

    loader._pool = LatePool()
    url = "https://img.example/late.png"
    loader.request(url)
    assert url not in loader._failed_until
    assert url not in loader._memory
    loader.close()


def test_recorder_releases_reserved_names_when_startup_fails(tmp_path: Path, monkeypatch) -> None:
    recorder = RadioRecorder()
    base = dict(
        title="番組",
        station_name="TBS",
        stream_url="https://example.com/live.m3u8",
    )

    class FailingThread:
        def __init__(self, **_kwargs):
            pass

        def start(self):
            raise RuntimeError("worker startup failed")

    with monkeypatch.context() as patch:
        patch.setattr(recorder_mod.threading, "Thread", FailingThread)
        prefetch_path = tmp_path / "prefetch.m4a"
        with pytest.raises(RuntimeError, match="worker startup failed"):
            recorder.start_recording(
                **base,
                service=ServiceType.RADIRU_ONDEMAND,
                output_path=prefetch_path,
            )
    assert not prefetch_path.exists()
    assert recorder.list_jobs() == []

    with monkeypatch.context() as patch:
        patch.setattr(recorder, "_spawn_ffmpeg", lambda *_a: (_ for _ in ()).throw(OSError("ffmpeg missing")))
        spawn_path = tmp_path / "spawn.m4a"
        with pytest.raises(OSError, match="ffmpeg missing"):
            recorder.start_recording(
                **base,
                service=ServiceType.RADIKO,
                output_path=spawn_path,
            )
    assert not spawn_path.exists()
    assert recorder.list_jobs() == []

    class FinishedProc:
        stdin = io.BytesIO()
        stderr = io.BytesIO()

        def poll(self):
            return 0

    with monkeypatch.context() as patch:
        patch.setattr(recorder, "_spawn_ffmpeg", lambda *_a: FinishedProc())
        patch.setattr(recorder_mod.threading, "Thread", FailingThread)
        monitor_path = tmp_path / "monitor.m4a"
        with pytest.raises(RuntimeError, match="worker startup failed"):
            recorder.start_recording(
                **base,
                service=ServiceType.RADIKO,
                output_path=monitor_path,
            )
    assert not monitor_path.exists()
    assert recorder.list_jobs() == []


def test_recorder_cleanup_and_progress_callback_failures(tmp_path: Path, monkeypatch) -> None:
    recorder = RadioRecorder()

    class BrokenPipe:
        def fileno(self):
            return 1

        def close(self):
            raise OSError("pipe closed")

    class BrokenProc:
        stdin = BrokenPipe()
        stderr = BrokenPipe()

        def poll(self):
            raise OSError("process missing")

    recorder._terminate_process(BrokenProc())

    output = tmp_path / "empty.m4a"
    output.touch()
    job = RecordingJob(
        job_id="cleanup",
        title="番組",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/live.m3u8",
        output_path=output,
    )
    orig_stat = Path.stat
    with monkeypatch.context() as patch:
        patch.setattr(Path, "is_file", lambda self: self == output)
        patch.setattr(
            Path,
            "stat",
            lambda self, *a, **kw: (_ for _ in ()).throw(OSError("stat unavailable"))
            if self == output
            else orig_stat(self, *a, **kw),
        )
        recorder._finish_job(job, RecordingStatus.ERROR, "failed", None)
    assert job.status == RecordingStatus.ERROR

    class ProgressProc:
        stdin = io.BytesIO()
        stderr = io.BytesIO(b"size= 1kB time=00:00:01.00 bitrate= 8kbits/s speed=1.0x\r")

        def wait(self):
            return 0

    callback_count = 0

    def fail_progress(_progress):
        nonlocal callback_count
        callback_count += 1
        raise RuntimeError("UI was closed")

    recorder._monitor_process(job, ProgressProc(), fail_progress)
    assert callback_count >= 1


def test_segment_download_stops_during_body_and_rejects_oversize(tmp_path: Path, monkeypatch) -> None:
    cancel = threading.Event()

    class Response:
        headers = {}

        def __init__(self, chunks):
            self.chunks = chunks

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def raise_for_status(self):
            pass

        def iter_bytes(self, _chunk_size):
            for chunk in self.chunks:
                yield chunk

    class Client:
        def __init__(self, response):
            self.response = response

        def stream(self, *_args, **_kwargs):
            return self.response

    class CancelResponse(Response):
        def iter_bytes(self, _chunk_size):
            cancel.set()
            yield b"partial"

    output = tmp_path / "segment.aac"
    assert hls_mod._download_one(
        Client(CancelResponse([])), "https://cdn.example/a.aac", output, None, cancel
    ) == 0
    cancel.clear()

    monkeypatch.setattr(hls_mod, "MAX_SEGMENT_BYTES", 4)
    with pytest.raises(ValueError, match="上限"):
        hls_mod._download_one(
            Client(Response([b"12345"])), "https://cdn.example/a.aac", output, None, cancel
        )
    assert not output.exists()


def test_segment_retry_can_be_canceled_during_backoff(tmp_path: Path) -> None:
    class CancelDuringWait:
        def is_set(self):
            return False

        def wait(self, *, timeout):
            assert timeout >= 0
            return True

    class FailureClient:
        def __init__(self, error):
            self.error = error

        def stream(self, *_args, **_kwargs):
            raise self.error

    request = httpx.Request("GET", "https://cdn.example/a.aac")
    response = httpx.Response(503, request=request)
    failures = (
        httpx.HTTPStatusError("server busy", request=request, response=response),
        httpx.ConnectError("connection failed", request=request),
    )
    for error in failures:
        assert hls_mod._download_one(
            FailureClient(error),
            str(request.url),
            tmp_path / "retry.aac",
            None,
            CancelDuringWait(),
        ) == 0


def test_large_remote_file_checks_both_ends(tmp_path: Path, monkeypatch) -> None:
    client = GoogleDriveClient(config_path=tmp_path / "rclone.conf", rclone_path="rclone")
    monkeypatch.setattr(client, "_require_rclone", lambda: "rclone")
    offsets: list[str] = []

    def fail_cat(command, **_kwargs):
        offsets.append(command[command.index("--offset") + 1])
        return subprocess.CompletedProcess(command, 1, stdout=b"", stderr=b"unavailable")

    monkeypatch.setattr(gdrive_mod.subprocess, "run", fail_cat)
    assert client._probe_remote_m4a_duration("remote:show.m4a", 200_000) is None
    assert offsets == ["0", str(200_000 - 65_536)]
