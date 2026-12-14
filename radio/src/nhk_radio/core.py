"""NHK ラジオ 聞き逃し番組の番組一覧とエピソード一覧を取得する。

個人学習目的専用 (著作権法第30条 私的使用のための複製)
"""

import asyncio
import logging
import re
import time
from dataclasses import replace
from email.utils import parsedate_to_datetime
from typing import cast
from urllib.parse import urlparse

import httpx
import yt_dlp  # type: ignore[import-untyped]

from .cache import load_episode_cache, load_program_cache, save_episode_cache, save_program_cache
from .constants import (
    _HEADERS,
    CACHE_TTL_INFINITE,
    GENRE_LABELS,
    HTTP_RETRY_BASE_DELAY,
    HTTP_RETRY_COUNT,
    HTTP_RETRY_MAX_DELAY,
    MAX_CONCURRENT_API_REQUESTS,
    NHK_API_GENRE,
    NHK_API_NEW_CORNERS,
    NHK_DETAIL_TMPL,
    NHK_GENRES,
    YTDLP_SOCKET_TIMEOUT,
)
from .text import (
    _format_broadcast_time,
    _format_duration,
    _format_episode_date,
    _format_onair_date,
    _genre_label,
    _jst_date_from_timestamp,
    _normalize_text,
    _program_display_title,
)
from .types import ApiProgramRaw, Episode, Program

logger = logging.getLogger(__name__)

# NHK API への HTTP リクエストのタイムアウト秒数
HTTP_TIMEOUT_SECONDS = 60


def _merge_program_genres(
    program: Program,
    genre: str | None = None,
    genre_label: str = "",
) -> Program:
    genres = list(program.genres)
    labels = list(program.genre_labels)

    if genre and genre not in genres:
        genres.append(genre)

    resolved_label = str(genre_label or (_genre_label(genre) if genre else "")).strip()
    if resolved_label and resolved_label not in labels:
        labels.append(resolved_label)

    primary_genre = program.genre or genre
    primary_label = (
        program.genre_label
        if program.genre_label not in ("", _genre_label(None))
        else resolved_label or (_genre_label(primary_genre) if primary_genre else "")
    )

    return replace(
        program,
        genre=primary_genre,
        genre_label=primary_label,
        genres=tuple(genres),
        genre_labels=tuple(labels),
    )


def _backoff_delay(attempt: int, base_delay: float = HTTP_RETRY_BASE_DELAY) -> float:
    """再試行までの待ち秒数を指数バックオフで返す。

    Args:
        attempt: 0 始まりの試行番号。
        base_delay: 1 回目の失敗の後に待つ秒数。

    Returns:
        base_delay を 2 の attempt 乗倍した秒数。HTTP_RETRY_MAX_DELAY を超えない。
    """
    return min(base_delay * (2 ** attempt), HTTP_RETRY_MAX_DELAY)


def _parse_retry_after(value: str | None, now: float) -> float | None:
    """Retry-After ヘッダーの値を待ち秒数に変換する。

    Args:
        value: ヘッダーの値。秒数か HTTP 日付。ヘッダーが無ければ None。
        now: 現在の UNIX 時刻。HTTP 日付までの残り秒数を求めるのに使う。

    Returns:
        待ち秒数。HTTP 日付が過去なら 0。値が無いか解釈できなければ None。
    """
    if not value:
        return None
    try:
        return float(value)
    except ValueError:
        # 秒数でなければ HTTP 日付として読む
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - now)
        except (TypeError, ValueError):
            return None


async def http_get_json_async(client: httpx.AsyncClient, url: str, timeout: int = HTTP_TIMEOUT_SECONDS) -> dict | list:
    last_exc: Exception | None = None
    for attempt in range(HTTP_RETRY_COUNT):
        try:
            resp = await client.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp.json()
        except httpx.HTTPStatusError as e:
            status = e.response.status_code
            if status == 429:
                if attempt >= HTTP_RETRY_COUNT - 1:
                    logger.error(f"HTTPエラー 429 Too Many Requests (リトライ上限到達): {url}")
                    raise
                # Retry-After ヘッダーを優先、なければバックオフ計算
                retry_after = _parse_retry_after(e.response.headers.get("Retry-After"), time.time())
                delay = _backoff_delay(attempt) if retry_after is None else min(retry_after, HTTP_RETRY_MAX_DELAY)
                logger.warning(f"429 Too Many Requests: {url} — {delay:.1f}s 待機 (attempt {attempt + 1}/{HTTP_RETRY_COUNT})")
                await asyncio.sleep(delay)
                last_exc = e
                continue
            if status >= 500 and attempt < HTTP_RETRY_COUNT - 1:
                delay = _backoff_delay(attempt)
                logger.warning(f"HTTPエラー {status}: {url} — {delay:.1f}s 待機 (attempt {attempt + 1}/{HTTP_RETRY_COUNT})")
                await asyncio.sleep(delay)
                last_exc = e
                continue
            logger.error(f"HTTPエラー (ステータスコード: {status}): {url}")
            raise
        except httpx.RequestError as e:
            if attempt < HTTP_RETRY_COUNT - 1:
                delay = _backoff_delay(attempt)
                logger.warning(f"ネットワークエラー: {e} ({url}) — {delay:.1f}s 待機 (attempt {attempt + 1}/{HTTP_RETRY_COUNT})")
                await asyncio.sleep(delay)
                last_exc = e
                continue
            logger.error(f"ネットワークエラー: {e} ({url})")
            raise
    assert last_exc is not None  # pragma: no cover - defensive: loop always raises or returns
    raise last_exc  # pragma: no cover


def fetch_program_list(genre: str | None = None) -> list[Program]:
    """
    NHK ラジオ聞き逃し番組一覧を同期的に取得する。
    """
    return asyncio.run(fetch_program_list_async(genre))


async def fetch_program_list_async(genre: str | None = None) -> list[Program]:
    """
    NHK ラジオ聞き逃し番組一覧を非同期に取得する。
    """
    cached = load_program_cache(genre)
    if cached is not None:
        return cached

    programs, had_failure = (
        await _fetch_by_genre_with_status_async(genre) if genre else await _fetch_all_with_status_async()
    )

    if programs:
        # ジャンル取得に一部失敗があった場合は不完全な一覧を長期間キャッシュしない (M8)
        if not had_failure:
            save_program_cache(genre, programs)
        else:
            logger.warning("一部ジャンルの取得に失敗したため、不完全な番組一覧キャッシュの保存をスキップしました。")
        return programs

    stale = load_program_cache(genre, ttl_seconds=CACHE_TTL_INFINITE)
    return stale or programs


# ──────────────────────────────────────────────────────
# API 番組取得ロジック
# ──────────────────────────────────────────────────────


def is_valid_nhk_url(url: str, *, allow_stream: bool = False) -> bool:
    """NHK の信頼できる HTTP/HTTPS URL かどうかを検証する (S3, S6)。"""
    parsed = urlparse(url)
    allowed_hosts = {"www.nhk.or.jp", "vod-stream.nhk.jp"} if allow_stream else {"www.nhk.or.jp"}
    return parsed.scheme in {"http", "https"} and parsed.hostname in allowed_hosts


def url_to_program(url: str) -> Program | None:
    if not is_valid_nhk_url(url):
        return None
    match = re.search(r"[?&]p=([\da-zA-Z]+)_([\da-zA-Z]+)", url)
    if not match:
        return None
    site_id, corner_id = match.group(1), match.group(2)
    return Program(
        title=f"{site_id}_{corner_id}",
        display_title=f"{site_id}_{corner_id}",
        display_date="----",
        genre=None,
        genre_label="",
        site_id=site_id,
        corner_id=corner_id,
        url=NHK_DETAIL_TMPL.format(site_id=site_id, corner_id=corner_id),
    )


def resolve_program_from_url(url: str, genre: str | None = None) -> Program | None:
    program = url_to_program(url)
    if program is None:
        return None

    cached_programs = load_program_cache(genre)
    if cached_programs is None:
        cached_programs = load_program_cache(genre, ttl_seconds=CACHE_TTL_INFINITE)

    for candidate in cached_programs or []:
        if candidate.site_id == program.site_id and candidate.corner_id == program.corner_id:
            # キャッシュ内の URL が改ざんされていても正規化済み URL を使う (S6)
            return replace(candidate, url=program.url)
    if genre:
        program = _merge_program_genres(program, genre=genre)
    return program


def _make_entry(s: ApiProgramRaw, genre: str | None = None) -> Program:
    site_id = str(s.get("series_site_id") or s.get("site_id") or "")
    corner_id = str(s.get("corner_site_id") or s.get("corner_id") or "01")
    title = str(s.get("title") or s.get("corner_name") or f"{site_id}_{corner_id}")
    corner_name = s.get("corner_name")
    onair_date = str(s.get("onair_date") or "")
    started_at = str(s.get("started_at") or "")
    raw_genre_label = str(s.get("genre_label") or "").strip()
    resolved_genre_label = raw_genre_label or (_genre_label(genre) if genre else "")

    return Program(
        title=title,
        corner_name=corner_name,
        genre=genre,
        genre_label=resolved_genre_label,
        genres=(genre,) if genre else (),
        genre_labels=(resolved_genre_label,) if resolved_genre_label else (),
        site_id=site_id,
        corner_id=corner_id,
        onair_date=onair_date,
        display_date=_format_onair_date(onair_date, started_at),
        display_title=_program_display_title(title, corner_name or ""),
        started_at=started_at,
        url=NHK_DETAIL_TMPL.format(site_id=site_id, corner_id=corner_id),
    )


def _program_key(s: ApiProgramRaw) -> tuple[str, str]:
    """API の番組データから、番組を見分けるキー (series_site_id, corner_site_id) を作る。"""
    return (str(s.get("series_site_id", "")), str(s.get("corner_site_id", "")))


def _collect_programs(
    new_arrivals: object, genre_results: list[tuple[str, object]]
) -> tuple[list[Program], bool]:
    """最新追加とジャンル別の API 応答から、重複の無い番組一覧を作る。

    Args:
        new_arrivals: 最新追加 API の応答。取得に失敗したときは None。
        genre_results: (ジャンル, そのジャンルの API 応答) の一覧。取得に失敗したジャンルの応答は None。

    Returns:
        (番組一覧, 応答が dict でないものがあったか)。番組は最初に現れた順に並ぶ。
        既に現れた番組がジャンル別の応答に再び現れたら、そのジャンルを元の番組に足す。
    """
    # dict は挿入順を保ち、値を置き換えても位置は変わらない
    programs: dict[tuple[str, str], Program] = {}
    had_failure = False

    if isinstance(new_arrivals, dict):
        for s_raw in new_arrivals.get("corners", []):
            s = cast(ApiProgramRaw, s_raw)
            key = _program_key(s)
            if key not in programs:
                programs[key] = _make_entry(s)
    else:
        had_failure = True

    for genre, genre_data in genre_results:
        if not isinstance(genre_data, dict):
            had_failure = True
            continue
        for s_raw in genre_data.get("series", []):
            s = cast(ApiProgramRaw, s_raw)
            key = _program_key(s)
            existing = programs.get(key)
            if existing is None:
                programs[key] = _make_entry(s, genre=genre)
            else:
                programs[key] = _merge_program_genres(
                    existing,
                    genre=genre,
                    genre_label=str(s.get("genre_label") or ""),
                )

    return list(programs.values()), had_failure


async def _fetch_all_with_status_async() -> tuple[list[Program], bool]:
    """全ジャンルの番組を取得してまとめる (非同期・並列版)。

    Returns:
        (番組リスト, 一部取得失敗があったかどうかの真偽値)
    """
    logger.info("番組一覧を取得中...")
    new_arrivals: dict | list | None = None

    async with httpx.AsyncClient(headers=_HEADERS) as client:
        # 1) corners/new_arrivals (最新追加・最多)
        try:
            new_arrivals = await http_get_json_async(client, NHK_API_NEW_CORNERS)
        except (httpx.HTTPError, ValueError) as e:
            logger.debug(f"最新追加の取得に失敗 (スキップ): {e}")

        # 2) 各ジャンルを追加 (並列取得して補完)
        sem = asyncio.Semaphore(MAX_CONCURRENT_API_REQUESTS)

        async def fetch_genre(g: str) -> tuple[str, object]:
            async with sem:
                try:
                    data = await http_get_json_async(client, NHK_API_GENRE.format(genre=g))
                    return g, data
                except (httpx.HTTPError, ValueError) as e:
                    logger.debug(f"ジャンル {g} の取得に失敗 (スキップ): {e}")
                    return g, None

        tasks = [fetch_genre(g) for g in NHK_GENRES]
        results = await asyncio.gather(*tasks)

    programs, had_failure = _collect_programs(new_arrivals, results)

    if programs:
        logger.info(f"{len(programs)} 件の番組を取得しました。")
        return programs, had_failure

    logger.warning("番組一覧を取得できませんでした。ネットワーク状態を確認してください。")
    return [], had_failure


async def _fetch_by_genre_with_status_async(genre: str) -> tuple[list[Program], bool]:
    """指定ジャンルの番組一覧を取得する (非同期版)。

    Returns:
        (番組リスト, 取得失敗があったかどうかの真偽値)
    """
    label = GENRE_LABELS.get(genre, genre)
    logger.info(f"{label}一覧を取得中...")
    try:
        async with httpx.AsyncClient(headers=_HEADERS) as client:
            data = await http_get_json_async(client, NHK_API_GENRE.format(genre=genre))
        if isinstance(data, dict):
            programs = [_make_entry(cast(ApiProgramRaw, s), genre=genre) for s in data.get("series", [])]
            logger.info(f"{len(programs)} 件を取得しました。")
            return programs, False
        return [], True
    except Exception as e:
        logger.error(f"{label}一覧の取得に失敗: {e}")
        return [], True


# ──────────────────────────────────────────────────────
# エピソード取得 (yt-dlp 経由)
# ──────────────────────────────────────────────────────


def _parse_episode_info(info: dict) -> Episode:
    """yt-dlp のエピソード情報を Episode クラスに変換する。"""
    raw_ep_id = str(info.get("id", "")).strip()
    ep_id = raw_ep_id if re.fullmatch(r"[\da-zA-Z_-]+", raw_ep_id) else ""
    title = info.get("title") or ep_id or raw_ep_id
    upload_date = info.get("upload_date") or ""
    timestamp = info.get("release_timestamp") or info.get("timestamp")
    duration = info.get("duration")
    jst_date = _jst_date_from_timestamp(timestamp)
    # date は保存ファイル名 (yt-dlp の %(upload_date)s) との照合に使うため、yt-dlp の値を優先する
    if upload_date:
        date = str(upload_date)
    elif jst_date:
        date = jst_date
    elif timestamp:
        date = str(int(timestamp))
    else:
        date = ""
    if ep_id:
        ep_url = f"https://www.nhk.or.jp/radio/player/ondemand.html?p={ep_id}"
    else:
        candidate_url = str(info.get("webpage_url") or info.get("url") or "")
        ep_url = candidate_url if is_valid_nhk_url(candidate_url, allow_stream=True) else ""
    return Episode(
        id=ep_id,
        title=title,
        display_title=_normalize_text(title),
        date=date,
        # yt-dlp の upload_date は UTC の日付で、JST の早朝の放送は前日になるため、表示は JST で作る (L1)
        display_date=_format_episode_date(jst_date or upload_date or date),
        broadcast_time=_format_broadcast_time(timestamp),
        duration_str=_format_duration(duration),
        url=ep_url,
    )


def _describe_ytdlp_error(msg: str) -> str:
    """yt-dlp のエラー文言を、利用者向けの説明に言い換える。

    Args:
        msg: yt-dlp の DownloadError の文言。

    Returns:
        ffmpeg の問題、ネットワークの問題、それ以外のどれかを説明する文言。
    """
    lowered = msg.lower()
    if "ffmpeg" in lowered:
        return "ffmpeg が見つからないか、エラーが発生しました。外部ツールを確認してください。"
    if "connection" in lowered or "timeout" in lowered:
        return "ネットワーク接続に失敗しました。インターネット環境を確認してください。"
    return f"番組情報の解析に失敗しました: {msg}"


def fetch_episodes(program: Program) -> list[Episode]:
    """yt-dlp Python API を使って番組のエピソード一覧を取得する。"""
    ydl_opts = {
        "extract_flat": "in_playlist",
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "socket_timeout": YTDLP_SOCKET_TIMEOUT,
        # yt-dlp の retries はダウンロードにだけ効き、一覧取得には効かない。
        # 再試行は refresh_episode_list で行う (L7)
    }

    episodes: list[Episode] = []
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(program.url, download=False)
        if info is not None:
            entries = info.get("entries", [])
            episodes = [_parse_episode_info(entry) for entry in entries if entry]
    except yt_dlp.utils.DownloadError as e:
        err_msg = _describe_ytdlp_error(str(e))
        logger.error(err_msg)
        raise RuntimeError(err_msg) from e
    except Exception as e:
        logger.error(f"予期しないエラーが発生しました: {e}")
        raise RuntimeError(f"エピソード取得失敗: {e}") from e

    # 自分で投げる RuntimeError を上の except Exception で包み直さないよう、try の外で判定する (L7)
    if info is None:
        msg = "番組情報の取得に失敗しました。番組が終了しているか、一時的にアクセスできない可能性があります。"
        logger.error(f"エピソード取得失敗: {msg}")
        raise RuntimeError(msg)

    return episodes


def get_episode_list(
    program: Program,
    retry_delay: float = 1.0,
    use_cache: bool = True,
) -> tuple[list[Episode], str]:
    if use_cache:
        cached = load_episode_cache(program)
        if cached is not None:
            return cached, "cache"

    return refresh_episode_list(program, retry_delay=retry_delay)


def refresh_episode_list(
    program: Program,
    retry_delay: float = HTTP_RETRY_BASE_DELAY,
) -> tuple[list[Episode], str]:
    last_error = ""
    for attempt in range(HTTP_RETRY_COUNT):
        try:
            episodes = fetch_episodes(program)
        except Exception as e:
            last_error = str(e)
            if attempt < HTTP_RETRY_COUNT - 1:
                time.sleep(_backoff_delay(attempt, retry_delay))
            continue

        # 取得成功: キャッシュ保存の失敗は警告のみに留め、取得データを返す
        try:
            save_episode_cache(program, episodes)
        except Exception as e:
            logger.warning(f"エピソードキャッシュの保存に失敗: {e}")
        return episodes, "network"

    stale = load_episode_cache(program, ttl_seconds=CACHE_TTL_INFINITE)
    # 空の一覧もキャッシュとして有効なので、None と区別する (L7)
    if stale is not None:
        return stale, "stale-cache"

    raise RuntimeError(last_error or "エピソード一覧を取得できませんでした")
