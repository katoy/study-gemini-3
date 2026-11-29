"""Services / Media / MCP モジュールの未カバー分岐を網羅するテスト。"""

from __future__ import annotations

import io
import subprocess
import time
from datetime import date, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pytest_httpx import HTTPXMock

from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import (
    OutputFormat,
    RecordingJob,
    RecordingStatus,
    ServiceType,
)
from aircheck.mcp_server import AirCheckMCPServer
from aircheck.media import hls_prefetch as hp
from aircheck.media import player as player_mod
from aircheck.media import recorder as recorder_mod
from aircheck.media.player import RadioPlayer, validate_stream_url
from aircheck.media.recorder import RadioRecorder, _iter_stderr_lines
from aircheck.services import gdrive as gdrive_mod
from aircheck.services.gdrive import GDriveError, GoogleDriveClient, validate_gdrive_folder_path
from aircheck.services.radiko import RadikoClient, RadikoError
from aircheck.services.radiru import RadiruClient, RadiruError, parse_ondemand_start_time


def test_radiko_remaining_branches(httpx_mock: HTTPXMock, monkeypatch):
    monkeypatch.setattr("aircheck.services.radiko.time.sleep", lambda _s: None)
    with httpx.Client() as http_client:
        client = RadikoClient(client=http_client)

        # 不正 XML パースエラー (stations / all stations / programs / live stream)
        httpx_mock.add_response(url="https://radiko.jp/v3/station/list/JP13.xml", text="<broken")
        with pytest.raises(RadikoError):
            client.get_stations("JP13")

        httpx_mock.add_response(url="https://radiko.jp/v3/station/region/full.xml", text="<broken")
        with pytest.raises(RadikoError):
            client.get_stations("all")

        # get_stations キャッシュヒット
        httpx_mock.add_response(
            url="https://radiko.jp/v3/station/list/JP14.xml",
            text="<stations><station><id>YFM</id><name>Fm</name></station></stations>",
        )
        assert len(client.get_stations("JP14")) == 1
        assert len(client.get_stations("JP14")) == 1  # キャッシュヒット

        # get_programs_by_date: area_id == "all" 拒否 & 不正 XML
        with pytest.raises(ValueError):
            client.get_programs_by_date("all", date(2026, 11, 29))

        httpx_mock.add_response(url="https://radiko.jp/v3/program/date/20261129/JP13.xml", text="<broken")
        with pytest.raises(RadikoError):
            client.get_programs_by_date("JP13", date(2026, 11, 29))

        # get_live_stream: 不正 XML
        httpx_mock.add_response(
            url="https://radiko.jp/v2/api/auth1",
            headers={"x-radiko-authtoken": "tok", "x-radiko-keyoffset": "0", "x-radiko-keylength": "16"},
        )
        httpx_mock.add_response(url="https://radiko.jp/v2/api/auth2", text="JP13,Tokyo,Japan")
        httpx_mock.add_response(url="https://radiko.jp/v2/station/stream_smh_multi/TBS.xml", text="<broken")
        with pytest.raises(RadikoError):
            client.get_live_stream("TBS")

        # タイムフリー 24 時間超エラー
        t0 = datetime(2026, 11, 28, 0, 0)
        with pytest.raises(RadikoError, match="24 時間"):
            client.get_timefree_stream("TBS", t0, t0 + timedelta(hours=25))
        with pytest.raises(RadikoError, match="24 時間"):
            client.get_timefree_record_source("TBS", t0, t0 + timedelta(hours=25))

        # _timefree_base_url キャッシュヒット + チャンク取得 503 リトライ成功 & 404 即時失敗
        httpx_mock.add_response(
            url="https://radiko.jp/v3/station/stream/pc_html5/TBS.xml",
            text='<urls><url timefree="1" areafree="0"><playlist_create_url>https://tf.example/p.m3u8</playlist_create_url></url></urls>',
        )
        assert client._timefree_base_url("TBS") == "https://tf.example/p.m3u8"
        assert client._timefree_base_url("TBS") == "https://tf.example/p.m3u8"  # キャッシュヒット

        # 1回目 503 → 2回目 200 (media なし → 空) → RadikoError
        httpx_mock.add_response(status_code=503)
        httpx_mock.add_response(text="#EXTM3U\n# no media url\n")
        with pytest.raises(RadikoError):
            client.get_timefree_record_source("TBS", t0, t0 + timedelta(minutes=1))

        # 404 はリトライせず即時 HTTPStatusError
        httpx_mock.add_response(status_code=404)
        with pytest.raises(httpx.HTTPStatusError):
            client.get_timefree_record_source("TBS", t0, t0 + timedelta(minutes=1))

        # ConnectError リトライ上限超過
        for _ in range(3):
            httpx_mock.add_exception(httpx.ConnectError("net down"))
        with pytest.raises(httpx.ConnectError):
            client.get_timefree_record_source("TBS", t0, t0 + timedelta(minutes=1))


def test_radiru_remaining_branches(httpx_mock: HTTPXMock):
    # parse_ondemand_start_time のエラー・エッジ分岐
    assert parse_ondemand_start_time(start_time_raw="invalid", aa_contents_id="20269999999999", onair_date="abc") is None
    assert parse_ondemand_start_time(onair_date="2月30日午前12:00") is None  # 存在しない日付 & 午前12時→0時
    dt_am12 = parse_ondemand_start_time(onair_date="2026年8月1日午前12:15")
    assert dt_am12 == datetime(2026, 8, 1, 0, 15)

    with httpx.Client() as http_client:
        client = RadiruClient(client=http_client)

        # 不正 XML
        httpx_mock.add_response(url="https://www.nhk.or.jp/radio/config/config_web.xml", text="<broken")
        with pytest.raises(RadiruError):
            client.fetch_config(force=True)

        # 正常設定登録
        httpx_mock.add_response(
            url="https://www.nhk.or.jp/radio/config/config_web.xml",
            text=(
                "<radiru_config>"
                "<url_program_day>//api.nhk.jp/r8/pg/date/{service}/{area}/[YYYY-MM-DD].json</url_program_day>"
                "<stream_url><data><area>tokyo</area><areajp>東京</areajp><areakey>130</areakey>"
                "<r1hls>https://nhk/r1.m3u8</r1hls><fmhls>https://nhk/fm.m3u8</fmhls></data></stream_url>"
                "</radiru_config>"
            ),
        )
        assert "tokyo" in client.fetch_config(force=True)

        # 番組表: 不正 JSON & 非 dict JSON
        httpx_mock.add_response(url="https://api.nhk.jp/r8/pg/date/r1/130/2026-11-29.json", text="not-json")
        with pytest.raises(RadiruError):
            client.get_programs_by_date("tokyo", "r1", date(2026, 11, 29))

        httpx_mock.add_response(url="https://api.nhk.jp/r8/pg/date/r1/130/2026-11-29.json", json=[1, 2, 3])
        assert client.get_programs_by_date("tokyo", "r1", date(2026, 11, 29)) == []

        # 聴き逃し一覧: 不正 JSON & 非 dict JSON
        httpx_mock.add_response(
            url="https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/corners/new_arrivals",
            text="not-json",
        )
        with pytest.raises(RadiruError):
            client.get_ondemand_series(gogaku=False)

        httpx_mock.add_response(
            url="https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/corners/new_arrivals",
            json=[],
        )
        assert client.get_ondemand_series(gogaku=False) == []

        # エピソード一覧: 不正 JSON / 非 dict / 不正 duration
        httpx_mock.add_response(
            url="https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series?site_id=s1",
            text="not-json",
        )
        with pytest.raises(RadiruError):
            client.get_ondemand_episodes("s1")

        httpx_mock.add_response(
            url="https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series?site_id=s1",
            json=[],
        )
        assert client.get_ondemand_episodes("s1") == []

        httpx_mock.add_response(
            url="https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series?site_id=s1",
            json={"title": "S", "episodes": [{"stream_url": "https://nhk/a.m3u8", "title": "E", "duration": "bad"}]},
        )
        eps = client.get_ondemand_episodes("s1")
        assert len(eps) == 1 and eps[0].duration_sec == 0


def test_gdrive_remaining_branches(tmp_path: Path, monkeypatch):
    assert validate_gdrive_folder_path("", allow_empty=True) == ""
    assert validate_gdrive_folder_path("") == "AirCheck"

    with pytest.raises(ValueError):
        GoogleDriveClient(config_path=tmp_path / "r.conf", remote_name="-bad")

    rclone = tmp_path / "rclone"
    rclone.write_text("#!/bin/sh\n", encoding="utf-8")
    conf = tmp_path / "sub" / "rclone.conf"
    client = GoogleDriveClient(config_path=conf, rclone_path=str(rclone))

    # connect: chmod OSError 分岐も含め通す
    monkeypatch.setattr(gdrive_mod.os, "chmod", lambda *_a: (_ for _ in ()).throw(OSError("no chmod")))

    def _fake_connect(cmd, **kw):
        conf.write_text("[aircheck_gdrive]\ntoken = {}\n", encoding="utf-8")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

    monkeypatch.setattr(gdrive_mod.subprocess, "run", _fake_connect)
    client.connect()

    # upload_file: 不正フォルダ名
    sample = tmp_path / "a.m4a"
    sample.write_bytes(b"data")
    with pytest.raises(GDriveError):
        client.upload_file(sample, folder_name="../evil")

    # list_recordings: 不正フォルダ名
    with pytest.raises(GDriveError):
        client.list_recordings(folder_name="../evil")

    # _probe_remote_m4a_duration: TimeoutExpired & 非ゼロ終了 & 2ファイル間の sleep
    monkeypatch.setattr(gdrive_mod.time, "sleep", lambda _s: None)
    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda *a, **kw: (_ for _ in ()).throw(subprocess.TimeoutExpired("rclone", 10.0)),
    )
    assert client._probe_remote_m4a_duration("r:a.m4a", 100) is None

    monkeypatch.setattr(
        gdrive_mod.subprocess,
        "run",
        lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"err"),
    )
    assert client._probe_remote_m4a_duration("r:a.m4a", 100) is None

    # list_recordings で 2 件プローブして sleep 分岐を踏む
    call_idx = 0

    def _list_and_probe(cmd, **kw):
        nonlocal call_idx
        call_idx += 1
        if "lsjson" in cmd:
            return subprocess.CompletedProcess(
                cmd,
                0,
                stdout='[{"Path":"a.m4a","Size":100},{"Path":"b.m4a","Size":100}]',
                stderr="",
            )
        return subprocess.CompletedProcess(cmd, 1, stdout=b"", stderr=b"")

    monkeypatch.setattr(gdrive_mod.subprocess, "run", _list_and_probe)
    recs = client.list_recordings(probe_durations=True)
    assert len(recs) == 2


def test_hls_prefetch_remaining_branches(httpx_mock: HTTPXMock, tmp_path: Path, monkeypatch):
    # _headers_for_url: 同一/別オリジン
    assert hp._headers_for_url("https://a.example/s.aac", "https://a.example/m.m3u8", {"X": "1"}) == {"X": "1"}
    assert hp._headers_for_url("http://a.example/s.aac", "https://a.example/m.m3u8", {"X": "1"}) is None

    # 安全でないプレイリスト URL / バリアント URL は None
    with httpx.Client() as client:
        assert hp.prefetch_hls_vod("http://127.0.0.1/a.m3u8", client=client) is None

        httpx_mock.add_response(
            url="https://vod.example/m.m3u8",
            text="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100\nhttp://127.0.0.1/evil.m3u8\n",
        )
        assert hp.prefetch_hls_vod("https://vod.example/m.m3u8", client=client) is None

        # Content-Length 超過で即 ValueError
        monkeypatch.setattr(hp, "MAX_SEGMENT_BYTES", 4)
        m3u8 = tmp_path / "cl.m3u8"
        m3u8.write_text("#EXTM3U\n#EXTINF:5.0,\nhttps://cdn.example/big.aac\n#EXT-X-ENDLIST\n", encoding="utf-8")
        httpx_mock.add_response(url="https://cdn.example/big.aac", headers={"content-length": "999"}, content=b"12")
        with pytest.raises(ValueError, match="上限"):
            hp.prefetch_hls_vod(str(m3u8), client=client)

        # 404 はリトライせず即失敗
        monkeypatch.setattr(hp, "MAX_SEGMENT_BYTES", 1024)
        httpx_mock.add_response(url="https://cdn.example/big.aac", status_code=404)
        with pytest.raises(httpx.HTTPStatusError):
            hp.prefetch_hls_vod(str(m3u8), client=client)

        # ネットワーク例外 (ConnectError) リトライ失敗
        monkeypatch.setattr(hp, "SEGMENT_RETRY_COUNT", 1)
        httpx_mock.add_exception(httpx.ConnectError("net1"))
        httpx_mock.add_exception(httpx.ConnectError("net2"))
        with pytest.raises(httpx.ConnectError):
            hp.prefetch_hls_vod(str(m3u8), client=client)

    # 自前 client の _guard_request フック（クロスオリジンリダイレクトで認証ヘッダ除去）
    httpx_mock.add_response(
        url="https://origin.example/m.m3u8",
        status_code=302,
        headers={"Location": "https://other.example/m.m3u8"},
    )
    httpx_mock.add_response(
        url="https://other.example/m.m3u8",
        text="#EXTM3U\n#EXTINF:5.0,\nhttps://other.example/s.aac\n#EXT-X-ENDLIST\n",
    )
    httpx_mock.add_response(url="https://other.example/s.aac", content=b"DATA")
    res = hp.prefetch_hls_vod(
        "https://origin.example/m.m3u8",
        headers={"X-Radiko-AuthToken": "secret"},
    )
    assert res is not None
    reqs = httpx_mock.get_requests()
    other_req = [r for r in reqs if str(r.url) == "https://other.example/m.m3u8"][0]
    assert "x-radiko-authtoken" not in {k.lower() for k in other_req.headers}
    import shutil
    shutil.rmtree(res.temp_dir, ignore_errors=True)


def test_player_and_recorder_remaining_branches(tmp_path: Path, monkeypatch):
    # player: 不正スキーム & _sanitize_title エッジ
    with pytest.raises(ValueError):
        validate_stream_url("ftp://example.com/a.m3u8")
    assert player_mod._sanitize_title("   ") == player_mod.APP_DISPLAY_NAME
    assert player_mod._sanitize_title("-evil") == " -evil"

    # _launch_vlc: wait TimeoutExpired → kill → wait TimeoutExpired
    class HangingFfmpeg:
        def __init__(self):
            self.stdout = io.BytesIO()
            self.killed = False

        def terminate(self):
            pass

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("ffmpeg", timeout or 2.0)

        def kill(self):
            self.killed = True

    hang = HangingFfmpeg()
    calls = 0

    def _fake_popen(cmd, **kw):
        nonlocal calls
        calls += 1
        if calls == 1:
            return hang
        raise OSError("vlc failed")

    monkeypatch.setattr(player_mod.subprocess, "Popen", _fake_popen)
    pl = RadioPlayer()
    with pytest.raises(OSError):
        pl._launch_vlc("vlc", "https://example.com/a.m3u8", "T", {"X-A": "1"})
    assert hang.killed is True

    # _iter_stderr_lines: 改行なし最終バッファ + MAX_STDERR_LINE_BYTES 超過切り詰め
    monkeypatch.setattr(recorder_mod, "MAX_STDERR_LINE_BYTES", 32)
    lines = list(_iter_stderr_lines(io.BytesIO(b"A" * 100)))
    assert len(lines) == 1 and len(lines[0]) == 32

    # _terminate_process: TimeoutExpired -> kill -> TimeoutExpired & fileno pipe close
    class StubProc:
        def __init__(self):
            self.stdin = io.BytesIO()
            self.stderr = io.BytesIO()
            self.killed = False

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("ffmpeg", timeout or 2.0)

        def kill(self):
            self.killed = True

    sp = StubProc()
    RadioRecorder._terminate_process(sp)  # type: ignore[arg-type]
    assert sp.killed is True

    # _prune_completed_jobs_locked: 上限超過時に古いジョブが削除される
    rec = RadioRecorder()
    monkeypatch.setattr(recorder_mod, "MAX_COMPLETED_JOBS", 2)
    for i in range(4):
        rec._jobs[f"j{i}"] = RecordingJob(
            job_id=f"j{i}",
            title="T",
            station_name="S",
            service=ServiceType.RADIKO,
            stream_url="https://example.com/a.m3u8",
            output_path=tmp_path / f"{i}.m4a",
            status=RecordingStatus.FINISHED,
        )
    rec._prune_completed_jobs_locked()
    assert len(rec._jobs) == 2

    # _finish_job: on_progress コールバックが例外を出しても落ちない
    j = rec._jobs["j3"]
    rec._finish_job(j, RecordingStatus.FINISHED, "", lambda _p: (_ for _ in ()).throw(RuntimeError("cb err")))

    # _monitor_process: 進捗コールバック例外 & proc.wait 例外
    class WaitFailProc:
        stdin = None
        stderr = io.BytesIO(b"size= 1kB time=00:00:01.00 bitrate= 64.0kbits/s speed=1.0x\n")

        def poll(self):
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            if timeout is None:
                raise RuntimeError("wait boom")
            return 0

    j_err = RecordingJob(
        job_id="je",
        title="T",
        station_name="S",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "e.m4a",
    )
    rec._monitor_process(
        j_err,
        WaitFailProc(),  # type: ignore[arg-type]
        lambda _p: (_ for _ in ()).throw(RuntimeError("cb boom")),
    )
    assert j_err.status == RecordingStatus.ERROR

    # _run_prefetch_and_record: _spawn_ffmpeg 直後にキャンセルされていた場合
    monkeypatch.setattr(recorder_mod, "prefetch_hls_vod", lambda *_a, **_kw: None)
    canceled_proc = StubProc()

    def _spawn_and_cancel(self, job, url, headers):
        with self._lock:
            self._canceled.add(job.job_id)
        return canceled_proc

    monkeypatch.setattr(RadioRecorder, "_spawn_ffmpeg", _spawn_and_cancel)
    rec3 = RadioRecorder()
    jc = rec3.start_recording(
        title="Race",
        station_name="NHK",
        service=ServiceType.RADIRU_ONDEMAND,
        stream_url="https://nhk.example/od.m3u8",
        output_path=tmp_path / "race.m4a",
    )
    for _ in range(100):
        if jc.status == RecordingStatus.CANCELED:
            break
        time.sleep(0.01)
    assert jc.status == RecordingStatus.CANCELED
    assert canceled_proc.killed is True


def test_mcp_server_remaining_branches(tmp_path: Path, monkeypatch):
    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path)))

    class DummyRecorder:
        def __init__(self):
            self.stopped: list[str] = []
            self.job = RecordingJob(
                job_id="j1",
                title="T",
                station_name="TBS",
                service=ServiceType.RADIKO,
                stream_url="u",
                output_path=tmp_path / "a.m4a",
                status=RecordingStatus.RECORDING,
            )

        def get_job(self, jid):
            return self.job

        def stop_recording(self, jid):
            self.stopped.append(jid)

        def start_recording(self, **kw):
            raise RuntimeError("start boom")

        def stop_all(self):
            pass

    class DummyRadiko:
        def get_timefree_record_source(self, sid, ft, to):
            return str(tmp_path / "aircheck-tf-TBS-1.m3u8"), {}

        def close(self):
            pass

    class DummyRadiru:
        def close(self):
            pass

    class DummyPlayer:
        def stop(self):
            pass

    rec = DummyRecorder()
    srv = AirCheckMCPServer(
        store=store,
        radiko=DummyRadiko(),  # type: ignore[arg-type]
        radiru=DummyRadiru(),  # type: ignore[arg-type]
        recorder=rec,  # type: ignore[arg-type]
        player=DummyPlayer(),  # type: ignore[arg-type]
    )
    try:
        # output_path パストラバーサル & 先頭ハイフン拒否
        with pytest.raises(ValueError, match="保存先フォルダ"):
            srv._resolve_output_path({"output_path": "/etc/passwd"}, station_name="S", title="T", fmt=OutputFormat.M4A)
        with pytest.raises(ValueError, match="不正な出力ファイル名"):
            srv._resolve_output_path({"output_path": "-evil.m4a"}, station_name="S", title="T", fmt=OutputFormat.M4A)

        # _wait_job タイムアウト
        ticks = iter([0.0, 100.0])
        monkeypatch.setattr("aircheck.mcp_server.time.monotonic", lambda: next(ticks))
        with pytest.raises(TimeoutError):
            srv._wait_job("j1", timeout_sec=1.0)
        assert rec.stopped == ["j1"]

        # record_timefree: 24時間超拒否 & start_recording 失敗時のクリーンアップ
        with pytest.raises(ValueError, match="24 時間"):
            srv._tool_record_timefree({"station": "TBS", "ft": "20261128000000", "to": "20261129010000"})

        with pytest.raises(RuntimeError, match="start boom"):
            srv._tool_record_timefree({"station": "TBS", "ft": "20261128080000", "to": "20261128090000"})
    finally:
        srv.close()
