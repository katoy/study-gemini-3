from __future__ import annotations

import html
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

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

CONFIG_WEB_URL = "https://www.nhk.or.jp/radio/config/config_web.xml"
ONDEMAND_NEW_ARRIVALS_URL = "https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/corners/new_arrivals"
ONDEMAND_GOGAKU_URL = "https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series?genre=language"
ONDEMAND_SERIES_URL = "https://www.nhk.or.jp/radio-api/app/v1/web/ondemand/series"
NHK_BRAND_LOGO = "https://www.nhk.or.jp/radio/img/brand.png"
# NHK 公式のチャンネルロゴ（番組表 API r8 の publishedOn.logo.small。2026-11 確認）
NHK_CHANNEL_LOGOS = {
    "r1": "https://img.nhk.jp/common/broadcastservice/bs/r1/am-logo_200x200.png",
    "fm": "https://img.nhk.jp/common/broadcastservice/bs/r3/r3-logo_200x200.png",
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


class RadiruClient:
    """Client for NHK Radiru (live, schedule, and on-demand / gogaku)."""

    def __init__(self, client: httpx.Client | None = None, timeout: float = 15.0) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        self._areas_cache: dict[str, RadiruAreaConfig] = {}
        self._schedule_url_template: str = ""

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def fetch_config(self, force: bool = False) -> dict[str, RadiruAreaConfig]:
        """Fetch and parse NHK config_web.xml for stream URLs and API endpoints."""
        if self._areas_cache and not force:
            return self._areas_cache

        resp = self._client.get(CONFIG_WEB_URL)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)

        # Capture dynamic program list URL template if provided
        # url_program_noa は「現在放送中」用で日付指定できないため使わない
        prog_url = root.findtext(".//url_program_day") or ""
        if prog_url:
            if prog_url.startswith("//"):
                prog_url = "https:" + prog_url
            self._schedule_url_template = prog_url.strip()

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

        self._areas_cache = areas
        return areas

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
        except Exception:
            pass
        areas.extend(
            AreaInfo(area_id=aid, name=name, service=ServiceType.RADIRU, area_key=akey)
            for aid, name, akey in DEFAULT_RADIRU_AREAS
        )
        return areas

    def get_stations(self, area_id: str) -> list[Station]:
        cfg = self.fetch_config()
        if area_id.lower() == "all":
            all_stations: list[Station] = []
            for a in cfg.values():
                if a.r1_hls:
                    all_stations.append(
                        Station(
                            station_id=f"{a.area_id}_r1",
                            name=f"NHKラジオ第１({a.area_name})",
                            service=ServiceType.RADIRU,
                            area_id=a.area_id,
                            logo_url=NHK_CHANNEL_LOGOS["r1"],
                            stream_url=a.r1_hls,
                            channel_key="r1",
                        )
                    )
                if a.fm_hls:
                    all_stations.append(
                        Station(
                            station_id=f"{a.area_id}_fm",
                            name=f"NHK-FM({a.area_name})",
                            service=ServiceType.RADIRU,
                            area_id=a.area_id,
                            logo_url=NHK_CHANNEL_LOGOS["fm"],
                            stream_url=a.fm_hls,
                            channel_key="fm",
                        )
                    )
            return all_stations

        area = cfg.get(area_id.lower())
        if not area:
            raise RadiruError(f"Unknown Radiru area: {area_id}")

        stations: list[Station] = []
        channel_defs = [
            ("r1", f"{area_id}_r1", f"NHKラジオ第1 ({area.area_name})", area.r1_hls),
            ("fm", f"{area_id}_fm", f"NHK-FM ({area.area_name})", area.fm_hls),
        ]
        for ch_key, sid, name, hls_url in channel_defs:
            if not hls_url:
                continue
            stations.append(
                Station(
                    station_id=sid,
                    name=name,
                    service=ServiceType.RADIRU,
                    area_id=area.area_id,
                    logo_url=NHK_CHANNEL_LOGOS.get(ch_key, NHK_BRAND_LOGO),
                    stream_url=hls_url,
                    areafree=True,
                    timefree=False,
                    channel_key=ch_key,
                )
            )
        return stations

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

        nhk_service = R8_SERVICE_IDS.get(channel_key.lower(), channel_key.lower())
        date_str = target_date.strftime("%Y-%m-%d")
        template = self._schedule_url_template or PROGRAM_DAY_URL_TEMPLATE
        url = template.replace("{area}", area.area_key).replace("{service}", nhk_service)
        # 公式設定の日付プレースホルダは [YYYY-MM-DD]（旧形式の {YYYY-MM-DD} にも対応）
        url = url.replace("[YYYY-MM-DD]", date_str).replace("{YYYY-MM-DD}", date_str)

        resp = self._client.get(url)
        resp.raise_for_status()
        service_root = resp.json().get(nhk_service)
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
        payload = resp.json()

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
        payload = resp.json()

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
            episodes.append(
                OnDemandEpisode(
                    series_title=series_title,
                    episode_title=ep_title or series_title,
                    stream_url=stream_url,
                    onair_date=str(ep.get("onair_date") or ""),
                    closing_date=str(ep.get("closed_at") or ep.get("closing_date") or ""),
                    duration_sec=int(ep.get("duration") or 0),
                )
            )
        return episodes

    @staticmethod
    def available_dates() -> list[date]:
        today = today_jst()
        return [today + timedelta(days=i) for i in range(-1, 7)]
