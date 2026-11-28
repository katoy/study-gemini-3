from __future__ import annotations

import io
import shutil
import threading
import time
from pathlib import Path

import httpx
import pytest
from pytest_httpx import HTTPXMock

from aircheck.core.models import OutputFormat, RecordingProgress, RecordingStatus, ServiceType
from aircheck.media import hls_prefetch as hp
from aircheck.media import recorder as recorder_mod
from aircheck.media.hls_prefetch import (
    PrefetchProgress,
    _parse_vod_segments,
    _segment_suffix,
    _select_best_variant,
    format_seconds_hms,
    format_size_kb,
    prefetch_hls_vod,
)
from aircheck.media.recorder import RadioRecorder, _cleanup_temp_playlist, build_ffmpeg_command


def test_formatters_and_parsers():
    assert format_seconds_hms(3661.5) == "01:01:01.50"
    assert format_seconds_hms(-5.0) == "00:00:00.00"
    assert format_size_kb(2048) == "2kB"
    assert _segment_suffix("https://cdn.example/a/001.aac?token=1") == ".aac"
    assert _segment_suffix("https://cdn.example/a/seg_without_ext") == ".ts"

    # 最高帯域幅（最高品質）のバリアントを選ぶ
    master = (
        "#EXTM3U\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=48000\n"
        "low.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=128000\n"
        "high.m3u8\n"
        "#EXT-X-STREAM-INF:BANDWIDTH=64000\n"
        "mid.m3u8\n"
    )
    assert _select_best_variant(master, "https://nhk.example/vod/master.m3u8") == "https://nhk.example/vod/high.m3u8"
    assert _select_best_variant("#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n", "https://nhk.example/") is None

    # ライブ（ENDLIST なし）や暗号化（AES-128）は対象外
    assert _parse_vod_segments("#EXTM3U\n#EXTINF:5.0,\nhttps://e/1.aac\n", None) is None
    assert (
        _parse_vod_segments(
            "#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"k\"\n#EXTINF:5.0,\nhttps://e/1.aac\n#EXT-X-ENDLIST\n",
            None,
        )
        is None
    )
    # ローカルセグメントのみは対象外
    assert _parse_vod_segments("#EXTM3U\n#EXTINF:5.0,\nseg0.ts\n#EXT-X-ENDLIST\n", None) is None

    # duration_sec 指定時は必要区間 + 余裕分で打ち切る
    vod = (
        "#EXTM3U\n"
        "#EXTINF:5.0,\nhttps://e/1.aac\n"
        "#EXTINF:5.0,\nhttps://e/2.aac\n"
        "#EXTINF:5.0,\nhttps://e/3.aac\n"
        "#EXTINF:5.0,\nhttps://e/4.aac\n"
        "#EXT-X-ENDLIST\n"
    )
    segs = _parse_vod_segments(vod, None, duration_sec=4)
    assert segs is not None and len(segs) == 3  # 5+5+5 = 15 >= 4+10


def test_prefetch_local_playlist_bit_exact_and_progress(httpx_mock: HTTPXMock, tmp_path: Path):
    m3u8 = tmp_path / "tf.m3u8"
    m3u8.write_text(
        "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-PLAYLIST-TYPE:VOD\n"
        "#EXTINF:5.0,\nhttps://cdn.example/s1.aac\n"
        "#EXTINF:5.0,\nhttps://cdn.example/s2.aac\n"
        "#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )
    httpx_mock.add_response(url="https://cdn.example/s1.aac", content=b"AAC_PAYLOAD_1")
    httpx_mock.add_response(url="https://cdn.example/s2.aac", content=b"AAC_PAYLOAD_2")

    progresses: list[PrefetchProgress] = []
    res = prefetch_hls_vod(str(m3u8), on_progress=progresses.append)
    assert res is not None
    try:
        assert res.segment_count == 2
        assert res.total_bytes == len(b"AAC_PAYLOAD_1") + len(b"AAC_PAYLOAD_2")
        assert (res.temp_dir / "seg_00000.aac").read_bytes() == b"AAC_PAYLOAD_1"
        assert (res.temp_dir / "seg_00001.aac").read_bytes() == b"AAC_PAYLOAD_2"
        text = res.playlist_path.read_text(encoding="utf-8")
        assert "seg_00000.aac" in text and "seg_00001.aac" in text
        assert text.rstrip().endswith("#EXT-X-ENDLIST")
        assert len(progresses) >= 1 and progresses[-1].completed_segments == 2
    finally:
        shutil.rmtree(res.temp_dir, ignore_errors=True)


def test_prefetch_remote_master_selects_highest_quality_and_fallbacks(httpx_mock: HTTPXMock, tmp_path: Path):
    httpx_mock.add_response(
        url="https://vod.example/master.m3u8",
        text="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=32000\nlow.m3u8\n#EXT-X-STREAM-INF:BANDWIDTH=128000\nhigh.m3u8\n",
    )
    httpx_mock.add_response(
        url="https://vod.example/high.m3u8",
        text="#EXTM3U\n#EXTINF:6.0,\nseg0.aac\n#EXT-X-ENDLIST\n",
    )
    httpx_mock.add_response(url="https://vod.example/seg0.aac", content=b"HIGH_QUALITY")

    with httpx.Client() as client:
        res = prefetch_hls_vod("https://vod.example/master.m3u8", client=client)
        assert res is not None
        try:
            assert (res.temp_dir / "seg_00000.aac").read_bytes() == b"HIGH_QUALITY"
        finally:
            shutil.rmtree(res.temp_dir, ignore_errors=True)

        # リモート取得失敗・バリアントなし・メディア取得失敗・ローカル不在は None
        httpx_mock.add_response(url="https://vod.example/err.m3u8", status_code=500)
        assert prefetch_hls_vod("https://vod.example/err.m3u8", client=client) is None

        httpx_mock.add_response(url="https://vod.example/badmaster.m3u8", text="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=1\n")
        assert prefetch_hls_vod("https://vod.example/badmaster.m3u8", client=client) is None

        httpx_mock.add_response(
            url="https://vod.example/m2.m3u8",
            text="#EXTM3U\n#EXT-X-STREAM-INF:BANDWIDTH=100\nmissing.m3u8\n",
        )
        httpx_mock.add_response(url="https://vod.example/missing.m3u8", status_code=404)
        assert prefetch_hls_vod("https://vod.example/m2.m3u8", client=client) is None

        assert prefetch_hls_vod(str(tmp_path / "nonexistent.m3u8"), client=client) is None


def test_prefetch_retry_failure_and_cancel(httpx_mock: HTTPXMock, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(hp.time, "sleep", lambda _s: None)
    m3u8 = tmp_path / "retry.m3u8"
    m3u8.write_text("#EXTM3U\n#EXTINF:5.0,\nhttps://cdn.example/flaky.aac\n#EXT-X-ENDLIST\n", encoding="utf-8")

    # 1 回失敗後にリトライで成功
    httpx_mock.add_response(url="https://cdn.example/flaky.aac", status_code=503)
    httpx_mock.add_response(url="https://cdn.example/flaky.aac", content=b"OK")
    with httpx.Client() as client:
        res = prefetch_hls_vod(str(m3u8), client=client)
        assert res is not None
        shutil.rmtree(res.temp_dir, ignore_errors=True)

        # リトライ上限を超えると例外送出＆一時ディレクトリ掃除
        for _ in range(hp.SEGMENT_RETRY_COUNT + 1):
            httpx_mock.add_response(url="https://cdn.example/flaky.aac", status_code=500)
        with pytest.raises(httpx.HTTPStatusError):
            prefetch_hls_vod(str(m3u8), client=client)

        # キャンセル済みイベントでは即座に None を返す
        cancel = threading.Event()
        cancel.set()
        assert prefetch_hls_vod(str(m3u8), cancel_event=cancel, client=client) is None


def test_recorder_prefetch_integration_cancel_and_fallback(tmp_path: Path, monkeypatch):
    # build_ffmpeg_command の HTTP 入力には -http_persistent 1 が付く
    cmd = build_ffmpeg_command(
        ffmpeg_path="ffmpeg",
        stream_url="https://example.com/a.m3u8",
        output_path=tmp_path / "a.m4a",
        output_format=OutputFormat.M4A,
    )
    assert "-http_persistent" in cmd and cmd[cmd.index("-http_persistent") + 1] == "1"

    # _cleanup_temp_playlist のエッジケース
    _cleanup_temp_playlist("https://example.com/a.m3u8")
    monkeypatch.setattr(recorder_mod.tempfile, "gettempdir", lambda: str(tmp_path))
    tf_file = tmp_path / "aircheck-tf-TBS-123.m3u8"
    tf_file.write_text("#EXTM3U\n", encoding="utf-8")
    _cleanup_temp_playlist(str(tf_file))
    assert not tf_file.exists()

    other_file = tmp_path / "keep.m3u8"
    other_file.write_text("#EXTM3U\n", encoding="utf-8")
    _cleanup_temp_playlist(str(other_file))
    assert other_file.exists()

    orig_resolve = Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self: (_ for _ in ()).throw(OSError("bad")))
    _cleanup_temp_playlist(str(other_file))
    monkeypatch.setattr(Path, "resolve", orig_resolve)

    # 1. プリフェッチ成功 → ffmpeg 実行 → 完了後に一時ディレクトリと一時プレイリストが削除される
    pref_dir = tmp_path / "prefetched"
    pref_dir.mkdir()
    pref_m3u8 = pref_dir / "playlist.m3u8"
    pref_m3u8.write_text("#EXTM3U\n#EXT-X-ENDLIST\n", encoding="utf-8")
    tf_src = tmp_path / "aircheck-tf-TBS-run.m3u8"
    tf_src.write_text("#EXTM3U\n#EXT-X-ENDLIST\n", encoding="utf-8")

    def fake_prefetch(url, *, headers=None, duration_sec=None, cancel_event=None, on_progress=None, **_kw):
        if on_progress:
            on_progress(PrefetchProgress(2, 2, 4096, 10.0, 0.5))
        return hp.PrefetchResult(pref_m3u8, pref_dir, 2, 4096)

    launched_cmds: list[list[str]] = []

    class DoneProc:
        stdin = io.BytesIO()
        stderr = io.BytesIO(b"")

        def poll(self):
            return 0

        def wait(self, timeout=None):
            return 0

    monkeypatch.setattr(recorder_mod, "prefetch_hls_vod", fake_prefetch)
    monkeypatch.setattr(recorder_mod.subprocess, "Popen", lambda c, **kw: launched_cmds.append(c) or DoneProc())

    rec = RadioRecorder()
    events: list[RecordingProgress] = []
    job = rec.start_recording(
        title="TFShow",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url=str(tf_src),
        output_path=tmp_path / "tf.m4a",
        is_timefree=True,
        on_progress=events.append,
    )
    for _ in range(100):
        if job.status == RecordingStatus.FINISHED and not pref_dir.exists() and not tf_src.exists():
            break
        time.sleep(0.01)
    assert job.status == RecordingStatus.FINISHED
    assert str(pref_m3u8) in launched_cmds[-1]
    assert not pref_dir.exists()
    assert not tf_src.exists()
    assert any(e.speed == "20.0x" for e in events)

    # 2. プリフェッチ中のキャンセル
    started = threading.Event()

    def slow_prefetch(url, *, cancel_event=None, **_kw):
        started.set()
        assert cancel_event is not None
        cancel_event.wait(timeout=2.0)
        return None

    monkeypatch.setattr(recorder_mod, "prefetch_hls_vod", slow_prefetch)
    job_cancel = rec.start_recording(
        title="CancelTF",
        station_name="NHK",
        service=ServiceType.RADIRU_ONDEMAND,
        stream_url="https://nhk.example/od.m3u8",
        output_path=tmp_path / "od.m4a",
    )
    assert started.wait(timeout=2.0)
    rec.stop_all()
    for _ in range(100):
        if job_cancel.status == RecordingStatus.CANCELED:
            break
        time.sleep(0.01)
    assert job_cancel.status == RecordingStatus.CANCELED

    # 3. プリフェッチ例外時は元の URL で通常録音にフォールバックする
    monkeypatch.setattr(
        recorder_mod,
        "prefetch_hls_vod",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    job_fb = rec.start_recording(
        title="FallbackTF",
        station_name="NHK",
        service=ServiceType.RADIRU_ONDEMAND,
        stream_url="https://nhk.example/fb.m3u8",
        output_path=tmp_path / "fb.m4a",
    )
    for _ in range(100):
        if job_fb.status == RecordingStatus.FINISHED:
            break
        time.sleep(0.01)
    assert job_fb.status == RecordingStatus.FINISHED
    assert "https://nhk.example/fb.m3u8" in launched_cmds[-1]
