from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time
from collections.abc import Callable
from contextlib import closing
from datetime import datetime
from pathlib import Path

import httpx

from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.filename import build_recording_path
from aircheck.core.logging_setup import setup_logging
from aircheck.core.models import (
    OutputFormat,
    RecordingProgress,
    RecordingStatus,
    SaveTarget,
    ServiceType,
)
from aircheck.core.timeutil import today_jst
from aircheck.media.player import RadioPlayer
from aircheck.media.recorder import RadioRecorder, _cleanup_temp_playlist
from aircheck.services.radiko import RadikoClient, RadikoError
from aircheck.services.radiru import RadiruClient, RadiruError
from aircheck.services.recording_output import postprocess_recording, require_recording_destination

logger = logging.getLogger(__name__)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aircheck",
        description="AirCheck CLI — radiko / NHK らじる★らじる 聴取・録音ツール",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_st = sub.add_parser("stations", help="放送局一覧を表示")
    p_st.add_argument("--service", choices=["radiko", "radiru"], default="radiko")
    p_st.add_argument("--area", default="", help="エリア ID (例: JP13 / tokyo)")

    p_pg = sub.add_parser("programs", help="番組表を表示")
    p_pg.add_argument("--service", choices=["radiko", "radiru"], default="radiko")
    p_pg.add_argument("--area", default="", help="エリア ID (例: JP13 / tokyo)")
    p_pg.add_argument("--station", required=True, help="放送局 ID (例: TBS / r1)")
    p_pg.add_argument("--date", default="", help="日付 YYYYMMDD (省略時は本日)")

    p_rec = sub.add_parser("record", help="ライブ放送を録音")
    p_rec.add_argument("--service", choices=["radiko", "radiru"], default="radiko")
    p_rec.add_argument("--area", default="tokyo", help="らじるエリア (例: tokyo)")
    p_rec.add_argument("--station", required=True, help="放送局 ID (例: TBS / r1 / fm)")
    p_rec.add_argument("--duration", type=int, default=60, help="録音秒数 (デフォルト: 60)")
    p_rec.add_argument("--format", choices=["m4a", "mp3"], default="m4a")
    p_rec.add_argument("--output", default="", help="出力ファイルパス (省略時は自動生成)")

    p_tf = sub.add_parser("record-timefree", help="radiko タイムフリー番組を録音")
    p_tf.add_argument("--station", required=True, help="放送局 ID (例: TBS)")
    p_tf.add_argument("--ft", required=True, help="開始時刻 YYYYMMDDHHMMSS")
    p_tf.add_argument("--to", required=True, help="終了時刻 YYYYMMDDHHMMSS")
    p_tf.add_argument("--title", default="TimeFree", help="番組タイトル")
    p_tf.add_argument("--format", choices=["m4a", "mp3"], default="m4a")
    p_tf.add_argument("--output", default="", help="出力ファイルパス (省略時は自動生成)")

    p_od = sub.add_parser("ondemand", help="NHK らじる聞き逃し番組一覧を表示")
    p_od.add_argument("--gogaku", action="store_true", help="語学番組を表示")

    p_play = sub.add_parser("play", help="ライブ放送を再生 (Ctrl+C で停止)")
    p_play.add_argument("--service", choices=["radiko", "radiru"], default="radiko")
    p_play.add_argument("--area", default="tokyo")
    p_play.add_argument("--station", required=True)

    sub.add_parser("mcp", help="AI クライアント向け MCP サーバーを stdio で起動")

    return parser


def _print_progress(progress: RecordingProgress) -> None:
    print(
        f"\r[{progress.status.value}] time={progress.time} size={progress.size} bitrate={progress.bitrate}",
        end="",
        flush=True,
    )


def _wait_recording(recorder: RadioRecorder, job_id: str) -> int:
    stop_requested = threading.Event()
    stop_sent = False

    def _handle_sigint(_sig, _frame) -> None:
        stop_requested.set()

    prev_handler = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, _handle_sigint)
    try:
        while True:
            if stop_requested.is_set() and not stop_sent:
                stop_sent = True
                print("\n録音を停止中...")
                recorder.stop_recording(job_id)
            job = recorder.get_job(job_id)
            if job is None:
                return 1
            if job.status in (RecordingStatus.FINISHED, RecordingStatus.CANCELED, RecordingStatus.ERROR):
                print()
                if job.status == RecordingStatus.ERROR:
                    err = job.progress.error_message if job.progress else "unknown error"
                    print(f"録音エラー: {err}", file=sys.stderr)
                    return 1
                print(f"保存完了 ({job.status.value}): {job.output_path}")
                return 0
            time.sleep(0.3)
    finally:
        if prev_handler is not None:
            signal.signal(signal.SIGINT, prev_handler)


def _resolve_live_stream(
    service: str, area: str, station: str
) -> tuple[str, dict[str, str], ServiceType, str] | None:
    if service == "radiko":
        with closing(RadikoClient()) as rclient:
            stream_url, headers = rclient.get_live_stream(station)
        return stream_url, headers, ServiceType.RADIKO, station

    with closing(RadiruClient()) as nclient:
        stations = nclient.get_stations(area)
    matched = [s for s in stations if s.channel_key == station or s.station_id == station]
    if not matched:
        print(f"放送局が見つかりません: {station}", file=sys.stderr)
        return None
    return matched[0].stream_url, {}, ServiceType.RADIRU, matched[0].name


def _recording_callbacks(
    settings: AppSettings, station_name: str
) -> tuple[Callable[[Path], None] | None, Callable[[Path], None] | None]:
    store = ConfigStore()
    require_recording_destination(settings, store)

    def _finish(path: Path) -> None:
        postprocess_recording(path, station_name=station_name, settings=settings, store=store)

    if settings.save_target_enum == SaveTarget.GDRIVE:
        return _finish, None
    return None, _finish


def _cmd_stations(args: argparse.Namespace, _settings: AppSettings) -> int:
    if args.service == "radiko":
        with closing(RadikoClient()) as client:
            area_id = args.area or client.detect_area()
            stations = client.get_stations(area_id)
        print(f"=== radiko ({area_id}) ===")
        for st in stations:
            print(f"{st.station_id:12s}  {st.name}")
        return 0

    with closing(RadiruClient()) as nclient:
        area_id = args.area or "tokyo"
        stations = nclient.get_stations(area_id)
    print(f"=== NHK らじる★らじる ({area_id}) ===")
    for st in stations:
        print(f"{st.channel_key:6s}  {st.name}  {st.stream_url}")
    return 0


def _cmd_programs(args: argparse.Namespace, _settings: AppSettings) -> int:
    target_date = datetime.strptime(args.date, "%Y%m%d").date() if args.date else today_jst()
    if args.service == "radiko":
        with closing(RadikoClient()) as client:
            area_id = args.area or client.detect_area()
            programs = client.get_programs_by_date(area_id, target_date, station_id=args.station)
    else:
        with closing(RadiruClient()) as nclient:
            area_id = args.area or "tokyo"
            programs = nclient.get_programs_by_date(area_id, args.station, target_date)

    for prog in programs:
        tf = "[TF]" if prog.can_timefree else "    "
        print(f"{prog.time_range_str} {tf} {prog.title} ({prog.performer})")
    return 0


def _cmd_ondemand(args: argparse.Namespace, _settings: AppSettings) -> int:
    with closing(RadiruClient()) as client:
        series_list = client.get_ondemand_series(gogaku=args.gogaku)
    for s in series_list:
        print(f"{s.site_id:8s}  {s.display_title}")
    return 0


def _cmd_record(args: argparse.Namespace, settings: AppSettings) -> int:
    if args.duration <= 0:
        raise ValueError("録音秒数 (--duration) は 1 以上を指定してください")
    resolved = _resolve_live_stream(args.service, args.area, args.station)
    if resolved is None:
        return 1
    stream_url, headers, svc, station_name = resolved
    fmt = OutputFormat(args.format)
    out_path = (
        Path(args.output).expanduser()
        if args.output
        else build_recording_path(settings.save_path, station_name, f"{station_name}_Live", fmt.value)
    )
    recorder = RadioRecorder(ffmpeg_path=settings.ffmpeg_path)
    post_upload, on_recorded = _recording_callbacks(settings, station_name)
    job = recorder.start_recording(
        title=f"{station_name}_Live",
        station_name=station_name,
        service=svc,
        stream_url=stream_url,
        output_path=out_path,
        output_format=fmt,
        headers=headers,
        duration_sec=args.duration,
        on_progress=_print_progress,
        post_upload=post_upload,
        on_recorded=on_recorded,
        auto_rename=not bool(args.output),
    )
    return _wait_recording(recorder, job.job_id)


def _cmd_record_timefree(args: argparse.Namespace, settings: AppSettings) -> int:
    fmt = OutputFormat(args.format)
    ft = datetime.strptime(args.ft, "%Y%m%d%H%M%S")
    to = datetime.strptime(args.to, "%Y%m%d%H%M%S")
    if ft >= to:
        raise ValueError("開始時刻 (--ft) は終了時刻 (--to) より前を指定してください")
    with closing(RadikoClient()) as rclient:
        # 番組全体のプレイリストを先に作り、実時間を待たずに高速取得する
        stream_url, headers = rclient.get_timefree_record_source(args.station, ft, to)

    out_path = (
        Path(args.output).expanduser()
        if args.output
        else build_recording_path(
            settings.save_path, args.station, args.title, fmt.value, timestamp=ft, is_timefree=True
        )
    )
    recorder = RadioRecorder(ffmpeg_path=settings.ffmpeg_path)
    try:
        post_upload, on_recorded = _recording_callbacks(settings, args.station)
        job = recorder.start_recording(
            title=args.title,
            station_name=args.station,
            service=ServiceType.RADIKO,
            stream_url=stream_url,
            output_path=out_path,
            output_format=fmt,
            headers=headers,
            is_timefree=True,
            on_progress=_print_progress,
            post_upload=post_upload,
            on_recorded=on_recorded,
            auto_rename=not bool(args.output),
        )
    except Exception:
        _cleanup_temp_playlist(stream_url)
        raise
    return _wait_recording(recorder, job.job_id)


def _cmd_play(args: argparse.Namespace, settings: AppSettings) -> int:
    resolved = _resolve_live_stream(args.service, args.area, args.station)
    if resolved is None:
        return 1
    stream_url, headers, _svc, station_name = resolved
    player = RadioPlayer(
        backend=settings.player_enum,
        ffplay_path=settings.ffplay_path,
        ffmpeg_path=settings.ffmpeg_path,
        vlc_path=settings.vlc_path,
    )
    used = player.play(stream_url, title=station_name, headers=headers)
    print(f"再生中 ({used.value}): {station_name} (Ctrl+C で停止)")
    try:
        while player.is_playing:
            time.sleep(0.5)
    except KeyboardInterrupt:
        print("\n停止しました")
    finally:
        player.stop()
    return 0


def _cmd_mcp(_args: argparse.Namespace, _settings: AppSettings) -> int:
    from aircheck.mcp_server import AirCheckMCPServer

    AirCheckMCPServer().serve_stdio()
    return 0


_COMMANDS = {
    "stations": _cmd_stations,
    "programs": _cmd_programs,
    "ondemand": _cmd_ondemand,
    "record": _cmd_record,
    "record-timefree": _cmd_record_timefree,
    "play": _cmd_play,
    "mcp": _cmd_mcp,
}


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    setup_logging()
    settings = ConfigStore().load_settings()
    handler = _COMMANDS.get(args.command)
    if handler is None:
        return 0
    try:
        return handler(args, settings)
    except (RadikoError, RadiruError, httpx.HTTPError, ValueError, OSError) as exc:
        logger.error("CLI コマンド %s が失敗しました: %s", args.command, exc)
        print(f"エラー: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        logger.exception("CLI コマンド %s で予期しないエラーが発生しました", args.command)
        print(f"予期しないエラー: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
