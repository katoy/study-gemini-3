from __future__ import annotations

import base64
import html
import logging
import os
import re
import secrets
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, datetime, timedelta

import httpx

from aircheck.core.models import AreaInfo, Program, ServiceType, Station
from aircheck.core.netutil import (
    compute_retry_delay,
    is_retryable_status,
    same_origin,
    validate_public_http_url,
)
from aircheck.core.timeutil import today_jst

RADIKO_AUTH_KEY = b"bcd151073c03b352e1ef2fd66c32209da9ca0afa"
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

RADIKO_AREAS: list[tuple[str, str]] = [
    ("JP1", "北海道"),
    ("JP2", "青森県"),
    ("JP3", "岩手県"),
    ("JP4", "宮城県"),
    ("JP5", "秋田県"),
    ("JP6", "山形県"),
    ("JP7", "福島県"),
    ("JP8", "茨城県"),
    ("JP9", "栃木県"),
    ("JP10", "群馬県"),
    ("JP11", "埼玉県"),
    ("JP12", "千葉県"),
    ("JP13", "東京都"),
    ("JP14", "神奈川県"),
    ("JP15", "新潟県"),
    ("JP16", "富山県"),
    ("JP17", "石川県"),
    ("JP18", "福井県"),
    ("JP19", "山梨県"),
    ("JP20", "長野県"),
    ("JP21", "岐阜県"),
    ("JP22", "静岡県"),
    ("JP23", "愛知県"),
    ("JP24", "三重県"),
    ("JP25", "滋賀県"),
    ("JP26", "京都府"),
    ("JP27", "大阪府"),
    ("JP28", "兵庫県"),
    ("JP29", "奈良県"),
    ("JP30", "和歌山県"),
    ("JP31", "鳥取県"),
    ("JP32", "島根県"),
    ("JP33", "岡山県"),
    ("JP34", "広島県"),
    ("JP35", "山口県"),
    ("JP36", "徳島県"),
    ("JP37", "香川県"),
    ("JP38", "愛媛県"),
    ("JP39", "高知県"),
    ("JP40", "福岡県"),
    ("JP41", "佐賀県"),
    ("JP42", "長崎県"),
    ("JP43", "熊本県"),
    ("JP44", "大分県"),
    ("JP45", "宮崎県"),
    ("JP46", "鹿児島県"),
    ("JP47", "沖縄県"),
]

_HTML_TAG_RE = re.compile(r"<[^>]+>")

logger = logging.getLogger(__name__)
DEFAULT_AREA_ID = "JP13"
ALL_AREA_ID = "all"
REGION_FULL_URL = "https://radiko.jp/v3/station/region/full.xml"
DEFAULT_TIMEFREE_URL = "https://tf-f-rpaa-radiko.smartstream.ne.jp/tf/playlist.m3u8"
TIMEFREE_CHUNK_SEC = 15
# 録音用プレイリスト作成時に 1 回で取得する区間（サーバーの上限 300 秒）
TIMEFREE_RECORD_CHUNK_SEC = 300
TIMEFREE_PLAYLIST_WORKERS = 4
TIMEFREE_CHUNK_RETRIES = 2
MAX_TIMEFREE_DURATION_SEC = 24 * 3600
API_CACHE_TTL_SEC = 600.0

_STATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
_AREA_ID_RE = re.compile(r"^(all|JP([1-9]|[1-3][0-9]|4[0-7]))$")


def _validate_station_id(station_id: str) -> str:
    val = (station_id or "").strip()
    if not _STATION_ID_RE.fullmatch(val):
        raise ValueError(f"不正な放送局 ID です: {station_id!r}")
    return val


def _validate_area_id(area_id: str) -> str:
    val = (area_id or "").strip()
    if not _AREA_ID_RE.fullmatch(val):
        raise ValueError(f"不正なエリア ID です: {area_id!r}")
    return val


def strip_html(text: str) -> str:
    if not text:
        return ""
    return html.unescape(_HTML_TAG_RE.sub("", text)).strip()


def _parse_station(elem: ET.Element, area_id: str) -> Station | None:
    """station 要素を Station に変換する。ID が空なら None を返す。

    Args:
        elem: radiko の station XML 要素。
        area_id: 局に設定するエリア ID。

    Returns:
        変換した Station、または ID が空の場合は None。
    """
    sid = (elem.findtext("id") or "").strip()
    if not sid:
        return None
    name = html.unescape((elem.findtext("name") or "").strip())
    logo_url = ""
    for logo in elem.findall("logo"):
        if logo.attrib.get("width") == "224":
            logo_url = (logo.text or "").strip()
            break
    if not logo_url:
        first_logo = elem.find("logo")
        if first_logo is not None and first_logo.text:
            logo_url = first_logo.text.strip()
    return Station(
        station_id=sid,
        name=name,
        service=ServiceType.RADIKO,
        area_id=area_id,
        logo_url=logo_url,
        areafree=(elem.findtext("areafree") or "0").strip() == "1",
        timefree=(elem.findtext("timefree") or "0").strip() == "1",
    )


def _timefree_params(
    station_id: str, ft: str, to: str, *, length_sec: int, seek: str | None = None
) -> dict[str, str]:
    """smartstream のタイムフリー プレイリスト要求のクエリを作る。

    Args:
        station_id: 放送局 ID。
        ft: 番組開始時刻（YYYYMMDDHHMMSS）。
        to: 番組終了時刻（YYYYMMDDHHMMSS）。
        length_sec: 1 回の応答に含める秒数（l）。
        seek: 取得開始位置（YYYYMMDDHHMMSS）。省略時は番組の先頭。

    Returns:
        クエリパラメータの辞書。
    """
    params = {
        "station_id": station_id,
        "start_at": ft,
        "ft": ft,
        "end_at": to,
        "to": to,
        "l": str(length_sec),
        # lsid はセッション識別用の任意の 32 桁 16 進数
        "lsid": secrets.token_hex(16),
        "type": "b",
    }
    if seek:
        params["seek"] = seek
    return params


@dataclass(slots=True)
class RadikoAuthResult:
    auth_token: str
    area_id: str
    authenticated_at: float


class RadikoError(RuntimeError):
    """Raised when radiko API authentication or fetching fails."""


class RadikoClient:
    """Client for radiko.jp APIs (auth1/auth2, premium login, stations, schedules, HLS/TimeFree)."""

    TOKEN_TTL_SEC = 600

    def __init__(self, client: httpx.Client | None = None, timeout: float = 15.0) -> None:
        self._owns_client = client is None
        self._client = client or httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        )
        self._auth: RadikoAuthResult | None = None
        self._auth_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._area_cache: tuple[str, float] | None = None
        self._stations_cache: dict[str, tuple[list[Station], float]] = {}
        self._timefree_url_cache: dict[tuple[str, bool], tuple[str, float]] = {}
        self._is_premium = False

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    @property
    def is_premium(self) -> bool:
        return self._is_premium

    @staticmethod
    def list_areas(include_all: bool = False) -> list[AreaInfo]:
        """radiko のエリア一覧を返す。

        Args:
            include_all: True なら先頭に全局を表示する「全国」を追加する。

        Returns:
            エリア情報のリスト。
        """
        areas = [
            AreaInfo(area_id=code, name=name, service=ServiceType.RADIKO)
            for code, name in RADIKO_AREAS
        ]
        if include_all:
            areas.insert(0, AreaInfo(area_id=ALL_AREA_ID, name="全国", service=ServiceType.RADIKO))
        return areas

    def login(self, email: str, password: str) -> bool:
        """Log in to radiko premium (area-free). Returns True if areafree is active."""
        resp = self._client.post(
            "https://radiko.jp/ap/member/webapi/member/login",
            data={"mail": email, "pass": password},
            headers={"Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
        )
        if resp.status_code != 200:
            self._is_premium = False
            return False
        with self._auth_lock:
            self._auth = None
        with self._cache_lock:
            self._timefree_url_cache.clear()
        return self.check_login()

    def check_login(self) -> bool:
        resp = self._client.get("https://radiko.jp/ap/member/webapi/member/login/check")
        if resp.status_code != 200:
            self._is_premium = False
            return False
        try:
            data = resp.json()
        except ValueError:
            self._is_premium = False
            return False
        self._is_premium = str(data.get("status")) == "200" and str(data.get("areafree")) == "1"
        return self._is_premium

    def logout(self) -> None:
        try:
            self._client.post("https://radiko.jp/ap/member/webapi/member/logout")
        except httpx.HTTPError as exc:
            logger.warning("radiko のログアウト要求に失敗しました（ローカル状態はクリアします）: %s", exc)
        self._is_premium = False
        with self._auth_lock:
            self._auth = None
        with self._cache_lock:
            self._timefree_url_cache.clear()

    def detect_area(self, *, force: bool = False) -> str:
        """Detect current radiko area ID (e.g., 'JP13') via radiko.jp/area."""
        now = time.monotonic()
        with self._cache_lock:
            if not force and self._area_cache is not None:
                cached_area, ts = self._area_cache
                if (now - ts) < API_CACHE_TTL_SEC:
                    return cached_area

        resp = self._client.get("https://radiko.jp/area")
        resp.raise_for_status()
        m = re.search(r'<span\s+class="(JP\d+)"', resp.text)
        detected = ""
        if m:
            detected = m.group(1)
        else:
            m2 = re.search(r"\b(JP\d{1,2})\b", resp.text)
            if m2:
                detected = m2.group(1)
        if not detected:
            logger.warning("radiko のエリアを判定できないため %s を使用します", DEFAULT_AREA_ID)
            return DEFAULT_AREA_ID
        with self._cache_lock:
            self._area_cache = (detected, time.monotonic())
        return detected

    def authenticate(self, force: bool = False) -> RadikoAuthResult:
        """Execute radiko auth1 -> partialkey -> auth2 flow."""
        with self._auth_lock:
            if (
                not force
                and self._auth is not None
                and (time.monotonic() - self._auth.authenticated_at) < self.TOKEN_TTL_SEC
            ):
                return self._auth

            r1 = self._client.get(
                "https://radiko.jp/v2/api/auth1",
                headers={
                    "X-Radiko-App": "pc_html5",
                    "X-Radiko-App-Version": "0.0.1",
                    "X-Radiko-User": "dummy_user",
                    "X-Radiko-Device": "pc",
                },
            )
            r1.raise_for_status()

            token = r1.headers.get("x-radiko-authtoken", "")
            offset_raw = r1.headers.get("x-radiko-keyoffset", "")
            length_raw = r1.headers.get("x-radiko-keylength", "")
            if not token or not offset_raw or not length_raw:
                raise RadikoError("radiko auth1 did not return required headers")

            try:
                offset = int(offset_raw)
                length = int(length_raw)
            except ValueError as exc:
                raise RadikoError("radiko auth1 returned invalid key offset/length") from exc
            if offset < 0 or length <= 0 or offset + length > len(RADIKO_AUTH_KEY):
                raise RadikoError("radiko auth1 returned out-of-range key offset/length")
            partial_key = base64.b64encode(RADIKO_AUTH_KEY[offset : offset + length]).decode("ascii")

            r2 = self._client.get(
                "https://radiko.jp/v2/api/auth2",
                headers={
                    "X-Radiko-User": "dummy_user",
                    "X-Radiko-Device": "pc",
                    "X-Radiko-AuthToken": token,
                    "X-Radiko-PartialKey": partial_key,
                },
            )
            r2.raise_for_status()

            body_line = r2.text.strip().splitlines()[0] if r2.text.strip() else ""
            area_id = body_line.split(",")[0].strip() if body_line else DEFAULT_AREA_ID
            if not area_id.startswith("JP"):
                area_id = DEFAULT_AREA_ID

            self._auth = RadikoAuthResult(
                auth_token=token,
                area_id=area_id,
                authenticated_at=time.monotonic(),
            )
            return self._auth

    def get_stations(self, area_id: str, *, force: bool = False) -> list[Station]:
        """エリアの放送局一覧を取得する。

        Args:
            area_id: エリア ID（例: JP13）。"all" なら全国の全局を返す。
            force: True の場合はキャッシュを無視して再取得する。

        Returns:
            放送局のリスト。"all" の場合、各局の area_id は本来の放送エリアになる。
        """
        area_id = _validate_area_id(area_id)
        now = time.monotonic()
        with self._cache_lock:
            cached = self._stations_cache.get(area_id)
            if not force and cached is not None and (now - cached[1]) < API_CACHE_TTL_SEC:
                return list(cached[0])

        if area_id == ALL_AREA_ID:
            stations = self._get_all_stations()
        else:
            url = f"https://radiko.jp/v3/station/list/{area_id}.xml"
            resp = self._client.get(url)
            resp.raise_for_status()
            try:
                root = ET.fromstring(resp.text)
            except ET.ParseError as exc:
                raise RadikoError(f"radiko 放送局一覧 XML の解析に失敗しました: {exc}") from exc
            stations = [
                st for elem in root.findall("station") if (st := _parse_station(elem, area_id)) is not None
            ]
        with self._cache_lock:
            self._stations_cache[area_id] = (list(stations), time.monotonic())
        return stations

    def _get_all_stations(self) -> list[Station]:
        """region/full.xml から全国の放送局を重複なく取得する。"""
        resp = self._client.get(REGION_FULL_URL)
        resp.raise_for_status()
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise RadikoError(f"radiko 全国放送局 XML の解析に失敗しました: {exc}") from exc
        stations: list[Station] = []
        seen: set[str] = set()
        for elem in root.iter("station"):
            own_area = (elem.findtext("area_id") or "").strip() or DEFAULT_AREA_ID
            st = _parse_station(elem, own_area)
            if st is None or st.station_id in seen:
                continue
            seen.add(st.station_id)
            stations.append(st)
        return stations

    def get_programs_by_date(
        self,
        area_id: str,
        target_date: date,
        station_id: str | None = None,
    ) -> list[Program]:
        """Fetch daily program schedule from v3/program/date/{YYYYMMDD}/{area_id}.xml."""
        area_id = _validate_area_id(area_id)
        if area_id == ALL_AREA_ID:
            raise ValueError("番組表取得では具体的なエリア ID (例: JP13) を指定してください")
        if station_id is not None:
            station_id = _validate_station_id(station_id)
        date_str = target_date.strftime("%Y%m%d")
        url = f"https://radiko.jp/v3/program/date/{date_str}/{area_id}.xml"
        resp = self._client.get(url)
        resp.raise_for_status()
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise RadikoError(f"radiko 番組表 XML の解析に失敗しました: {exc}") from exc

        programs: list[Program] = []
        for st_elem in root.findall(".//stations/station"):
            sid = st_elem.attrib.get("id", "").strip()
            if station_id and sid != station_id:
                continue
            sname = html.unescape((st_elem.findtext("name") or sid).strip())
            for prog_elem in st_elem.findall(".//progs/prog"):
                ft_str = prog_elem.attrib.get("ft", "")
                to_str = prog_elem.attrib.get("to", "")
                if not ft_str or not to_str:
                    continue
                try:
                    start_dt = datetime.strptime(ft_str, "%Y%m%d%H%M%S")
                    end_dt = datetime.strptime(to_str, "%Y%m%d%H%M%S")
                except ValueError:
                    continue
                ts_in_ng = (prog_elem.findtext("ts_in_ng") or "0").strip()
                ts_out_ng = (prog_elem.findtext("ts_out_ng") or "0").strip()
                can_tf = ts_in_ng == "0" and (ts_out_ng == "0" or not self._is_premium)
                programs.append(
                    Program(
                        station_id=sid,
                        station_name=sname,
                        service=ServiceType.RADIKO,
                        title=html.unescape((prog_elem.findtext("title") or "").strip()),
                        sub_title=html.unescape((prog_elem.findtext("sub_title") or "").strip()),
                        description=strip_html(prog_elem.findtext("desc") or prog_elem.findtext("info") or ""),
                        performer=html.unescape((prog_elem.findtext("pfm") or "").strip()),
                        start_time=start_dt,
                        end_time=end_dt,
                        image_url=(prog_elem.findtext("img") or "").strip(),
                        can_timefree=can_tf,
                    )
                )
        programs.sort(key=lambda p: p.start_time)
        return programs

    def get_live_stream(self, station_id: str, areafree: bool | None = None) -> tuple[str, dict[str, str]]:
        """Return (hls_playlist_url, http_headers) for a live radiko station."""
        station_id = _validate_station_id(station_id)
        auth = self.authenticate()
        use_areafree = self._is_premium if areafree is None else areafree
        url = f"https://radiko.jp/v2/station/stream_smh_multi/{station_id}.xml"
        resp = self._client.get(url)
        resp.raise_for_status()
        try:
            root = ET.fromstring(resp.text)
        except ET.ParseError as exc:
            raise RadikoError(f"radiko ストリーム XML の解析に失敗しました: {exc}") from exc

        target_flag = "1" if use_areafree else "0"
        fallback_url = ""
        selected_url = ""
        # 旧形式は <item>、現行形式（2026-11 確認）は <url> 要素で返る
        for item in [*root.findall("url"), *root.findall("item")]:
            playlist_url = (item.findtext("playlist_create_url") or "").strip()
            if not playlist_url:
                continue
            if not fallback_url:
                fallback_url = playlist_url
            if item.attrib.get("areafree") == target_flag and item.attrib.get("timefree", "0") == "0":
                selected_url = playlist_url
                break

        stream_url = selected_url or fallback_url
        if not stream_url:
            raise RadikoError(f"No HLS stream URL found for station {station_id}")

        headers = {"X-Radiko-AuthToken": auth.auth_token}
        return stream_url, headers

    def get_timefree_stream(
        self,
        station_id: str,
        start_time: datetime,
        end_time: datetime,
    ) -> tuple[str, dict[str, str]]:
        """タイムフリー番組の HLS プレイリスト URL と HTTP ヘッダを返す。

        旧 API（v2/api/ts/playlist.m3u8）は 2026-11 時点で 404 のため、v3 の局別ストリーム
        一覧にある smartstream のタイムフリー URL を使う。プレイリストは l 秒分ずつ返され、
        再読み込みで続きが配信される（ffmpeg / プレイヤーはライブと同様に追従する）。

        Args:
            station_id: 放送局 ID（例: TBS）。
            start_time: 番組開始時刻（JST）。
            end_time: 番組終了時刻（JST）。

        Returns:
            (プレイリスト URL, リクエストヘッダ) のタプル。
        """
        station_id = _validate_station_id(station_id)
        if start_time >= end_time:
            raise RadikoError("タイムフリーの開始時刻は終了時刻より前である必要があります")
        if (end_time - start_time).total_seconds() > MAX_TIMEFREE_DURATION_SEC:
            raise RadikoError("タイムフリーの指定時間は最大 24 時間までです")
        auth = self.authenticate()
        ft = start_time.strftime("%Y%m%d%H%M%S")
        to = end_time.strftime("%Y%m%d%H%M%S")
        params = _timefree_params(station_id, ft, to, length_sec=TIMEFREE_CHUNK_SEC)
        base_url = self._timefree_base_url(station_id)
        stream_url = str(httpx.URL(base_url, params=params))
        headers = {"X-Radiko-AuthToken": auth.auth_token, "X-Radiko-AreaId": auth.area_id}
        return stream_url, headers

    def get_timefree_record_source(
        self,
        station_id: str,
        start_time: datetime,
        end_time: datetime,
    ) -> tuple[str, dict[str, str]]:
        """タイムフリー録音用に、番組全体のセグメントを並べたローカル VOD プレイリストを作る。

        通常のタイムフリー URL は再読み込みのたびに少しずつ配信されるため、録音にほぼ実時間かかる。
        ここでは seek を TIMEFREE_RECORD_CHUNK_SEC ずつ進めて全区間のセグメント URL を先に集め、
        #EXT-X-ENDLIST 付きのプレイリストにする。ffmpeg は待たずに一括取得できるため高速に録音でき、
        音声はコーデックコピーのため品質は配信と同一になる。セグメントの取得に認証ヘッダは不要。

        Args:
            station_id: 放送局 ID。
            start_time: 番組開始時刻（JST）。
            end_time: 番組終了時刻（JST）。

        Returns:
            (ローカルプレイリストのパス, 空のヘッダ) のタプル。

        Raises:
            RadikoError: セグメントが 1 つも取得できなかった場合。
        """
        station_id = _validate_station_id(station_id)
        if start_time >= end_time:
            raise RadikoError("タイムフリーの開始時刻は終了時刻より前である必要があります")
        if (end_time - start_time).total_seconds() > MAX_TIMEFREE_DURATION_SEC:
            raise RadikoError("タイムフリーの指定時間は最大 24 時間までです")
        auth = self.authenticate()
        headers = {"X-Radiko-AuthToken": auth.auth_token, "X-Radiko-AreaId": auth.area_id}
        base_url = self._timefree_base_url(station_id)
        ft = start_time.strftime("%Y%m%d%H%M%S")
        to = end_time.strftime("%Y%m%d%H%M%S")

        seeks: list[str] = []
        seek = start_time
        while seek < end_time:
            seeks.append(seek.strftime("%Y%m%d%H%M%S"))
            seek += timedelta(seconds=TIMEFREE_RECORD_CHUNK_SEC)

        def _get_with_retry(req_url: str, *, req_params: dict[str, str] | None = None, req_headers: dict[str, str] | None = None) -> httpx.Response:
            last_exc: Exception | None = None
            for attempt in range(TIMEFREE_CHUNK_RETRIES + 1):
                try:
                    r = self._client.get(req_url, params=req_params, headers=req_headers)
                    r.raise_for_status()
                    return r
                except httpx.HTTPStatusError as exc:
                    last_exc = exc
                    if not is_retryable_status(exc.response.status_code) or attempt >= TIMEFREE_CHUNK_RETRIES:
                        raise
                    time.sleep(compute_retry_delay(attempt, exc.response.headers.get("retry-after"), base=0.5, cap=6.0))
                except httpx.HTTPError as exc:
                    last_exc = exc
                    if attempt >= TIMEFREE_CHUNK_RETRIES:
                        raise
                    time.sleep(compute_retry_delay(attempt, base=0.3, cap=4.0))
            if last_exc is not None:
                raise last_exc
            raise RadikoError(f"タイムフリーチャンクの取得に失敗しました: {req_url}")

        def _fetch_chunk(seek_str: str) -> list[tuple[str, str]]:
            params = _timefree_params(
                station_id, ft, to, length_sec=TIMEFREE_RECORD_CHUNK_SEC, seek=seek_str
            )
            master = _get_with_retry(base_url, req_params=params, req_headers=headers)
            media_url = next((ln.strip() for ln in master.text.splitlines() if ln.strip().startswith("http")), "")
            if not media_url:
                return []
            safe_media_url = validate_public_http_url(media_url)
            media_headers = headers if same_origin(safe_media_url, base_url) else None
            media = _get_with_retry(safe_media_url, req_headers=media_headers)
            lines = media.text.splitlines()
            return [
                (info, uri)
                for info, uri in zip(lines, lines[1:], strict=False)
                if info.startswith("#EXTINF") and uri and not uri.startswith("#")
            ]

        if len(seeks) <= 1:
            chunk_results = [_fetch_chunk(s) for s in seeks]
        else:
            workers = min(len(seeks), TIMEFREE_PLAYLIST_WORKERS)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                chunk_results = list(pool.map(_fetch_chunk, seeks))

        entries: list[tuple[str, str]] = []
        seen: set[str] = set()
        for chunk in chunk_results:
            for info, uri in chunk:
                if uri not in seen:
                    seen.add(uri)
                    entries.append((info, uri))

        if not entries:
            raise RadikoError(f"タイムフリーのセグメントを取得できませんでした: {station_id} {ft}-{to}")

        body = "".join(f"{info}\n{uri}\n" for info, uri in entries)
        playlist = (
            "#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:5\n"
            "#EXT-X-PLAYLIST-TYPE:VOD\n#EXT-X-MEDIA-SEQUENCE:0\n"
            f"{body}#EXT-X-ENDLIST\n"
        )
        fd, path = tempfile.mkstemp(prefix=f"aircheck-tf-{station_id}-", suffix=".m3u8", dir=tempfile.gettempdir())
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(playlist)
        return path, {}

    def _timefree_base_url(self, station_id: str) -> str:
        """v3 の局別ストリーム一覧からタイムフリー用のプレイリスト URL を選ぶ。

        Args:
            station_id: 放送局 ID。

        Returns:
            エリアフリー状態に合う URL。取得失敗・該当なしの場合は既定の URL。
        """
        station_id = _validate_station_id(station_id)
        cache_key = (station_id, self._is_premium)
        now = time.monotonic()
        with self._cache_lock:
            cached = self._timefree_url_cache.get(cache_key)
            if cached is not None and (now - cached[1]) < API_CACHE_TTL_SEC:
                return cached[0]

        try:
            resp = self._client.get(f"https://radiko.jp/v3/station/stream/pc_html5/{station_id}.xml")
            resp.raise_for_status()
            root = ET.fromstring(resp.text)
        except (httpx.HTTPError, ET.ParseError) as exc:
            logger.warning("タイムフリー URL 一覧の取得に失敗したため既定値を使います: %s", exc)
            return DEFAULT_TIMEFREE_URL
        target_flag = "1" if self._is_premium else "0"
        resolved = DEFAULT_TIMEFREE_URL
        for elem in root.findall("url"):
            url = (elem.findtext("playlist_create_url") or "").strip()
            if url and elem.attrib.get("timefree") == "1" and elem.attrib.get("areafree") == target_flag:
                resolved = url
                break
        with self._cache_lock:
            self._timefree_url_cache[cache_key] = (resolved, time.monotonic())
        return resolved

    @staticmethod
    def available_dates() -> list[date]:
        """Return past 7 days + today (radiko TimeFree & schedule window)."""
        today = today_jst()
        return [today - timedelta(days=i) for i in range(7, -1, -1)]
