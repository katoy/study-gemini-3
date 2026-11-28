from __future__ import annotations

import json
import shutil
import subprocess
import time
from datetime import date
from pathlib import Path

import httpx
import pytest

from aircheck.core.models import OutputFormat, RecordingStatus, ServiceType
from aircheck.media.recorder import RadioRecorder
from aircheck.services.radiko import RadikoClient
from aircheck.services.radiru import RadiruClient


def _ffprobe_duration(path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(proc.stdout)
    return float(data["format"]["duration"])


@pytest.mark.live
def test_live_e2e_radiko_fetch_and_record(tmp_path: Path):
    """Live E2E: connect to radiko.jp, fetch area/stations/programs, and record 3s of live audio."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe required")

    client = RadikoClient()
    try:
        area = client.detect_area()
        assert area.startswith("JP")
        stations = client.get_stations(area)
        assert len(stations) > 0
        progs = client.get_programs_by_date(area, date.today(), station_id=stations[0].station_id)
        assert len(progs) > 0

        stream_url, headers = client.get_live_stream(stations[0].station_id)
        out_path = tmp_path / "live_radiko.m4a"
        recorder = RadioRecorder()
        job = recorder.start_recording(
            title="LiveE2E",
            station_name=stations[0].name,
            service=ServiceType.RADIKO,
            stream_url=stream_url,
            output_path=out_path,
            output_format=OutputFormat.M4A,
            headers=headers,
            duration_sec=3,
        )
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline and job.status == RecordingStatus.RECORDING:
            time.sleep(0.2)
        assert job.status == RecordingStatus.FINISHED
        assert out_path.exists()
        assert _ffprobe_duration(out_path) >= 2.0
    finally:
        client.close()


@pytest.mark.live
def test_live_e2e_radiru_fetch_ondemand_and_record(tmp_path: Path):
    """Live E2E: connect to NHK Radiru, fetch areas/stations/ondemand, and record 3s of R1."""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe required")

    client = RadiruClient()
    try:
        areas = client.list_areas(include_all=True)
        assert areas[0].area_id == "all"
        stations = client.get_stations("tokyo")
        assert len(stations) >= 2
        series = client.get_ondemand_series(gogaku=False)
        assert len(series) > 0

        out_path = tmp_path / "live_radiru.m4a"
        recorder = RadioRecorder()
        job = recorder.start_recording(
            title="LiveRadiruE2E",
            station_name=stations[0].name,
            service=ServiceType.RADIRU,
            stream_url=stations[0].stream_url,
            output_path=out_path,
            output_format=OutputFormat.M4A,
            duration_sec=3,
        )
        deadline = time.monotonic() + 25.0
        while time.monotonic() < deadline and job.status == RecordingStatus.RECORDING:
            time.sleep(0.2)
        assert job.status == RecordingStatus.FINISHED
        assert out_path.exists()
        assert _ffprobe_duration(out_path) >= 2.0
    finally:
        client.close()


@pytest.mark.live
def test_live_radiko_all_covers_every_area():
    """Live: radiko の「全国」一覧が 47 エリアの局をすべて網羅していることを確認する。"""
    client = RadikoClient()
    try:
        all_ids = {s.station_id for s in client.get_stations("all")}
        area_ids: set[str] = set()
        for area in client.list_areas():
            area_ids.update(s.station_id for s in client.get_stations(area.area_id))
    finally:
        client.close()
    assert len(all_ids) >= 100
    assert all_ids == area_ids


@pytest.mark.live
def test_live_radiru_all_streams_reachable():
    """Live: らじる★らじるの全局（8 エリア × R1 / FM）のストリームに接続できることを確認する。"""
    client = RadiruClient()
    try:
        stations = client.get_stations("all")
    finally:
        client.close()
    assert {s.channel_key for s in stations} == {"r1", "fm"}
    assert len(stations) == 16
    dead = []
    with httpx.Client(timeout=10, follow_redirects=True) as http:
        for st in stations:
            try:
                resp = http.get(st.stream_url)
                if resp.status_code != 200 or "#EXTM3U" not in resp.text:
                    dead.append((st.station_id, resp.status_code))
            except httpx.HTTPError as exc:
                dead.append((st.station_id, repr(exc)))
    assert dead == []


@pytest.mark.live
def test_live_radiru_schedule_available():
    """Live: らじる★らじるの R1 / FM 番組表（r8 API）が取得できることを確認する。"""
    client = RadiruClient()
    try:
        today = client.available_dates()[1]
        for channel in ("r1", "fm"):
            progs = client.get_programs_by_date("tokyo", channel, today)
            assert len(progs) > 10, channel
            assert all(p.title and p.start_time < p.end_time for p in progs)
    finally:
        client.close()


@pytest.mark.live
def test_live_radiko_schedule_and_timefree_record(tmp_path: Path):
    """Live: radiko の番組表を取得し、放送済み番組をタイムフリーで 5 秒録音できることを確認する。"""
    if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
        pytest.skip("ffmpeg/ffprobe required")
    from aircheck.core.timeutil import today_jst

    client = RadikoClient()
    try:
        area = client.detect_area()
        station_id = client.get_stations(area)[0].station_id
        progs = client.get_programs_by_date(area, today_jst(), station_id=station_id)
        assert len(progs) > 5
        past = [p for p in progs if p.can_timefree and p.is_past]
        assert past, "放送済みのタイムフリー対象番組がない"
        target = past[-1]
        url, headers = client.get_timefree_stream(station_id, target.start_time, target.end_time)
        out_path = tmp_path / "timefree.m4a"
        recorder = RadioRecorder()
        job = recorder.start_recording(
            title="TimeFreeE2E",
            station_name=station_id,
            service=ServiceType.RADIKO,
            stream_url=url,
            output_path=out_path,
            output_format=OutputFormat.M4A,
            headers=headers,
            duration_sec=5,
            is_timefree=True,
        )
        deadline = time.monotonic() + 40.0
        while time.monotonic() < deadline and job.status == RecordingStatus.RECORDING:
            time.sleep(0.2)
        assert job.status == RecordingStatus.FINISHED, job.progress
        assert _ffprobe_duration(out_path) >= 4.0
    finally:
        client.close()


@pytest.mark.live
def test_live_station_logos_reachable():
    """Live: 局カードに使うロゴ（NHK AM / FM・らじる・radiko 各局）がアプリの UA で取得できることを確認する。"""
    from aircheck.gui.widgets.image_cache import USER_AGENT
    from aircheck.services.radiru import NHK_BRAND_LOGO, NHK_CHANNEL_LOGOS, NHK_GOGAKU_LOGO

    client = RadikoClient()
    try:
        radiko_logos = [s.logo_url for s in client.get_stations("all") if s.logo_url]
    finally:
        client.close()
    urls = [*NHK_CHANNEL_LOGOS.values(), NHK_BRAND_LOGO, NHK_GOGAKU_LOGO, *radiko_logos]
    failed = []
    with httpx.Client(timeout=10, follow_redirects=True, headers={"User-Agent": USER_AGENT}) as http:
        for url in urls:
            resp = http.get(url)
            if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
                failed.append((url, resp.status_code))
    assert failed == []
