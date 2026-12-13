from __future__ import annotations

import io
import json
from datetime import datetime
from pathlib import Path

from aircheck import cli as cli_mod
from aircheck import mcp_server as mcp_mod
from aircheck.core.config import ConfigStore
from aircheck.core.models import (
    AreaInfo,
    OnDemandEpisode,
    OnDemandSeries,
    OutputFormat,
    PlayerBackend,
    Program,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    SaveTarget,
    ServiceType,
    Station,
)
from aircheck.mcp_server import AirCheckMCPServer


class _FakeRadiko:
    def list_areas(self, include_all: bool = False):
        return [AreaInfo("JP13", "東京都", ServiceType.RADIKO)]

    def detect_area(self):
        return "JP13"

    def get_stations(self, area_id: str):
        return [Station("TBS", "TBSラジオ", ServiceType.RADIKO, area_id, timefree=True)]

    def get_programs_by_date(self, area_id: str, dt, station_id=None):
        return [
            Program(
                station_id="TBS",
                station_name="TBSラジオ",
                service=ServiceType.RADIKO,
                title="テスト番組",
                start_time=datetime(2026, 11, 28, 8, 0),
                end_time=datetime(2026, 11, 28, 9, 0),
                performer="出演者A",
                can_timefree=True,
            )
        ]

    def get_live_stream(self, sid: str):
        return "https://radiko.example/live.m3u8", {"X-Radiko-AuthToken": "tok"}

    def get_timefree_record_source(self, sid: str, ft: datetime, to: datetime):
        return "/tmp/aircheck-tf-TBS.m3u8", {}

    def close(self):
        pass


class _FakeRadiru:
    def list_areas(self, include_all: bool = False):
        return [AreaInfo("tokyo", "東京", ServiceType.RADIRU, area_key="130")]

    def get_stations(self, area_id: str):
        return [
            Station(
                "tokyo_r1",
                "NHKラジオ第1 (東京)",
                ServiceType.RADIRU,
                area_id,
                stream_url="https://nhk.example/r1.m3u8",
                channel_key="r1",
            )
        ]

    def get_programs_by_date(self, area_id: str, ch: str, dt):
        return [
            Program(
                station_id="tokyo_r1",
                station_name="NHKラジオ第1 (東京)",
                service=ServiceType.RADIRU,
                title="NHKニュース",
                start_time=datetime(2026, 11, 28, 7, 0),
                end_time=datetime(2026, 11, 28, 7, 15),
            )
        ]

    def get_ondemand_series(self, gogaku: bool = False):
        return [OnDemandSeries("s1", "c1", "英会話", onair_date="11/28", is_gogaku=gogaku)]

    def get_ondemand_episodes(self, site_id: str, corner_site_id: str = ""):
        return [
            OnDemandEpisode(
                series_title="英会話",
                episode_title="第1回",
                stream_url="https://nhk.example/od.m3u8",
                onair_date="2026/11/28",
                duration_sec=900,
            )
        ]

    def close(self):
        pass


class _FakeRecorder:
    def __init__(self, *, seq: list[RecordingStatus] | None = None):
        self._jobs: dict[str, RecordingJob] = {}
        self.started: list[dict] = []
        self._seq = list(seq or [RecordingStatus.RECORDING, RecordingStatus.FINISHED])
        self._polls: dict[str, int] = {}

    def start_recording(self, **kwargs):
        self.started.append(kwargs)
        jid = f"j{len(self._jobs) + 1}"
        job = RecordingJob(
            job_id=jid,
            title=kwargs["title"],
            station_name=kwargs["station_name"],
            service=kwargs["service"],
            stream_url=kwargs["stream_url"],
            output_path=kwargs["output_path"],
            output_format=kwargs.get("output_format", OutputFormat.M4A),
            is_timefree=kwargs.get("is_timefree", False),
            status=self._seq[0],
            progress=RecordingProgress(jid, self._seq[0], size="10kB", time="00:00:05.00"),
        )
        self._jobs[jid] = job
        self._polls[jid] = 0
        return job

    def get_job(self, job_id: str):
        job = self._jobs.get(job_id)
        if job is not None:
            idx = self._polls.get(job_id, 0)
            if idx < len(self._seq):
                job.status = self._seq[idx]
                self._polls[job_id] = idx + 1
        return job

    def list_jobs(self):
        return list(self._jobs.values())

    def stop_recording(self, job_id: str):
        job = self._jobs.get(job_id)
        if job is not None:
            job.status = RecordingStatus.CANCELED
            self._polls[job_id] = len(self._seq)

    def stop_all(self):
        pass


class _FakePlayer:
    def __init__(self):
        self.stopped = False

    def play(self, url: str, title: str = "", headers=None):
        return PlayerBackend.VLC

    def stop(self):
        self.stopped = True


def _make_server(tmp_path: Path, recorder: _FakeRecorder | None = None) -> AirCheckMCPServer:
    from aircheck.core.config import AppSettings

    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path)))
    store.toggle_favorite(Station("TBS", "TBSラジオ", ServiceType.RADIKO, "JP13"))
    return AirCheckMCPServer(
        store=store,
        radiko=_FakeRadiko(),  # type: ignore[arg-type]
        radiru=_FakeRadiru(),  # type: ignore[arg-type]
        recorder=recorder or _FakeRecorder(),  # type: ignore[arg-type]
        player=_FakePlayer(),  # type: ignore[arg-type]
    )


def _call_tool(srv: AirCheckMCPServer, name: str, arguments: dict | None = None):
    resp = srv.handle_message(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments or {}}}
    )
    assert resp is not None
    result = resp["result"]
    payload = json.loads(result["content"][0]["text"]) if not result["isError"] else result["content"][0]["text"]
    return result["isError"], payload


def test_mcp_protocol_and_stdio_loop(tmp_path: Path, monkeypatch):
    srv = _make_server(tmp_path)

    # initialize, ping, tools/list, notification, invalid JSON, non-dict, invalid params, unknown method
    in_lines = "\n".join(
        [
            "",
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": "bad"}),
            json.dumps({"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nope"}}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "list_favorites", "arguments": "bad"}}),
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "unknown/method"}),
            "{invalid json",
            "[1, 2, 3]",
        ]
    ) + "\n"
    out = io.StringIO()
    srv.serve_stdio(stdin=io.StringIO(in_lines), stdout=out)

    replies = [json.loads(line) for line in out.getvalue().strip().splitlines()]
    assert replies[0]["result"]["serverInfo"]["name"] == "aircheck"
    assert replies[1]["result"] == {}
    assert len(replies[2]["result"]["tools"]) == 13
    assert replies[3]["error"]["code"] == -32602
    assert replies[4]["error"]["code"] == -32602
    assert replies[5]["error"]["code"] == -32602
    assert replies[6]["error"]["code"] == -32601
    assert replies[7]["error"]["code"] == -32700
    assert replies[8]["error"]["code"] == -32600


def test_mcp_all_tools_and_error_cases(tmp_path: Path, monkeypatch):
    srv = _make_server(tmp_path)
    try:
        # list_areas
        err, data = _call_tool(srv, "list_areas", {"service": "radiko"})
        assert not err and data[0]["area_id"] == "JP13"
        err, data = _call_tool(srv, "list_areas", {"service": "radiru", "include_all": True})
        assert not err and data[0]["area_id"] == "tokyo"
        err, _ = _call_tool(srv, "list_areas", {"service": "invalid"})
        assert err

        # list_stations
        err, data = _call_tool(srv, "list_stations", {"service": "radiko"})
        assert not err and data[0]["station_id"] == "TBS"
        err, data = _call_tool(srv, "list_stations", {"service": "radiru", "area": "tokyo"})
        assert not err and data[0]["station_id"] == "tokyo_r1"
        err, _ = _call_tool(srv, "list_stations", {"service": "invalid"})
        assert err

        # get_programs
        err, data = _call_tool(srv, "get_programs", {"service": "radiko", "station": "TBS", "date": "20261128"})
        assert not err and data[0]["title"] == "テスト番組"
        err, data = _call_tool(srv, "get_programs", {"service": "radiru", "station": "r1"})
        assert not err and data[0]["title"] == "NHKニュース"
        err, _ = _call_tool(srv, "get_programs", {"station": ""})
        assert err
        err, _ = _call_tool(srv, "get_programs", {"service": "invalid", "station": "TBS"})
        assert err

        # ondemand series & episodes & favorites
        err, data = _call_tool(srv, "list_ondemand_series", {"gogaku": True})
        assert not err and data[0]["site_id"] == "s1"
        err, _ = _call_tool(
            srv, "record_ondemand", {"stream_url": "https://nhk.example/od.m3u8", "title": "第1回"}
        )
        assert err
        err, data = _call_tool(srv, "list_ondemand_episodes", {"site_id": "s1"})
        assert not err and data[0]["episode_title"] == "第1回"
        err, _ = _call_tool(srv, "list_ondemand_episodes", {"site_id": ""})
        assert err
        err, data = _call_tool(srv, "list_favorites")
        assert not err and data[0]["station_id"] == "TBS"

        # record_live returns immediately; wait=true is rejected so stop_recording remains usable.
        err, data = _call_tool(
            srv,
            "record_live",
            {"service": "radiko", "station": "TBS", "duration_sec": 10, "output_path": str(tmp_path / "l.m4a")},
        )
        assert not err and data["status"] == "recording"
        assert srv.recorder.started[-1]["on_recorded"] is not None
        assert srv.recorder.started[-1]["auto_rename"] is False
        err, _ = _call_tool(srv, "record_live", {"station": "TBS", "wait": True})
        assert err
        err, data = _call_tool(srv, "record_live", {"service": "radiru", "station": "r1", "wait": False})
        assert not err and data["job_id"] == "j2"
        err, _ = _call_tool(srv, "record_live", {"service": "radiru", "station": "missing"})
        assert err
        err, _ = _call_tool(srv, "record_live", {"service": "bad", "station": "TBS"})
        assert err
        err, _ = _call_tool(srv, "record_live", {"station": ""})
        assert err
        err, _ = _call_tool(srv, "record_live", {"station": "TBS", "duration_sec": 0})
        assert err

        # record_timefree (valid + errors)
        err, data = _call_tool(
            srv,
            "record_timefree",
            {"station": "TBS", "ft": "20261128080000", "to": "20261128090000", "wait": False},
        )
        assert not err and data["is_timefree"] is True
        assert srv.recorder.started[-1]["auto_rename"] is True
        err, data = _call_tool(
            srv,
            "record_timefree",
            {"station": "TBS", "ft": "20261128080000", "to": "20261128090000", "wait": True},
        )
        assert err
        err, _ = _call_tool(srv, "record_timefree", {"station": "", "ft": "20261128080000", "to": "20261128090000"})
        assert err
        err, _ = _call_tool(srv, "record_timefree", {"station": "TBS", "ft": "20261128090000", "to": "20261128080000"})
        assert err

        # record_ondemand (valid + security / validation errors)
        err, data = _call_tool(
            srv,
            "record_ondemand",
            {"stream_url": "https://nhk.example/od.m3u8", "title": "第1回"},
        )
        assert not err and data["title"] == "第1回" and data["status"] == "recording"
        err, _ = _call_tool(srv, "record_ondemand", {"stream_url": "https://other.example/od.m3u8", "title": "x"})
        assert err
        err, _ = _call_tool(srv, "record_ondemand", {"stream_url": "file:///etc/passwd", "title": "x"})
        assert err
        err, _ = _call_tool(srv, "record_ondemand", {"stream_url": "https://nhk.example/od.m3u8", "title": ""})
        assert err
        err, _ = _call_tool(
            srv, "record_ondemand", {"stream_url": "https://nhk.example/od.m3u8", "title": "x", "duration_sec": -1}
        )
        assert err

        # list_recordings & stop_recording
        err, jobs = _call_tool(srv, "list_recordings")
        assert not err and len(jobs) >= 4
        err, stopped = _call_tool(srv, "stop_recording", {"job_id": "j2"})
        assert not err and stopped["status"] == "canceled"
        err, missing = _call_tool(srv, "stop_recording", {"job_id": "nope"})
        assert not err and missing["status"] == "not_found"
        err, _ = _call_tool(srv, "stop_recording", {"job_id": ""})
        assert err

        # play_live & stop_playback
        err, play_res = _call_tool(srv, "play_live", {"service": "radiko", "station": "TBS"})
        assert not err and play_res["playing"] is True
        err, _ = _call_tool(srv, "play_live", {"station": ""})
        assert err
        err, stop_res = _call_tool(srv, "stop_playback")
        assert not err and stop_res["playing"] is False
    finally:
        srv.close()


def test_mcp_entrypoints(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AIRCHECK_CONFIG_DIR", str(tmp_path))
    called: list[str] = []

    class FakeServer:
        def serve_stdio(self):
            called.append("served")

    monkeypatch.setattr(mcp_mod, "AirCheckMCPServer", FakeServer)
    monkeypatch.setattr(mcp_mod, "setup_logging", lambda: tmp_path / "aircheck.log")
    assert mcp_mod.main() == 0
    assert cli_mod.main(["mcp"]) == 0
    assert called == ["served", "served"]


def test_mcp_remote_recording_callback_and_episode_url_filter(tmp_path: Path, monkeypatch):
    srv = _make_server(tmp_path)
    try:
        srv.settings.save_target = SaveTarget.GDRIVE.value
        monkeypatch.setattr(mcp_mod, "require_recording_destination", lambda *_args: None)
        finished = []
        monkeypatch.setattr(
            mcp_mod,
            "postprocess_recording",
            lambda path, *, station_name, **_kw: finished.append((path, station_name)),
        )
        upload, local = srv._recording_callbacks("NHK")
        assert upload is not None and local is None
        upload(tmp_path / "show.m4a")
        assert finished == [(tmp_path / "show.m4a", "NHK")]

        bad = OnDemandEpisode("番組", "危険なURL", "http://127.0.0.1/internal")
        good = OnDemandEpisode("番組", "正規URL", "https://nhk.example/approved.m3u8")
        monkeypatch.setattr(srv.radiru, "get_ondemand_episodes", lambda *_args: [bad, good])
        srv._approved_ondemand_urls.update(f"https://old.example/{i}" for i in range(2049))
        episodes = srv._tool_list_ondemand_episodes({"site_id": "site"})
        assert [episode["stream_url"] for episode in episodes] == [good.stream_url]
        assert srv._approved_ondemand_urls == {good.stream_url}
    finally:
        srv.close()
