"""AirCheck 用 MCP (Model Context Protocol) サーバー（JSON-RPC 2.0 over stdio）。

Claude Desktop / Claude Code / Cursor などの AI クライアントから
radiko・NHK らじる★らじるの番組検索、お気に入り参照、再生、高速録音を実行できる。
"""

from __future__ import annotations

import json
import logging
import sys
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any, TextIO

from aircheck import APP_DISPLAY_NAME, __version__
from aircheck.core.config import ConfigStore
from aircheck.core.filename import build_recording_path
from aircheck.core.logging_setup import setup_logging
from aircheck.core.models import OutputFormat, RecordingJob, SaveTarget, ServiceType
from aircheck.core.netutil import validate_public_http_url
from aircheck.core.timeutil import today_jst
from aircheck.media.player import RadioPlayer
from aircheck.media.recorder import RadioRecorder, _cleanup_temp_playlist
from aircheck.services.radiko import MAX_TIMEFREE_DURATION_SEC, RadikoClient
from aircheck.services.radiru import RadiruClient, parse_ondemand_start_time
from aircheck.services.recording_output import postprocess_recording, require_recording_destination

logger = logging.getLogger(__name__)

MCP_PROTOCOL_VERSION = "2024-11-05"
MAX_DURATION_SEC = 86_400

ToolHandler = Callable[[dict[str, Any]], Any]


def _job_to_dict(job: RecordingJob) -> dict[str, Any]:
    return {
        "job_id": job.job_id,
        "title": job.title,
        "station_name": job.station_name,
        "service": job.service.value,
        "output_path": str(job.output_path),
        "output_format": job.output_format.value,
        "is_timefree": job.is_timefree,
        "status": job.status.value,
        "progress": {
            "time": job.progress.time,
            "size": job.progress.size,
            "bitrate": job.progress.bitrate,
            "speed": job.progress.speed,
            "error_message": job.progress.error_message,
        }
        if job.progress is not None
        else None,
    }


def _tool_definitions() -> list[dict[str, Any]]:
    return [
        {
            "name": "list_areas",
            "description": "radiko または NHK らじる★らじるのエリア一覧を取得します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "enum": ["radiko", "radiru"], "default": "radiko"},
                    "include_all": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "list_stations",
            "description": "指定エリアの放送局一覧を取得します。radiko で area を省略すると現在地エリアを自動判定します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "enum": ["radiko", "radiru"], "default": "radiko"},
                    "area": {"type": "string", "default": "", "description": "エリア ID (例: JP13 / all / tokyo)"},
                },
            },
        },
        {
            "name": "get_programs",
            "description": "指定局・日付の番組表を取得します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "enum": ["radiko", "radiru"], "default": "radiko"},
                    "station": {"type": "string", "description": "放送局 ID (例: TBS / r1 / fm)"},
                    "area": {"type": "string", "default": ""},
                    "date": {"type": "string", "default": "", "description": "YYYYMMDD (省略時は本日 JST)"},
                },
                "required": ["station"],
            },
        },
        {
            "name": "list_ondemand_series",
            "description": "NHK らじる★らじる 聴き逃し / 語学の番組シリーズ一覧を取得します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "gogaku": {"type": "boolean", "default": False},
                },
            },
        },
        {
            "name": "list_ondemand_episodes",
            "description": "NHK 聴き逃し / 語学シリーズのエピソード一覧を取得します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "site_id": {"type": "string"},
                    "corner_site_id": {"type": "string", "default": ""},
                },
                "required": ["site_id"],
            },
        },
        {
            "name": "list_favorites",
            "description": "マイラジオ（お気に入り登録済みの放送局）一覧を取得します。",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "record_live",
            "description": "ライブ放送の録音を開始します（無劣化 M4A または最高品質 MP3）。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "enum": ["radiko", "radiru"], "default": "radiko"},
                    "station": {"type": "string", "description": "放送局 ID (例: TBS / r1 / fm)"},
                    "area": {"type": "string", "default": "tokyo"},
                    "duration_sec": {"type": "integer", "default": 60, "minimum": 1, "maximum": MAX_DURATION_SEC},
                    "format": {"type": "string", "enum": ["m4a", "mp3"], "default": "m4a"},
                    "output_path": {"type": "string", "default": ""},
                },
                "required": ["station"],
            },
        },
        {
            "name": "record_timefree",
            "description": "radiko タイムフリー番組を並列プリフェッチで高速・無劣化録音します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "station": {"type": "string", "description": "放送局 ID (例: TBS)"},
                    "ft": {"type": "string", "description": "開始時刻 YYYYMMDDHHMMSS"},
                    "to": {"type": "string", "description": "終了時刻 YYYYMMDDHHMMSS"},
                    "title": {"type": "string", "default": "TimeFree"},
                    "format": {"type": "string", "enum": ["m4a", "mp3"], "default": "m4a"},
                    "output_path": {"type": "string", "default": ""},
                },
                "required": ["station", "ft", "to"],
            },
        },
        {
            "name": "record_ondemand",
            "description": "NHK 聴き逃し / 語学エピソードを並列プリフェッチで高速・無劣化録音します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "stream_url": {"type": "string", "description": "list_ondemand_episodes で取得したエピソードの HLS URL"},
                    "title": {"type": "string"},
                    "series_title": {"type": "string", "default": "NHK聞き逃し"},
                    "format": {"type": "string", "enum": ["m4a", "mp3"], "default": "m4a"},
                    "output_path": {"type": "string", "default": ""},
                    "duration_sec": {"type": "integer", "default": 0, "minimum": 0, "maximum": MAX_DURATION_SEC},
                },
                "required": ["stream_url", "title"],
            },
        },
        {
            "name": "list_recordings",
            "description": "現在の MCP セッションで管理している録音ジョブの一覧と進捗を返します。",
            "inputSchema": {"type": "object", "properties": {}},
        },
        {
            "name": "stop_recording",
            "description": "指定した job_id の録音を停止します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "job_id": {"type": "string"},
                },
                "required": ["job_id"],
            },
        },
        {
            "name": "play_live",
            "description": "ライブ放送を外部プレイヤー（VLC / IINA / mpv / ffplay）で再生します。",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "service": {"type": "string", "enum": ["radiko", "radiru"], "default": "radiko"},
                    "station": {"type": "string"},
                    "area": {"type": "string", "default": "tokyo"},
                },
                "required": ["station"],
            },
        },
        {
            "name": "stop_playback",
            "description": "再生中のプレイヤーを停止します。",
            "inputSchema": {"type": "object", "properties": {}},
        },
    ]


class AirCheckMCPServer:
    """AirCheck の機能を MCP (JSON-RPC 2.0 over stdio) として公開するサーバー。"""

    def __init__(
        self,
        *,
        store: ConfigStore | None = None,
        radiko: RadikoClient | None = None,
        radiru: RadiruClient | None = None,
        recorder: RadioRecorder | None = None,
        player: RadioPlayer | None = None,
    ) -> None:
        self.store = store or ConfigStore()
        self.settings = self.store.load_settings()
        self.radiko = radiko or RadikoClient()
        self.radiru = radiru or RadiruClient()
        self.recorder = recorder or RadioRecorder(ffmpeg_path=self.settings.ffmpeg_path)
        self.player = player or RadioPlayer.from_settings(self.settings)
        self._approved_ondemand_urls: set[str] = set()
        self._tools: dict[str, ToolHandler] = {
            "list_areas": self._tool_list_areas,
            "list_stations": self._tool_list_stations,
            "get_programs": self._tool_get_programs,
            "list_ondemand_series": self._tool_list_ondemand_series,
            "list_ondemand_episodes": self._tool_list_ondemand_episodes,
            "list_favorites": self._tool_list_favorites,
            "record_live": self._tool_record_live,
            "record_timefree": self._tool_record_timefree,
            "record_ondemand": self._tool_record_ondemand,
            "list_recordings": self._tool_list_recordings,
            "stop_recording": self._tool_stop_recording,
            "play_live": self._tool_play_live,
            "stop_playback": self._tool_stop_playback,
        }

    def close(self) -> None:
        self.player.stop()
        self.recorder.stop_all()
        self.radiko.close()
        self.radiru.close()

    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any] | None:
        """1 件の JSON-RPC 2.0 メッセージを処理して応答辞書を返す（通知なら None）。"""
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}

        # 通知（id なし）には応答を返さない
        if req_id is None:
            return None

        if method == "initialize":
            client_ver = params.get("protocolVersion") if isinstance(params, dict) else None
            version = str(client_ver) if client_ver else MCP_PROTOCOL_VERSION
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": APP_DISPLAY_NAME.lower(), "version": __version__},
                },
            }

        if method == "ping":
            return {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if method == "tools/list":
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": _tool_definitions()}}

        if method == "tools/call":
            return self._handle_tool_call(req_id, params)

        return self._error_response(req_id, -32601, f"Method not found: {method!r}")

    def _handle_tool_call(self, req_id: Any, params: Any) -> dict[str, Any]:
        if not isinstance(params, dict):
            return self._error_response(req_id, -32602, "params must be an object")
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not isinstance(name, str) or name not in self._tools:
            return self._error_response(req_id, -32602, f"Unknown tool: {name!r}")
        if not isinstance(arguments, dict):
            return self._error_response(req_id, -32602, "arguments must be an object")
        try:
            result = self._tools[name](arguments)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                },
            }
        except Exception as exc:
            logger.exception("MCP ツール %s の実行に失敗しました", name)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"エラー: {exc}"}],
                    "isError": True,
                },
            }

    @staticmethod
    def _error_response(req_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    @staticmethod
    def _write_json(out_stream: TextIO, payload: dict[str, Any]) -> None:
        out_stream.write(json.dumps(payload, ensure_ascii=False) + "\n")
        out_stream.flush()

    @staticmethod
    def _require_str(args: dict[str, Any], key: str) -> str:
        val = str(args.get(key, "")).strip()
        if not val:
            raise ValueError(f"{key} を指定してください")
        return val

    def _resolve_output_path(
        self,
        args: dict[str, Any],
        *,
        station_name: str,
        title: str,
        fmt: OutputFormat,
        timestamp: datetime | None = None,
        is_timefree: bool = False,
    ) -> Path:
        out_raw = str(args.get("output_path", "")).strip()
        if out_raw:
            base_dir = self.settings.save_path.resolve()
            candidate = Path(out_raw).expanduser()
            resolved = candidate.resolve() if candidate.is_absolute() else (base_dir / candidate).resolve()
            if not resolved.is_relative_to(base_dir):
                raise ValueError(
                    f"output_path は保存先フォルダ ({base_dir}) 配下のみ指定できます: {out_raw}"
                )
            if resolved.name.startswith("-"):
                raise ValueError(f"不正な出力ファイル名です: {resolved.name!r}")
            return resolved
        return build_recording_path(
            self.settings.save_path,
            station_name,
            title,
            fmt.value,
            timestamp=timestamp,
            is_timefree=is_timefree,
        )

    @staticmethod
    def _reject_wait(args: dict[str, Any]) -> None:
        if args.get("wait"):
            raise ValueError("wait=true は使用できません。job_id を受け取り、list_recordings で進捗を確認してください")

    def _recording_callbacks(
        self, station_name: str
    ) -> tuple[Callable[[Path], None] | None, Callable[[Path], None] | None]:
        require_recording_destination(self.settings, self.store)

        def _finish(path: Path) -> None:
            postprocess_recording(
                path, station_name=station_name, settings=self.settings, store=self.store
            )

        if self.settings.save_target_enum == SaveTarget.GDRIVE:
            return _finish, None
        return None, _finish

    def serve_stdio(self, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        """stdio 上で newline-delimited JSON-RPC 2.0 ループを実行する。"""
        in_stream = stdin or sys.stdin
        out_stream = stdout or sys.stdout
        try:
            for raw_line in in_stream:
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError as exc:
                    self._write_json(out_stream, self._error_response(None, -32700, f"Parse error: {exc}"))
                    continue
                if not isinstance(msg, dict):
                    self._write_json(out_stream, self._error_response(None, -32600, "Invalid Request"))
                    continue
                reply = self.handle_message(msg)
                if reply is not None:
                    self._write_json(out_stream, reply)
        finally:
            self.close()

    def _resolve_live(self, service: str, area: str, station: str) -> tuple[str, dict[str, str], ServiceType, str]:
        if service == "radiko":
            url, headers = self.radiko.get_live_stream(station)
            return url, headers, ServiceType.RADIKO, station
        if service == "radiru":
            stations = self.radiru.get_stations(area or "tokyo")
            matched = [s for s in stations if s.channel_key == station or s.station_id == station]
            if not matched:
                raise ValueError(f"放送局が見つかりません: {station}")
            return matched[0].stream_url, {}, ServiceType.RADIRU, matched[0].name
        raise ValueError(f"不正なサービスです: {service}")

    def _tool_list_areas(self, args: dict[str, Any]) -> list[dict[str, str]]:
        service = str(args.get("service", "radiko"))
        include_all = bool(args.get("include_all", False))
        if service == "radiko":
            areas = self.radiko.list_areas(include_all=include_all)
        elif service == "radiru":
            areas = self.radiru.list_areas(include_all=include_all)
        else:
            raise ValueError(f"不正なサービスです: {service}")
        return [{"area_id": a.area_id, "name": a.name, "service": a.service.value} for a in areas]

    def _tool_list_stations(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        service = str(args.get("service", "radiko"))
        area = str(args.get("area", ""))
        if service == "radiko":
            area_id = area or self.radiko.detect_area()
            stations = self.radiko.get_stations(area_id)
        elif service == "radiru":
            stations = self.radiru.get_stations(area or "tokyo")
        else:
            raise ValueError(f"不正なサービスです: {service}")
        return [
            {
                "station_id": s.station_id,
                "name": s.name,
                "service": s.service.value,
                "area_id": s.area_id,
                "channel_key": s.channel_key,
                "timefree": s.timefree,
                "areafree": s.areafree,
            }
            for s in stations
        ]

    def _tool_get_programs(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        service = str(args.get("service", "radiko"))
        station = self._require_str(args, "station")
        area = str(args.get("area", ""))
        date_str = str(args.get("date", "")).strip()
        target_date = datetime.strptime(date_str, "%Y%m%d").date() if date_str else today_jst()

        if service == "radiko":
            area_id = area or self.radiko.detect_area()
            programs = self.radiko.get_programs_by_date(area_id, target_date, station_id=station)
        elif service == "radiru":
            programs = self.radiru.get_programs_by_date(area or "tokyo", station, target_date)
        else:
            raise ValueError(f"不正なサービスです: {service}")

        return [
            {
                "station_id": p.station_id,
                "station_name": p.station_name,
                "title": p.title,
                "sub_title": p.sub_title,
                "performer": p.performer,
                "description": p.description,
                "start_time": p.start_time.strftime("%Y%m%d%H%M%S"),
                "end_time": p.end_time.strftime("%Y%m%d%H%M%S"),
                "is_on_air": p.is_on_air,
                "is_past": p.is_past,
                "can_timefree": p.can_timefree,
            }
            for p in programs
        ]

    def _tool_list_ondemand_series(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        gogaku = bool(args.get("gogaku", False))
        series_list = self.radiru.get_ondemand_series(gogaku=gogaku)
        return [
            {
                "site_id": s.site_id,
                "corner_site_id": s.corner_site_id,
                "title": s.display_title,
                "onair_date": s.onair_date,
                "is_gogaku": s.is_gogaku,
            }
            for s in series_list
        ]

    def _tool_list_ondemand_episodes(self, args: dict[str, Any]) -> list[dict[str, Any]]:
        site_id = self._require_str(args, "site_id")
        corner_id = str(args.get("corner_site_id", ""))
        episodes = self.radiru.get_ondemand_episodes(site_id, corner_id)
        valid_episodes = []
        for ep in episodes:
            try:
                validate_public_http_url(ep.stream_url, allow_http=False)
            except ValueError:
                logger.warning("安全でない聴き逃し URL を一覧から除外しました: %s", ep.stream_url)
                continue
            valid_episodes.append(ep)
            self._approved_ondemand_urls.add(ep.stream_url)
        if len(self._approved_ondemand_urls) > 2048:
            self._approved_ondemand_urls = {ep.stream_url for ep in valid_episodes}
        return [
            {
                "series_title": ep.series_title,
                "episode_title": ep.episode_title,
                "stream_url": ep.stream_url,
                "onair_date": ep.onair_date,
                "closing_date": ep.closing_date,
                "duration_sec": ep.duration_sec,
            }
            for ep in valid_episodes
        ]

    def _tool_list_favorites(self, _args: dict[str, Any]) -> list[dict[str, Any]]:
        return [st.to_dict() for st in self.store.load_favorites()]

    def _tool_record_live(self, args: dict[str, Any]) -> dict[str, Any]:
        self._reject_wait(args)
        service = str(args.get("service", "radiko"))
        station = self._require_str(args, "station")
        area = str(args.get("area", "tokyo"))
        duration = int(args.get("duration_sec", 60))
        if duration < 1 or duration > MAX_DURATION_SEC:
            raise ValueError(f"duration_sec は 1〜{MAX_DURATION_SEC} の範囲で指定してください")
        fmt = OutputFormat(str(args.get("format", "m4a")))
        stream_url, headers, svc, station_name = self._resolve_live(service, area, station)
        out_path = self._resolve_output_path(
            args, station_name=station_name, title=f"{station_name}_Live", fmt=fmt
        )
        post_upload, on_recorded = self._recording_callbacks(station_name)
        job = self.recorder.start_recording(
            title=f"{station_name}_Live",
            station_name=station_name,
            service=svc,
            stream_url=stream_url,
            output_path=out_path,
            output_format=fmt,
            headers=headers,
            duration_sec=duration,
            post_upload=post_upload,
            on_recorded=on_recorded,
            auto_rename=not bool(str(args.get("output_path", "")).strip()),
        )
        return _job_to_dict(job)

    def _tool_record_timefree(self, args: dict[str, Any]) -> dict[str, Any]:
        self._reject_wait(args)
        station = self._require_str(args, "station")
        ft = datetime.strptime(str(args.get("ft", "")), "%Y%m%d%H%M%S")
        to = datetime.strptime(str(args.get("to", "")), "%Y%m%d%H%M%S")
        if ft >= to:
            raise ValueError("ft は to より前の時刻を指定してください")
        if (to - ft).total_seconds() > MAX_TIMEFREE_DURATION_SEC:
            raise ValueError("タイムフリーの指定時間は最大 24 時間までです")
        title = str(args.get("title", "TimeFree")) or "TimeFree"
        fmt = OutputFormat(str(args.get("format", "m4a")))
        out_path = self._resolve_output_path(
            args, station_name=station, title=title, fmt=fmt, timestamp=ft, is_timefree=True
        )
        post_upload, on_recorded = self._recording_callbacks(station)
        stream_url, headers = self.radiko.get_timefree_record_source(station, ft, to)
        try:
            job = self.recorder.start_recording(
                title=title,
                station_name=station,
                service=ServiceType.RADIKO,
                stream_url=stream_url,
                output_path=out_path,
                output_format=fmt,
                headers=headers,
                is_timefree=True,
                post_upload=post_upload,
                on_recorded=on_recorded,
                auto_rename=not bool(str(args.get("output_path", "")).strip()),
            )
        except Exception:
            _cleanup_temp_playlist(stream_url)
            raise
        return _job_to_dict(job)

    def _tool_record_ondemand(self, args: dict[str, Any]) -> dict[str, Any]:
        self._reject_wait(args)
        stream_url = validate_public_http_url(
            str(args.get("stream_url", "")).strip(), allow_http=False
        )
        if stream_url not in self._approved_ondemand_urls:
            raise ValueError("stream_url は先に list_ondemand_episodes で取得した URL を指定してください")
        title = self._require_str(args, "title")
        series_title = str(args.get("series_title", "")).strip()
        station_name = "らじる★らじる 聴き逃しサービス"
        full_title = (
            f"{series_title} {title}"
            if series_title and series_title != "NHK聞き逃し" and series_title not in title
            else title
        )
        fmt = OutputFormat(str(args.get("format", "m4a")))
        duration = int(args.get("duration_sec", 0))
        if duration < 0 or duration > MAX_DURATION_SEC:
            raise ValueError(f"duration_sec は 0〜{MAX_DURATION_SEC} の範囲で指定してください")
        start_dt = parse_ondemand_start_time(
            start_time_raw=str(args.get("start_time", "")),
            onair_date=str(args.get("onair_date", "")),
        )
        out_path = self._resolve_output_path(
            args, station_name=station_name, title=full_title, fmt=fmt, timestamp=start_dt
        )
        post_upload, on_recorded = self._recording_callbacks(station_name)
        job = self.recorder.start_recording(
            title=full_title,
            station_name=station_name,
            service=ServiceType.RADIRU_ONDEMAND,
            stream_url=stream_url,
            output_path=out_path,
            output_format=fmt,
            duration_sec=duration or None,
            post_upload=post_upload,
            on_recorded=on_recorded,
            auto_rename=not bool(str(args.get("output_path", "")).strip()),
        )
        return _job_to_dict(job)

    def _tool_list_recordings(self, _args: dict[str, Any]) -> list[dict[str, Any]]:
        return [_job_to_dict(job) for job in self.recorder.list_jobs()]

    def _tool_stop_recording(self, args: dict[str, Any]) -> dict[str, Any]:
        job_id = self._require_str(args, "job_id")
        self.recorder.stop_recording(job_id)
        job = self.recorder.get_job(job_id)
        return _job_to_dict(job) if job is not None else {"job_id": job_id, "status": "not_found"}

    def _tool_play_live(self, args: dict[str, Any]) -> dict[str, Any]:
        service = str(args.get("service", "radiko"))
        station = self._require_str(args, "station")
        area = str(args.get("area", "tokyo"))
        stream_url, headers, _svc, station_name = self._resolve_live(service, area, station)
        used = self.player.play(stream_url, title=station_name, headers=headers)
        return {"playing": True, "station": station_name, "backend": used.value}

    def _tool_stop_playback(self, _args: dict[str, Any]) -> dict[str, Any]:
        self.player.stop()
        return {"playing": False}


def main() -> int:
    """aircheck-mcp コマンドのエントリポイント。"""
    setup_logging()
    AirCheckMCPServer().serve_stdio()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
