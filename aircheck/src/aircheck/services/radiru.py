from __future__ import annotations

import html
import logging
import re
import threading
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import httpx

from aircheck.core.models import (
    AreaInfo,
    OnDemandEpisode,
    OnDemandSeries,
    Program,
    ServiceType,
    Station,
)
from aircheck.core.timeutil import today_jst

logger = logging.getLogger(__name__)

_AA_TS14_RE = re.compile(r"(?<!\d)(20\d{12})(?!\d)")
_JP_ONAIR_RE = re.compile(
    r"(?:(?P<year>20\d{2})[年/\-])?"
    r"(?P<month>\d{1,2})[月/\-](?P<day>\d{1,2})日?"
    r"(?:[^0-9午前午後]*)"
    r"(?:(?P<ampm>午前|午後)\s*)?"
    r"(?:(?P<hour>\d{1,2})[:時](?P<minute>\d{2})(?:[:分](?P<second>\d{2}))?)?"
)


def parse_ondemand_start_time(
    *,
    start_time_raw: str = "",
    aa_contents_id: str = "",
    onair_date: str = "",
    closing_date: str = "",
) -> datetime | None:
    """NHK 聴き逃しエピソードのメタデータから放送開始時刻（JST naive datetime）を抽出する。"""
    raw = (start_time_raw or "").strip()
    if raw:
        try:
            return datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            pass

    m14 = _AA_TS14_RE.search(aa_contents_id or "")
    if m14:
        try:
            return datetime.strptime(m14.group(1), "%Y%m%d%H%M%S")
        except ValueError:
            pass

    text = (onair_date or "").strip()
    if not text:
        return None
    m = _JP_ONAIR_RE.search(text)
    if not m:
        return None

    year_s = m.group("year")
    if year_s:
        year = int(year_s)
    else:
        year_match = re.search(r"(20\d{2})", closing_date or "")
        year = int(year_match.group(1)) if year_match else today_jst().year

    month = int(m.group("month"))
    day = int(m.group("day"))
    hour = int(m.group("hour")) if m.group("hour") else 0
    minute = int(m.group("minute")) if m.group("minute") else 0
    second = int(m.group("second")) if m.group("second") else 0
    ampm = m.group("ampm")
    if ampm == "午後" and hour < 12:
        hour += 12
    elif ampm == "午前" and hour == 12:
        hour = 0

    try:
        return datetime(year, month, day, hour, minute, second)
    except ValueError:
        return None

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

CONFIG_WEB_URL = "https://www.nhk.or.jp/radio/config/config_web.xml"
ONDEMAND_NEW_ARRIVALS_URL = "https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/corners/new_arrivals"
ONDEMAND_GOGAKU_URL = "https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series?genre=language"
ONDEMAND_SERIES_URL = "https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series"
NHK_BRAND_LOGO = "https://www.nhk.or.jp/radio/img/brand_2026.png"
NHK_GOGAKU_LOGO = "https://www.nhk.jp/assets/ogp/gogaku.jpg"
# NHK 公式のチャンネルロゴ（らじる★らじる 2026 公式バッジ）
NHK_CHANNEL_LOGOS = {
    "r1": "https://www.nhk.or.jp/radio/assets/img/badge_2026am.svg",
    "fm": "https://www.nhk.or.jp/radio/assets/img/badge_2026fm.svg",
}
# 番組表 API（r8）。config_web.xml の url_program_day が無い場合の既定値
PROGRAM_DAY_URL_TEMPLATE = "https://api.nhk.jp/r8/pg/date/{service}/{area}/[YYYY-MM-DD].json"
# アプリのチャンネルキー → r8 API のサービス ID（FM は r3）
R8_SERVICE_IDS = {"r1": "r1", "fm": "r3"}

DEFAULT_RADIRU_AREAS: list[tuple[str, str, str]] = [
    ("sapporo", "札幌", "010"),
    ("sendai", "仙台", "040"),
    ("tokyo", "東京", "130"),
    ("nagoya", "名古屋", "230"),
    ("osaka", "大阪", "270"),
    ("hiroshima", "広島", "340"),
    ("matsuyama", "松山", "380"),
    ("fukuoka", "福岡", "400"),
]


@dataclass(slots=True)
class RadiruAreaConfig:
    area_id: str
    area_name: str
    area_key: str
    r1_hls: str
    fm_hls: str


class RadiruError(RuntimeError):
    """Raised when NHK Radiru API requests fail."""


CONFIG_CACHE_TTL_SEC = 1800.0


class RadiruClient:
    """Client for NHK Radiru (live, schedule, and on-demand / gogaku)."""

    def __init__(self, client: httpx.Client | None = None, timeout: float = 15.0) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        self._lock = threading.Lock()
        self._areas_cache: dict[str, RadiruAreaConfig] = {}
        self._areas_cached_at: float = 0.0
        self._schedule_url_template: str = ""

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch_config(self, force: bool = False) -> dict[str, RadiruAreaConfig]:
        """Fetch and parse NHK config_web.xml for stream URLs and API endpoints."""
        now = time.monotonic()
        with self._lock:
            if (
                self._areas_cache
                and not force
                and (now - self._areas_cached_at) < CONFIG_CACHE_TTL_SEC
            ):
                return dict(self._areas_cache)

        resp = self._client.get(CONFIG_WEB_URL)
        resp.raise_for_status()
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise RadiruError(f"NHK 設定 XML の解析に失敗しました: {exc}") from exc

        # Capture dynamic program list URL template if provided
        # url_program_noa は「現在放送中」用で日付指定できないため使わない
        prog_url = root.findtext(".//url_program_day") or ""
        schedule_template = ""
        if prog_url:
            if prog_url.startswith("//"):
                prog_url = "https:" + prog_url
            schedule_template = prog_url.strip()

        areas: dict[str, RadiruAreaConfig] = {}
        for data_elem in root.findall(".//stream_url/data"):
            area_id = (data_elem.findtext("area") or "").strip().lower()
            area_name = (data_elem.findtext("areajp") or area_id).strip()
            area_key = (data_elem.findtext("areakey") or "").strip()
            r1_hls = (data_elem.findtext("r1hls") or "").strip()
            # r2hls は公式 XML に残っているが NHK ラジオ第 2 は 2026-03 に放送終了し
            # 配信ホストも名前解決できないため読み込まない
            fm_hls = (data_elem.findtext("fmhls") or "").strip()
            if area_id:
                areas[area_id] = RadiruAreaConfig(
                    area_id=area_id,
                    area_name=area_name,
                    area_key=area_key,
                    r1_hls=r1_hls,
                    fm_hls=fm_hls,
                )

        with self._lock:
            self._areas_cache = areas
            self._areas_cached_at = time.monotonic()
            if schedule_template:
                self._schedule_url_template = schedule_template
        return dict(areas)

    def list_areas(self, include_all: bool = False) -> list[AreaInfo]:
        areas: list[AreaInfo] = []
        if include_all:
            areas.append(AreaInfo(area_id="all", name="すべて", service=ServiceType.RADIRU))
        try:
            cfg = self.fetch_config()
            if cfg:
                areas.extend(
                    AreaInfo(
                        area_id=a.area_id,
                        name=a.area_name,
                        service=ServiceType.RADIRU,
                        area_key=a.area_key,
                    )
                    for a in cfg.values()
                )
                return areas
        except Exception as exc:
            logger.warning("らじる★らじる設定の取得に失敗したため既定エリア一覧を使います: %s", exc)
        areas.extend(
            AreaInfo(area_id=aid, name=name, service=ServiceType.RADIRU, area_key=akey)
            for aid, name, akey in DEFAULT_RADIRU_AREAS
        )
        return areas

    @staticmethod
    def _stations_for_area(
        area: RadiruAreaConfig,
        *,
        station_id_prefix: str | None = None,
        compact_name: bool = False,
        areafree: bool = True,
    ) -> list[Station]:
        prefix = station_id_prefix or area.area_id
        r1_label = f"NHKラジオ第１({area.area_name})" if compact_name else f"NHKラジオ第1 ({area.area_name})"
        fm_label = f"NHK-FM({area.area_name})" if compact_name else f"NHK-FM ({area.area_name})"
        channel_defs = (
            ("r1", f"{prefix}_r1", r1_label, area.r1_hls),
            ("fm", f"{prefix}_fm", fm_label, area.fm_hls),
        )
        return [
            Station(
                station_id=sid,
                name=name,
                service=ServiceType.RADIRU,
                area_id=area.area_id,
                logo_url=NHK_CHANNEL_LOGOS.get(ch_key, NHK_BRAND_LOGO),
                stream_url=hls_url,
                areafree=areafree,
                timefree=False,
                channel_key=ch_key,
            )
            for ch_key, sid, name, hls_url in channel_defs
            if hls_url
        ]

    def get_stations(self, area_id: str) -> list[Station]:
        cfg = self.fetch_config()
        if area_id.lower() == "all":
            all_stations: list[Station] = []
            for a in cfg.values():
                all_stations.extend(self._stations_for_area(a, compact_name=True, areafree=False))
            return all_stations

        area = cfg.get(area_id.lower())
        if not area:
            raise RadiruError(f"Unknown Radiru area: {area_id}")

        return self._stations_for_area(area, station_id_prefix=area_id, compact_name=False, areafree=True)

    def get_programs_by_date(
        self,
        area_id: str,
        channel_key: str,
        target_date: date,
    ) -> list[Program]:
        """NHK 番組表 API（r8）から 1 日分の番組表を取得する。

        Args:
            area_id: らじるのエリア ID（例: tokyo）。
            channel_key: チャンネル（r1 / fm）。
            target_date: 取得する日付。

        Returns:
            開始時刻順の番組リスト。エリア不明やデータ形式不正の場合は空リスト。
        """
        cfg = self.fetch_config()
        area = cfg.get(area_id.lower())
        if not area:
            return []

        ch_key = channel_key.strip().lower()
        nhk_service = R8_SERVICE_IDS.get(ch_key)
        if not nhk_service:
            raise ValueError(f"不正な NHK チャンネルキーです: {channel_key!r}")
        date_str = target_date.strftime("%Y-%m-%d")
        template = self._schedule_url_template or PROGRAM_DAY_URL_TEMPLATE
        url = template.replace("{area}", area.area_key).replace("{service}", nhk_service)
        # 公式設定の日付プレースホルダは [YYYY-MM-DD]（旧形式の {YYYY-MM-DD} にも対応）
        url = url.replace("[YYYY-MM-DD]", date_str).replace("{YYYY-MM-DD}", date_str)

        resp = self._client.get(url)
        resp.raise_for_status()
        try:
            body = resp.json()
        except ValueError as exc:
            raise RadiruError(f"NHK 番組表 JSON の解析に失敗しました: {exc}") from exc
        if not isinstance(body, dict):
            return []
        service_root = body.get(nhk_service)
        if not isinstance(service_root, dict):
            return []
        items = service_root.get("publication", [])
        if not isinstance(items, list):
            return []

        station_id = f"{area.area_id}_{channel_key.lower()}"
        station_name = {
            "r1": f"NHKラジオ第1 ({area.area_name})",
            "fm": f"NHK-FM ({area.area_name})",
        }.get(channel_key.lower(), station_id)

        programs: list[Program] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                start_dt = datetime.fromisoformat(item.get("startDate", "")).replace(tzinfo=None)
                end_dt = datetime.fromisoformat(item.get("endDate", "")).replace(tzinfo=None)
            except ValueError:
                continue
            detailed = item.get("detailedDescription") or {}
            episode = ((item.get("about") or {}).get("identifierGroup") or {}).get("radioEpisodeName", "")
            acts = (item.get("misc") or {}).get("actList") or []
            performer = "、".join(
                str(a.get("name", "")).strip() for a in acts if isinstance(a, dict) and a.get("name")
            )
            programs.append(
                Program(
                    station_id=station_id,
                    station_name=station_name,
                    service=ServiceType.RADIRU,
                    title=html.unescape(str(item.get("name", "")).strip()),
                    sub_title=html.unescape(str(episode).strip()),
                    description=html.unescape(
                        str(detailed.get("epg200") or item.get("description", "")).strip()
                    ),
                    performer=html.unescape(performer),
                    start_time=start_dt,
                    end_time=end_dt,
                    can_timefree=False,
                )
            )
        programs.sort(key=lambda p: p.start_time)
        return programs

    def get_ondemand_series(self, gogaku: bool = False) -> list[OnDemandSeries]:
        """Fetch NHK Radiru On-Demand (聞き逃し) or Gogaku (語学) series list."""
        url = ONDEMAND_GOGAKU_URL if gogaku else ONDEMAND_NEW_ARRIVALS_URL
        resp = self._client.get(url)
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError as exc:
            raise RadiruError(f"NHK 聴き逃し一覧 JSON の解析に失敗しました: {exc}") from exc
        if not isinstance(payload, dict):
            return []

        raw_items = payload.get("corners") or payload.get("data_list") or payload.get("series") or []
        series_list: list[OnDemandSeries] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            site_id = str(item.get("series_site_id") or item.get("site_id") or "").strip()
            corner_id = str(item.get("corner_site_id") or "").strip()
            title = html.unescape(str(item.get("title") or "").strip())
            if not site_id or not title:
                continue
            series_list.append(
                OnDemandSeries(
                    site_id=site_id,
                    corner_site_id=corner_id,
                    title=title,
                    corner_name=html.unescape(str(item.get("corner_name") or "").strip()),
                    thumbnail_url=str(item.get("thumbnail_url") or ""),
                    onair_date=str(item.get("onair_date") or ""),
                    is_gogaku=gogaku,
                )
            )
        return series_list

    def get_ondemand_episodes(self, site_id: str, corner_site_id: str = "") -> list[OnDemandEpisode]:
        """Fetch episodes for a given NHK Radiru On-Demand series."""
        params: dict[str, str] = {"site_id": site_id}
        if corner_site_id:
            params["corner_site_id"] = corner_site_id

        resp = self._client.get(ONDEMAND_SERIES_URL, params=params)
        resp.raise_for_status()
        try:
            payload = resp.json()
        except ValueError as exc:
            raise RadiruError(f"NHK 聴き逃しエピソード JSON の解析に失敗しました: {exc}") from exc
        if not isinstance(payload, dict):
            return []

        series_title = html.unescape(str(payload.get("title") or "").strip())
        raw_episodes = payload.get("episodes") or []
        episodes: list[OnDemandEpisode] = []
        for ep in raw_episodes:
            if not isinstance(ep, dict):
                continue
            stream_url = str(ep.get("stream_url") or "").strip()
            if not stream_url:
                continue
            ep_title = html.unescape(str(ep.get("program_title") or ep.get("title") or "").strip())
            onair_str = str(ep.get("onair_date") or "")
            closing_str = str(ep.get("closed_at") or ep.get("closing_date") or "")
            start_dt = parse_ondemand_start_time(
                start_time_raw=str(ep.get("start_time") or ""),
                aa_contents_id=str(ep.get("aa_contents_id") or ""),
                onair_date=onair_str,
                closing_date=closing_str,
            )
            try:
                dur_sec = max(0, int(float(ep.get("duration") or 0)))
            except (TypeError, ValueError):
                dur_sec = 0
            episodes.append(
                OnDemandEpisode(
                    series_title=series_title,
                    episode_title=ep_title or series_title,
                    stream_url=stream_url,
                    onair_date=onair_str,
                    closing_date=closing_str,
                    duration_sec=dur_sec,
                    start_time=start_dt,
                )
            )
        return episodes

    @staticmethod
    def available_dates() -> list[date]:
        today = today_jst()
        return [today + timedelta(days=i) for i in range(-1, 7)]
