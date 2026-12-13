"""VOD HLS プレイリストのセグメントを並列ダウンロードしてローカル化する。

ffmpeg の HLS デマクサはセグメントを 1 つずつ直列に取得するため、
タイムフリーや聞き逃し番組（数百〜数千セグメント）の録音に時間がかかる。
このモジュールは配信されたセグメントのバイナリをそのまま並列取得して
ローカルプレイリストに組み替えることで、録音品質を一切落とさずに
録音時間を大幅に短縮する。
"""

from __future__ import annotations

import logging
import re
import shutil
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from aircheck.core.netutil import (
    compute_retry_delay,
    is_retryable_status,
    same_origin,
    validate_public_http_url,
)

logger = logging.getLogger(__name__)

DEFAULT_MAX_WORKERS = 6
SEGMENT_RETRY_COUNT = 2
SEGMENT_TIMEOUT_SEC = 15.0
PROGRESS_INTERVAL_SEC = 0.2
DURATION_MARGIN_SEC = 10.0
MAX_SEGMENTS = 10_000
MAX_SEGMENT_BYTES = 20 * 1024 * 1024
STREAM_CHUNK_BYTES = 65536

_EXTINF_DURATION_RE = re.compile(r"#EXTINF:\s*([0-9]+(?:\.[0-9]+)?)")
_BANDWIDTH_RE = re.compile(r"BANDWIDTH=(\d+)")
_SAFE_SUFFIX_RE = re.compile(r"\.[a-zA-Z0-9]{1,5}")
_UNSUPPORTED_MEDIA_TAGS = (
    "#EXT-X-MAP:",
    "#EXT-X-BYTERANGE:",
    "#EXT-X-DISCONTINUITY",
    "#EXT-X-GAP",
    "#EXT-X-I-FRAMES-ONLY",
)


@dataclass(slots=True)
class PrefetchProgress:
    """並列ダウンロード中の進捗情報。"""

    completed_segments: int
    total_segments: int
    downloaded_bytes: int
    downloaded_seconds: float
    elapsed_seconds: float


@dataclass(slots=True)
class PrefetchResult:
    """並列ダウンロードの結果。"""

    playlist_path: Path
    temp_dir: Path
    segment_count: int
    total_bytes: int


def format_seconds_hms(seconds: float) -> str:
    """秒数を HH:MM:SS.xx 形式に整形する。"""
    total = max(0.0, seconds)
    hours = int(total // 3600)
    minutes = int((total % 3600) // 60)
    secs = total % 60
    return f"{hours:02d}:{minutes:02d}:{secs:05.2f}"


def format_size_kb(num_bytes: int) -> str:
    """バイト数を ffmpeg 風の kB 表記に整形する。"""
    return f"{max(0, num_bytes) // 1024}kB"


def _select_best_variant(master_text: str, base_url: str) -> str | None:
    """マスタープレイリストから最大帯域幅（最高品質）のバリアント URL を選ぶ。"""
    lines = [ln.strip() for ln in master_text.splitlines() if ln.strip()]
    best_bw = -1
    best_url: str | None = None
    for i, line in enumerate(lines):
        if line.startswith("#EXT-X-STREAM-INF"):
            m = _BANDWIDTH_RE.search(line)
            bw = int(m.group(1)) if m else 0
            if i + 1 < len(lines) and not lines[i + 1].startswith("#"):
                candidate = urljoin(base_url, lines[i + 1])
                if bw > best_bw:
                    best_bw = bw
                    best_url = candidate
    return best_url


def _parse_vod_segments(
    playlist_text: str,
    base_url: str | None,
    duration_sec: int | None = None,
) -> list[tuple[str, str, float]] | None:
    """VOD プレイリストから (extinf_line, segment_url, duration) の一覧を抽出する。

    暗号化プレイリストやライブプレイリスト（#EXT-X-ENDLIST なし）、
    またはリモート URL を含まない場合は None を返し、ffmpeg の直接処理に委ねる。
    """
    lines = [ln.strip() for ln in playlist_text.splitlines() if ln.strip()]
    if "#EXT-X-ENDLIST" not in lines:
        return None
    if any(ln.startswith("#EXT-X-KEY") and "METHOD=NONE" not in ln for ln in lines):
        return None
    if any(ln.startswith(_UNSUPPORTED_MEDIA_TAGS) for ln in lines):
        return None

    segments: list[tuple[str, str, float]] = []
    acc_sec = 0.0
    limit_sec = (duration_sec + DURATION_MARGIN_SEC) if (duration_sec and duration_sec > 0) else None
    pending_extinf: str | None = None
    pending_dur = 0.0

    for line in lines:
        if line.startswith("#EXTINF"):
            pending_extinf = line
            m = _EXTINF_DURATION_RE.match(line)
            pending_dur = float(m.group(1)) if m else 0.0
        elif not line.startswith("#") and pending_extinf is not None:
            url = urljoin(base_url, line) if base_url else line
            try:
                safe_url = validate_public_http_url(url)
            except ValueError:
                return None
            segments.append((pending_extinf, safe_url, pending_dur))
            acc_sec += pending_dur
            pending_extinf = None
            if limit_sec is not None and acc_sec >= limit_sec:
                break

    return segments if (segments and len(segments) <= MAX_SEGMENTS) else None


def _segment_suffix(url: str) -> str:
    """セグメント URL の拡張子を返す（安全な形式以外は .ts）。"""
    path = urlparse(url).path
    suffix = Path(path).suffix
    return suffix if _SAFE_SUFFIX_RE.fullmatch(suffix) else ".ts"


def _headers_for_url(
    target_url: str,
    origin_url: str | None,
    headers: dict[str, str] | None,
) -> dict[str, str] | None:
    """認証ヘッダを同一オリジン（scheme/host/port）へのリクエストに限定し、漏洩を防ぐ。"""
    if not headers or not origin_url:
        return None
    if "://" in origin_url:
        return headers if same_origin(target_url, origin_url) else None
    return headers if urlparse(target_url).hostname == origin_url else None


def _download_one(
    client: httpx.Client,
    url: str,
    dest: Path,
    headers: dict[str, str] | None,
    cancel_event: threading.Event,
    abort_event: threading.Event | None = None,
) -> int:
    """1 セグメントをストリーミングダウンロードして保存する。一時エラー時はバックオフ付きリトライ。"""
    def _is_stopped() -> bool:
        return cancel_event.is_set() or (abort_event is not None and abort_event.is_set())

    last_exc: Exception | None = None
    for attempt in range(SEGMENT_RETRY_COUNT + 1):
        if _is_stopped():
            return 0
        try:
            written = 0
            with client.stream("GET", url, headers=headers) as resp:
                resp.raise_for_status()
                cl_raw = resp.headers.get("content-length")
                if cl_raw and cl_raw.isdigit() and int(cl_raw) > MAX_SEGMENT_BYTES:
                    raise ValueError(f"セグメントサイズが上限を超えています: {cl_raw} bytes")
                with dest.open("wb") as fh:
                    for chunk in resp.iter_bytes(STREAM_CHUNK_BYTES):
                        if _is_stopped():
                            return 0
                        written += len(chunk)
                        if written > MAX_SEGMENT_BYTES:
                            raise ValueError(f"セグメントサイズが上限を超えています: {written} bytes")
                        fh.write(chunk)
            return written
        except ValueError:
            dest.unlink(missing_ok=True)
            raise
        except httpx.HTTPStatusError as exc:
            dest.unlink(missing_ok=True)
            last_exc = exc
            if not is_retryable_status(exc.response.status_code):
                raise
            if attempt < SEGMENT_RETRY_COUNT and not _is_stopped():
                delay = compute_retry_delay(attempt, exc.response.headers.get("retry-after"), base=0.3, cap=5.0)
                if cancel_event.wait(timeout=delay):
                    return 0
        except httpx.HTTPError as exc:
            dest.unlink(missing_ok=True)
            last_exc = exc
            if attempt < SEGMENT_RETRY_COUNT and not _is_stopped():
                delay = compute_retry_delay(attempt, base=0.2, cap=3.0)
                if cancel_event.wait(timeout=delay):
                    return 0
    assert last_exc is not None, "segment retry loop must attempt at least once"
    raise last_exc


def _load_playlist_text(
    http: httpx.Client,
    stream_url: str,
    headers: dict[str, str] | None,
) -> tuple[str, str | None, str | None] | None:
    """プレイリスト本文・基準 URL・オリジン URL を取得する（マスターなら最高帯域バリアントを解決）。"""
    if not stream_url.startswith(("http://", "https://")):
        local_path = Path(stream_url)
        if not local_path.is_file():
            return None
        return local_path.read_text(encoding="utf-8"), None, None

    try:
        validate_public_http_url(stream_url)
    except ValueError as exc:
        logger.warning("安全でないプレイリスト URL を拒否しました: %s", exc)
        return None

    origin_url = stream_url
    try:
        resp = http.get(stream_url, headers=headers)
        resp.raise_for_status()
    except httpx.HTTPError as exc:
        logger.warning("プレイリストの先読み取得に失敗したため通常録音に切り替えます: %s", exc)
        return None

    playlist_text = resp.text
    base_url = str(resp.url)
    if "#EXT-X-STREAM-INF" in playlist_text:
        variant_url = _select_best_variant(playlist_text, base_url)
        if not variant_url:
            return None
        try:
            validate_public_http_url(variant_url)
        except ValueError as exc:
            logger.warning("安全でないバリアント URL を拒否しました: %s", exc)
            return None
        try:
            vresp = http.get(variant_url, headers=_headers_for_url(variant_url, origin_url, headers))
            vresp.raise_for_status()
        except httpx.HTTPError as exc:
            logger.warning("メディアプレイリストの取得に失敗したため通常録音に切り替えます: %s", exc)
            return None
        playlist_text = vresp.text
        base_url = str(vresp.url)
    return playlist_text, base_url, origin_url


def _download_segments(
    http: httpx.Client,
    segments: list[tuple[str, str, float]],
    temp_dir: Path,
    *,
    origin_url: str | None,
    headers: dict[str, str] | None,
    max_workers: int,
    cancel: threading.Event,
    on_progress: Callable[[PrefetchProgress], None] | None,
) -> tuple[list[tuple[str, Path]], int] | None:
    """全セグメントを並列ダウンロードし、(ローカルエントリ一覧, 合計バイト数) を返す。キャンセル時は None。"""
    started_at = time.monotonic()
    total = len(segments)
    total_bytes = 0
    completed = 0
    downloaded_sec = 0.0
    last_emit = 0.0
    local_entries: list[tuple[str, Path]] = []
    tasks: list[tuple[str, Path, float]] = []

    for idx, (extinf, url, dur) in enumerate(segments):
        dest = temp_dir / f"seg_{idx:05d}{_segment_suffix(url)}"
        local_entries.append((extinf, dest))
        tasks.append((url, dest, dur))

    abort = threading.Event()
    workers = min(max_workers, total)
    pool = ThreadPoolExecutor(max_workers=workers)
    future_map = {
        pool.submit(
            _download_one,
            http,
            url,
            dest,
            _headers_for_url(url, origin_url, headers),
            cancel,
            abort,
        ): dur
        for url, dest, dur in tasks
    }
    aborted = False
    try:
        for fut in as_completed(future_map):
            if cancel.is_set():
                aborted = True
                abort.set()
                for f in future_map:
                    f.cancel()
                return None
            total_bytes += fut.result()
            completed += 1
            downloaded_sec += future_map[fut]
            now = time.monotonic()
            if on_progress and (completed == total or (now - last_emit) >= PROGRESS_INTERVAL_SEC):
                last_emit = now
                on_progress(
                    PrefetchProgress(
                        completed_segments=completed,
                        total_segments=total,
                        downloaded_bytes=total_bytes,
                        downloaded_seconds=downloaded_sec,
                        elapsed_seconds=max(0.01, now - started_at),
                    )
                )
    except Exception:
        aborted = True
        abort.set()
        for f in future_map:
            f.cancel()
        raise
    finally:
        pool.shutdown(wait=not aborted, cancel_futures=True)
    return local_entries, total_bytes


def _write_local_playlist(
    temp_dir: Path,
    local_entries: list[tuple[str, Path]],
    segments: list[tuple[str, str, float]],
) -> Path:
    """ダウンロード済みセグメントを参照するローカル VOD .m3u8 を書き出す。"""
    max_dur = max(1, int(max(dur for _, _, dur in segments)) + 1)
    body = "".join(f"{extinf}\n{dest.name}\n" for extinf, dest in local_entries)
    local_m3u8 = temp_dir / "playlist.m3u8"
    local_m3u8.write_text(
        f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:{max_dur}\n"
        "#EXT-X-PLAYLIST-TYPE:VOD\n#EXT-X-MEDIA-SEQUENCE:0\n"
        f"{body}#EXT-X-ENDLIST\n",
        encoding="utf-8",
    )
    return local_m3u8


def prefetch_hls_vod(
    stream_url: str,
    *,
    headers: dict[str, str] | None = None,
    duration_sec: int | None = None,
    max_workers: int = DEFAULT_MAX_WORKERS,
    cancel_event: threading.Event | None = None,
    on_progress: Callable[[PrefetchProgress], None] | None = None,
    client: httpx.Client | None = None,
) -> PrefetchResult | None:
    """VOD HLS プレイリストのセグメントを並列ダウンロードし、ローカル .m3u8 を返す。

    対象外（ライブ・暗号化・ローカルセグメントのみ・取得失敗）の場合は None を返し、
    呼び出し元が従来の ffmpeg 直接読み込みへフォールバックできるようにする。

    Args:
        stream_url: ローカル .m3u8 パスまたはリモート .m3u8 URL。
        headers: HTTP リクエストヘッダ。
        duration_sec: 録音秒数上限（指定時は必要区間のみ取得）。
        max_workers: 並列ダウンロード数。
        cancel_event: キャンセル通知用イベント。
        on_progress: 進捗コールバック。
        client: テスト・再利用用の httpx.Client。

    Returns:
        成功時は PrefetchResult、対象外またはキャンセル時は None。
    """
    cancel = cancel_event or threading.Event()
    owns_client = client is None
    initial_origin = stream_url if stream_url.startswith(("http://", "https://")) else None

    def _guard_request(request: httpx.Request) -> None:
        target = str(request.url)
        validate_public_http_url(target)
        if initial_origin and not same_origin(target, initial_origin):
            for hdr_name in list(request.headers.keys()):
                if hdr_name.lower() in ("x-radiko-authtoken", "x-radiko-areaid", "authorization"):
                    del request.headers[hdr_name]

    http = client or httpx.Client(
        timeout=SEGMENT_TIMEOUT_SEC,
        follow_redirects=True,
        event_hooks={"request": [_guard_request]},
        limits=httpx.Limits(
            max_connections=max_workers + 4,
            max_keepalive_connections=max_workers,
        ),
    )

    try:
        loaded = _load_playlist_text(http, stream_url, headers)
        if loaded is None:
            return None
        playlist_text, base_url, origin_url = loaded

        segments = _parse_vod_segments(playlist_text, base_url, duration_sec=duration_sec)
        if not segments:
            return None

        temp_dir = Path(tempfile.mkdtemp(prefix="aircheck-seg-"))
        try:
            downloaded = _download_segments(
                http,
                segments,
                temp_dir,
                origin_url=origin_url,
                headers=headers,
                max_workers=max_workers,
                cancel=cancel,
                on_progress=on_progress,
            )
            if downloaded is None:
                shutil.rmtree(temp_dir, ignore_errors=True)
                return None
            local_entries, total_bytes = downloaded
            local_m3u8 = _write_local_playlist(temp_dir, local_entries, segments)
            return PrefetchResult(
                playlist_path=local_m3u8,
                temp_dir=temp_dir,
                segment_count=len(segments),
                total_bytes=total_bytes,
            )
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise
    finally:
        if owns_client:
            http.close()
