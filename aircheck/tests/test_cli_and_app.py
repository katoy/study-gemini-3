from __future__ import annotations

from datetime import datetime
from pathlib import Path

from aircheck import app as app_mod
from aircheck import cli as cli_mod
from aircheck.core.models import (
    OnDemandSeries,
    PlayerBackend,
    Program,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    ServiceType,
    Station,
)


def test_app_main(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path))
    events: list[str] = []

    class FakeApp:
        def __init__(self, argv):
            events.append("init")

        def setApplicationName(self, name):
            events.append(f"name:{name}")

        def setOrganizationName(self, org):
            events.append(f"org:{org}")

        def setWindowIcon(self, icon):
            events.append("icon")

        def exec(self):
            events.append("exec")
            return 0

    class FakeWin:
        def show(self):
            events.append("show")

    monkeypatch.setattr(app_mod, "QApplication", FakeApp)
    monkeypatch.setattr(app_mod, "QIcon", lambda p: p)
    monkeypatch.setattr(app_mod, "apply_app_style", lambda a: events.append("style"))
    monkeypatch.setattr(app_mod, "MainWindow", FakeWin)

    import logging

    root = logging.getLogger()
    before_handlers = list(root.handlers)
    try:
        assert app_mod.main([]) == 0
    finally:
        for h in list(root.handlers):
            if h not in before_handlers:
                root.removeHandler(h)
                h.close()
    assert "exec" in events and "show" in events and "icon" in events


def test_main_dispatches_to_cli_with_args(monkeypatch):
    # 引数があれば GUI を起動せず CLI に委譲する
    from aircheck import app as app_mod

    calls: list[list[str]] = []
    monkeypatch.setattr(app_mod, "cli_main", lambda argv: calls.append(argv) or 7)
    monkeypatch.setattr(app_mod, "QApplication", lambda *_a: (_ for _ in ()).throw(AssertionError("GUI started")))
    assert app_mod.main(["stations", "--service", "radiru"]) == 7
    assert calls == [["stations", "--service", "radiru"]]


def test_main_reads_sys_argv_by_default(monkeypatch):
    from aircheck import app as app_mod

    monkeypatch.setattr(app_mod.sys, "argv", ["aircheck", "--help"])
    monkeypatch.setattr(app_mod, "cli_main", lambda argv: 3 if argv == ["--help"] else 1)
    assert app_mod.main() == 3


def test_cli_all_subcommands(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path))

    class FakeRadiko:
        def detect_area(self):
            return "JP13"

        def get_stations(self, area):
            return [Station("TBS", "TBSラジオ", ServiceType.RADIKO, area)]

        def get_programs_by_date(self, area, dt, station_id=None):
            return [
                Program(
                    station_id="TBS",
                    station_name="TBSラジオ",
                    service=ServiceType.RADIKO,
                    title="番組A",
                    start_time=datetime(2026, 11, 28, 8, 0),
                    end_time=datetime(2026, 11, 28, 9, 0),
                    performer="P1",
                    can_timefree=True,
                )
            ]

        def get_live_stream(self, sid):
            return "https://radiko/live.m3u8", {"X-Radiko-AuthToken": "tok"}

        def get_timefree_record_source(self, sid, ft, to):
            return "https://radiko/tf.m3u8", {"X-Radiko-AuthToken": "tok"}

        def close(self):
            pass

    class FakeRadiru:
        def get_stations(self, area):
            return [
                Station(
                    "tokyo_r1",
                    "NHKラジオ第1",
                    ServiceType.RADIRU,
                    area,
                    stream_url="https://nhk/r1.m3u8",
                    channel_key="r1",
                )
            ]

        def get_programs_by_date(self, area, ch, dt):
            return [
                Program(
                    station_id="tokyo_r1",
                    station_name="NHKラジオ第1",
                    service=ServiceType.RADIRU,
                    title="NHK番組",
                    start_time=datetime(2026, 11, 28, 7, 0),
                    end_time=datetime(2026, 11, 28, 8, 0),
                )
            ]

        def get_ondemand_series(self, gogaku=False):
            return [OnDemandSeries("s1", "c1", "英会話")]

        def close(self):
            pass

    class FakeRecorder:
        started: list[dict] = []

        def __init__(self, ffmpeg_path="ffmpeg"):
            self._job: RecordingJob | None = None

        def start_recording(self, **kwargs):
            self.started.append(kwargs)
            on_prog = kwargs.get("on_progress")
            self._job = RecordingJob(
                job_id="j1",
                title=kwargs["title"],
                station_name=kwargs["station_name"],
                service=kwargs["service"],
                stream_url=kwargs["stream_url"],
                output_path=kwargs["output_path"],
                status=RecordingStatus.FINISHED,
            )
            if on_prog:
                on_prog(RecordingProgress("j1", RecordingStatus.RECORDING, size="1kB", time="00:00:01", bitrate="64k"))
            return self._job

        def get_job(self, jid):
            return self._job

        def stop_recording(self, jid):
            if self._job:
                self._job.status = RecordingStatus.CANCELED

    class FakePlayer:
        def __init__(self, **kwargs):
            self._checks = 0

        def play(self, url, title="", headers=None):
            return PlayerBackend.VLC

        @property
        def is_playing(self):
            self._checks += 1
            if self._checks == 1:
                return True
            raise KeyboardInterrupt

        def stop(self):
            pass

    monkeypatch.setattr(cli_mod, "RadikoClient", FakeRadiko)
    monkeypatch.setattr(cli_mod, "RadiruClient", FakeRadiru)
    monkeypatch.setattr(cli_mod, "RadioRecorder", FakeRecorder)
    monkeypatch.setattr(cli_mod, "RadioPlayer", FakePlayer)
    monkeypatch.setattr(cli_mod.time, "sleep", lambda _s: None)

    assert cli_mod.main(["stations", "--service", "radiko"]) == 0
    assert cli_mod.main(["stations", "--service", "radiru"]) == 0
    assert cli_mod.main(["programs", "--service", "radiko", "--station", "TBS", "--date", "20261128"]) == 0
    assert cli_mod.main(["programs", "--service", "radiru", "--station", "r1"]) == 0
    assert cli_mod.main(["ondemand", "--gogaku"]) == 0
    assert cli_mod.main(["record", "--service", "radiko", "--station", "TBS", "--output", str(tmp_path / "a.m4a")]) == 0
    assert FakeRecorder.started[-1]["on_recorded"] is not None
    assert FakeRecorder.started[-1]["auto_rename"] is False
    assert cli_mod.main(["record", "--service", "radiru", "--station", "r1"]) == 0
    assert FakeRecorder.started[-1]["auto_rename"] is True
    assert cli_mod.main(["record", "--service", "radiru", "--station", "missing"]) == 1
    assert (
        cli_mod.main(
            ["record-timefree", "--station", "TBS", "--ft", "20261128080000", "--to", "20261128090000"]
        )
        == 0
    )
    assert cli_mod.main(["play", "--service", "radiko", "--station", "TBS"]) == 0
    assert cli_mod.main(["play", "--service", "radiru", "--station", "missing"]) == 1

    # _wait_recording edge cases: missing job, polling sleep, error status, SIGINT handler
    class StepRecorder:
        def __init__(self, status_seq):
            self._seq = list(status_seq)
            self._idx = 0
            self.stopped = False

        def get_job(self, jid):
            if not self._seq:
                return None
            st = self._seq[min(self._idx, len(self._seq) - 1)]
            self._idx += 1
            return RecordingJob(
                job_id=jid,
                title="T",
                station_name="S",
                service=ServiceType.RADIKO,
                stream_url="u",
                output_path=tmp_path / "x.m4a",
                status=st,
                progress=RecordingProgress(jid, st, error_message="err!"),
            )

        def stop_recording(self, jid):
            self.stopped = True

    assert cli_mod._wait_recording(StepRecorder([]), "j1") == 1
    assert cli_mod._wait_recording(StepRecorder([RecordingStatus.RECORDING, RecordingStatus.ERROR]), "j1") == 1

    registered_handlers: list = []

    def _capture_signal(sig, fn):
        if sig == cli_mod.signal.SIGINT:
            registered_handlers.append(fn)

    monkeypatch.setattr(cli_mod.signal, "signal", _capture_signal)
    sr = StepRecorder([RecordingStatus.RECORDING, RecordingStatus.CANCELED])
    orig_get_job = sr.get_job

    def _get_job_and_interrupt(jid):
        if sr._idx == 0 and registered_handlers:
            registered_handlers[0](cli_mod.signal.SIGINT, None)
        return orig_get_job(jid)

    sr.get_job = _get_job_and_interrupt  # type: ignore[method-assign]
    assert cli_mod._wait_recording(sr, "j1") == 0
    assert sr.stopped is True
    capsys.readouterr()
