from __future__ import annotations

import io
import subprocess
from pathlib import Path

import pytest

from aircheck.core.models import (
    OutputFormat,
    PlayerBackend,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    ServiceType,
)
from aircheck.media import player as player_mod
from aircheck.media import recorder as recorder_mod
from aircheck.media.player import (
    RadioPlayer,
    _find_executable,
    detect_available_player,
    resolve_ffplay_path,
    resolve_iina_path,
    resolve_mpv_path,
    resolve_vlc_path,
)
from aircheck.media.recorder import RadioRecorder, build_ffmpeg_command, parse_ffmpeg_progress


def test_build_ffmpeg_command_m4a_with_headers(tmp_path: Path):
    out = tmp_path / "test.m4a"
    cmd = build_ffmpeg_command(
        ffmpeg_path="/opt/homebrew/bin/ffmpeg",
        stream_url="https://radiko.jp/stream.m3u8",
        output_path=out,
        output_format=OutputFormat.M4A,
        headers={"X-Radiko-AuthToken": "abc123"},
        duration_sec=120,
        title="テスト番組",
        artist="TBSラジオ",
    )
    assert cmd[0] == "/opt/homebrew/bin/ffmpeg"
    assert "-stats" in cmd and "-nostats" not in cmd
    assert "-headers" in cmd
    assert "X-Radiko-AuthToken: abc123\r\n" in cmd
    assert "-t" in cmd and "120" in cmd
    assert "-acodec" in cmd and "copy" in cmd
    assert "-bsf:a" in cmd and "aac_adtstoasc" in cmd
    assert "-movflags" in cmd and "faststart" in cmd
    assert str(out) == cmd[-1]


def test_build_ffmpeg_command_mp3(tmp_path: Path):
    out = tmp_path / "test.mp3"
    cmd = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url="https://nhk.example/r1.m3u8",
        output_path=out,
        output_format=OutputFormat.MP3,
    )
    assert "-codec:a" in cmd and "libmp3lame" in cmd
    # MP3 は最高品質: 320kbps 固定 + エンコーダ品質最高（compression_level 0）
    assert cmd[cmd.index("-b:a") + 1] == "320k"
    assert cmd[cmd.index("-compression_level") + 1] == "0"
    assert "-q:a" not in cmd
    assert "-headers" not in cmd


def test_parse_ffmpeg_progress():
    line = "size=    1024kB time=00:01:23.45 bitrate=  64.0kbits/s speed=1.02x"
    prog = parse_ffmpeg_progress(line, job_id="job1", output_path=Path("/tmp/a.m4a"))
    assert prog is not None
    assert prog.status == RecordingStatus.RECORDING
    assert prog.size == "1024kB"
    assert prog.time == "00:01:23.45"
    assert prog.bitrate == "64.0kbits/s"
    assert prog.speed == "1.02x"

    assert parse_ffmpeg_progress("Input #0, hls, from ...", job_id="job1") is None


def test_player_launches_vlc_directly_without_headers(monkeypatch):
    launched_cmds: list[list[str]] = []
    monkeypatch.setattr(player_mod, "resolve_vlc_path", lambda preferred="": preferred)

    class FakeProc:
        stdout = None

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    def fake_popen(cmd, **kwargs):
        launched_cmds.append(cmd)
        return FakeProc()

    monkeypatch.setattr(player_mod.subprocess, "Popen", fake_popen)

    player = RadioPlayer(vlc_path="/Applications/VLC.app/Contents/MacOS/VLC")
    player.play("https://nhk.example/ondemand.m3u8", title="山カフェ")
    assert len(launched_cmds) == 1
    assert launched_cmds[0][-1] == "https://nhk.example/ondemand.m3u8"
    assert "--meta-title" in launched_cmds[0]
    assert "山カフェ" in launched_cmds[0]


def test_player_pipes_lossless_stream_to_vlc_with_headers(monkeypatch):
    launched_cmds: list[list[str]] = []
    monkeypatch.setattr(player_mod, "resolve_vlc_path", lambda preferred="": preferred)

    class FakeStdout:
        def close(self):
            pass

    class FakeProc:
        def __init__(self):
            self.stdout = FakeStdout()

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    def fake_popen(cmd, **kwargs):
        launched_cmds.append(cmd)
        return FakeProc()

    monkeypatch.setattr(player_mod.subprocess, "Popen", fake_popen)

    player = RadioPlayer(ffmpeg_path="ffmpeg", vlc_path="/Applications/VLC.app/Contents/MacOS/VLC")
    player.play(
        "https://radiko.jp/stream.m3u8",
        title="TBSテスト",
        headers={"X-Radiko-AuthToken": "tok123"},
    )
    assert len(launched_cmds) == 2
    assert launched_cmds[0][0] == "ffmpeg"
    assert "-c" in launched_cmds[0] and "copy" in launched_cmds[0]
    assert "libmp3lame" not in launched_cmds[0]
    assert launched_cmds[1][-1] == "-"
    assert "TBSテスト" in launched_cmds[1]


def test_player_auto_detect_fallback_order(monkeypatch):
    # VLC missing -> falls back to IINA
    monkeypatch.setattr(player_mod, "resolve_vlc_path", lambda _p="": None)
    monkeypatch.setattr(player_mod, "resolve_iina_path", lambda: "/usr/local/bin/iina-cli")
    monkeypatch.setattr(player_mod, "resolve_mpv_path", lambda: "/opt/homebrew/bin/mpv")
    monkeypatch.setattr(player_mod, "resolve_ffplay_path", lambda _p="": "/opt/homebrew/bin/ffplay")
    assert detect_available_player() == (PlayerBackend.IINA, "/usr/local/bin/iina-cli")

    # VLC & IINA missing -> falls back to mpv
    monkeypatch.setattr(player_mod, "resolve_iina_path", lambda: None)
    assert detect_available_player() == (PlayerBackend.MPV, "/opt/homebrew/bin/mpv")

    # Only ffplay available -> falls back to ffplay
    monkeypatch.setattr(player_mod, "resolve_mpv_path", lambda: None)
    assert detect_available_player() == (PlayerBackend.FFPLAY, "/opt/homebrew/bin/ffplay")

    # None available -> raises FileNotFoundError
    monkeypatch.setattr(player_mod, "resolve_ffplay_path", lambda _p="": None)
    with pytest.raises(FileNotFoundError):
        detect_available_player()


def test_player_launches_iina_and_mpv_with_headers(monkeypatch):
    launched_cmds: list[list[str]] = []

    class FakeProc:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    monkeypatch.setattr(player_mod.subprocess, "Popen", lambda cmd, **kw: launched_cmds.append(cmd) or FakeProc())
    monkeypatch.setattr(player_mod, "resolve_vlc_path", lambda _p="": None)
    monkeypatch.setattr(player_mod, "resolve_iina_path", lambda: "/Applications/IINA.app/Contents/MacOS/iina-cli")
    monkeypatch.setattr(player_mod, "resolve_mpv_path", lambda: "/opt/homebrew/bin/mpv")

    player = RadioPlayer()
    used = player.play("https://radiko.jp/s.m3u8", title="番組A", headers={"X-Radiko-AuthToken": "tok"})
    assert used == PlayerBackend.IINA
    assert "--mpv-http-header-fields=X-Radiko-AuthToken: tok" in launched_cmds[-1]

    monkeypatch.setattr(player_mod, "resolve_iina_path", lambda: None)
    used2 = player.play("https://radiko.jp/s.m3u8", title="番組B", headers={"X-Radiko-AuthToken": "tok"})
    assert used2 == PlayerBackend.MPV
    assert "--http-header-fields=X-Radiko-AuthToken: tok" in launched_cmds[-1]


def test_player_ffplay_resolvers_and_stop(tmp_path: Path, monkeypatch):
    # _find_executable: empty skipped, file found, which found, none
    fbin = tmp_path / "mybin"
    fbin.write_text("", encoding="utf-8")
    assert _find_executable(["", str(fbin)]) == str(fbin)
    assert resolve_vlc_path(str(fbin)) == str(fbin)
    monkeypatch.setattr(player_mod.shutil, "which", lambda n: f"/usr/bin/{n}" if n == "ok" else None)
    assert _find_executable(["ok"]) == "/usr/bin/ok"
    assert _find_executable(["missing_cmd"]) is None

    # Exercise resolver functions directly
    assert resolve_iina_path() is None or isinstance(resolve_iina_path(), str)
    assert resolve_mpv_path() is None or isinstance(resolve_mpv_path(), str)
    assert resolve_ffplay_path("") is None or isinstance(resolve_ffplay_path(""), str)

    # Preferred backend reordering & ffplay launch + stop timeout/kill
    launched_cmds: list[list[str]] = []
    killed: list[bool] = []

    class SlowProc:
        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired(cmd="ffplay", timeout=2.0)

        def kill(self):
            killed.append(True)

    monkeypatch.setattr(player_mod.subprocess, "Popen", lambda cmd, **kw: launched_cmds.append(cmd) or SlowProc())
    monkeypatch.setattr(player_mod, "resolve_vlc_path", lambda _p="": None)
    monkeypatch.setattr(player_mod, "resolve_iina_path", lambda: None)
    monkeypatch.setattr(player_mod, "resolve_mpv_path", lambda: None)
    monkeypatch.setattr(player_mod, "resolve_ffplay_path", lambda _p="": "/usr/bin/ffplay")

    assert detect_available_player(preferred=PlayerBackend.FFPLAY) == (PlayerBackend.FFPLAY, "/usr/bin/ffplay")

    player = RadioPlayer()
    used = player.play("https://radiko.jp/s.m3u8", title="番組C", headers={"X-Radiko-AuthToken": "tok"})
    assert used == PlayerBackend.FFPLAY
    assert player.current_title == "番組C"
    assert player.active_backend == PlayerBackend.FFPLAY
    assert player.is_playing is True
    assert "-headers" in launched_cmds[-1]

    player.stop()
    assert killed == [True]
    assert player.is_playing is False


def test_recorder_lifecycle_finish_cancel_and_error(tmp_path: Path, monkeypatch):
    # Album metadata branch in build_ffmpeg_command
    cmd = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "a.m4a",
        output_format=OutputFormat.M4A,
        album="AirCheck",
    )
    assert "album=AirCheck" in cmd

    # 1. Normal completion with progress & non-progress stderr lines (>10 lines)
    stderr_lines = (
        "\n".join(f"info line {i}" for i in range(12))
        + "\r\n\nsize= 512kB time=00:00:10.00 bitrate= 64.0kbits/s speed=1.0x\r"
    ).encode("utf-8")

    class FinishProc:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.stderr = io.BytesIO(stderr_lines)
            self._done = False

        def poll(self):
            return 0 if self._done else None

        def wait(self, timeout=None):
            self._done = True
            return 0

    monkeypatch.setattr(recorder_mod.subprocess, "Popen", lambda *a, **kw: FinishProc())
    rec = RadioRecorder(ffmpeg_path="ffmpeg")
    events: list[RecordingProgress] = []
    job = rec.start_recording(
        title="Show",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "out.m4a",
        on_progress=events.append,
    )
    # Wait for daemon monitor thread
    import time

    for _ in range(50):
        if job.status == RecordingStatus.FINISHED:
            break
        time.sleep(0.02)
    assert job.status == RecordingStatus.FINISHED
    assert rec.get_job(job.job_id) is job
    assert len(rec.list_jobs()) == 1
    assert any(e.status == RecordingStatus.RECORDING for e in events)
    assert events[-1].status == RecordingStatus.FINISHED

    # 2. Error exit code
    class ErrorProc:
        stdin = io.BytesIO()
        stderr = io.BytesIO(b"fatal error\n")

        def poll(self):
            return 1

        def wait(self, timeout=None):
            return 1

    monkeypatch.setattr(recorder_mod.subprocess, "Popen", lambda *a, **kw: ErrorProc())
    job_err = rec.start_recording(
        title="ErrShow",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/err.m3u8",
        output_path=tmp_path / "err.m4a",
    )
    for _ in range(50):
        if job_err.status == RecordingStatus.ERROR:
            break
        time.sleep(0.02)
    assert job_err.status == RecordingStatus.ERROR

    # 3. Cancel via stop_recording & stop_all (including broken stdin, timeout -> terminate -> kill)
    rec.stop_recording("nonexistent")

    class BrokenStdin:
        def write(self, _b):
            raise OSError("closed")

        def flush(self):
            pass

    class StubbornProc:
        def __init__(self):
            self.stdin = BrokenStdin()
            self.stderr = io.BytesIO(b"")
            self.killed = False
            self._wait_calls = 0

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            self._wait_calls += 1
            if timeout is not None:
                raise subprocess.TimeoutExpired(cmd="ffmpeg", timeout=timeout)
            return 0

        def kill(self):
            self.killed = True

    stub = StubbornProc()
    rec._procs["j_cancel"] = stub
    rec.stop_all()
    assert stub.killed is True

    # Normal stdin write + flush path in stop_recording
    class CleanStopProc:
        def __init__(self):
            self.stdin = io.BytesIO()

        def poll(self):
            return None

        def wait(self, timeout=None):
            return 0

    clean_proc = CleanStopProc()
    rec._procs["j_clean"] = clean_proc
    rec.stop_recording("j_clean")
    assert clean_proc.stdin.getvalue() == b"q\n"

    # Canceled monitor thread branch
    class CancelProc:
        stdin = io.BytesIO()
        stderr = io.BytesIO(b"")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(recorder_mod.subprocess, "Popen", lambda *a, **kw: CancelProc())
    rec2 = RadioRecorder()
    dummy_job = RecordingJob(
        job_id="forced",
        title="C",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/c.m3u8",
        output_path=tmp_path / "c.m4a",
    )
    rec2._jobs[dummy_job.job_id] = dummy_job
    rec2._canceled.add(dummy_job.job_id)
    rec2._monitor_process(dummy_job, CancelProc(), None)
    assert dummy_job.status == RecordingStatus.CANCELED

    # Post-upload success and failure branches
    uploaded_paths: list[Path] = []
    upload_events: list[RecordingStatus] = []
    job_up = rec2.start_recording(
        title="Up",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/up.m3u8",
        output_path=tmp_path / "up.m4a",
        on_progress=lambda p: upload_events.append(p.status),
        post_upload=uploaded_paths.append,
    )
    for _ in range(50):
        if job_up.status == RecordingStatus.FINISHED:
            break
        time.sleep(0.02)
    assert job_up.status == RecordingStatus.FINISHED
    assert uploaded_paths == [tmp_path / "up.m4a"]
    assert RecordingStatus.UPLOADING in upload_events

    job_up_err = rec2.start_recording(
        title="UpErr",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/uperr.m3u8",
        output_path=tmp_path / "uperr.m4a",
        post_upload=lambda _p: (_ for _ in ()).throw(RuntimeError("upload boom")),
    )
    for _ in range(50):
        if job_up_err.status == RecordingStatus.ERROR:
            break
        time.sleep(0.02)
    assert job_up_err.status == RecordingStatus.ERROR
    assert job_up_err.progress is not None and "upload boom" in job_up_err.progress.error_message

    # on_recorded hook: success and a visible postprocessing error
    hook_called: list[Path] = []
    job_hook = rec2.start_recording(
        title="Hook",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/hook.m3u8",
        output_path=tmp_path / "hook.m4a",
        on_recorded=hook_called.append,
    )
    for _ in range(50):
        if job_hook.status == RecordingStatus.FINISHED:
            break
        time.sleep(0.02)
    assert job_hook.status == RecordingStatus.FINISHED
    assert hook_called == [tmp_path / "hook.m4a"]

    job_hook_err = rec2.start_recording(
        title="HookErr",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/hookerr.m3u8",
        output_path=tmp_path / "hookerr.m4a",
        on_recorded=lambda _p: (_ for _ in ()).throw(RuntimeError("xlsx err")),
    )
    for _ in range(50):
        if job_hook_err.status == RecordingStatus.ERROR:
            break
        time.sleep(0.02)
    assert job_hook_err.status == RecordingStatus.ERROR
    assert job_hook_err.progress is not None
    assert "xlsx err" in job_hook_err.progress.error_message

    # 手動「録音終了」で正常終了しファイルが存在する場合は post_upload が実行される
    stopped_file = tmp_path / "manual_stop.m4a"
    stopped_file.write_bytes(b"recorded-audio")
    manual_uploads: list[Path] = []
    manual_job = RecordingJob(
        job_id="manual-stop",
        title="LiveManual",
        station_name="NHK",
        service=ServiceType.RADIRU,
        stream_url="https://example.com/live.m3u8",
        output_path=stopped_file,
    )
    rec2._jobs[manual_job.job_id] = manual_job
    rec2._canceled.add(manual_job.job_id)
    rec2._monitor_process(manual_job, CancelProc(), None, post_upload=manual_uploads.append)
    assert manual_job.status == RecordingStatus.CANCELED
    assert manual_uploads == [stopped_file]
