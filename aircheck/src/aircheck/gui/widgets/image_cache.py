from __future__ import annotations

import hashlib
import logging
import time
from collections import OrderedDict
from pathlib import Path

import httpx
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QPixmap

from aircheck import __version__
from aircheck.core.netutil import validate_public_http_url

logger = logging.getLogger(__name__)

# 局ロゴの更新を反映するため、ディスクキャッシュは 7 日で取り直す
CACHE_TTL_SEC = 7 * 24 * 60 * 60
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_MEMORY_CACHE_ITEMS = 150
NEGATIVE_CACHE_TTL_SEC = 300.0
IMAGE_FETCH_WORKERS = 4
STREAM_CHUNK_BYTES = 65536

# 画像取得ではブラウザを装わず、アプリ名と HTTP ライブラリ名を名乗る
# （img.nhk.jp は古い Chrome を名乗る UA を 403 で拒否する。2026-11 確認）
USER_AGENT = f"AirCheck/{__version__} python-httpx/{httpx.__version__}"


class _ImageFetchSignals(QObject):
    loaded = Signal(str, bytes)
    failed = Signal(str)
    finished = Signal(str)


class _ImageFetchTask(QRunnable):
    def __init__(self, url: str, cache_path: Path, client: httpx.Client | None = None) -> None:
        super().__init__()
        self.url = url
        self.cache_path = cache_path
        self._client = client
        self.signals = _ImageFetchSignals()

    def run(self) -> None:
        try:
            cached = self._read_cache()
            if cached is not None and self._is_fresh():
                self.signals.loaded.emit(self.url, cached)
                return
            if not self._fetch():
                if cached:
                    # 取り直しに失敗した場合は期限切れのキャッシュで表示を続ける
                    self.signals.loaded.emit(self.url, cached)
                else:
                    self.signals.failed.emit(self.url)
        except Exception:
            # ワーカースレッド内の例外は呼び出し元へ伝播しないため、ここで記録する
            logger.exception("画像の取得に失敗しました: %s", self.url)
            self.signals.failed.emit(self.url)
        finally:
            self.signals.finished.emit(self.url)

    def _read_cache(self) -> bytes | None:
        """ディスクキャッシュを読む。無い・空・上限超過の場合は None。"""
        if not self.cache_path.exists():
            return None
        try:
            if self.cache_path.stat().st_size > MAX_IMAGE_BYTES:
                self.cache_path.unlink(missing_ok=True)
                return None
            return self.cache_path.read_bytes() or None
        except OSError:
            return None

    def _is_fresh(self) -> bool:
        """キャッシュが有効期限（CACHE_TTL_SEC）内かどうか。"""
        try:
            return (time.time() - self.cache_path.stat().st_mtime) < CACHE_TTL_SEC
        except OSError:
            return False

    def _fetch(self) -> bool:
        """画像をストリーミングダウンロードしてキャッシュに保存し、loaded を発行する。

        Returns:
            取得に成功した場合は True。
        """
        def _do_stream(http: httpx.Client) -> bool:
            with http.stream("GET", self.url) as resp:
                if resp.status_code != 200:
                    logger.warning("画像の取得に失敗しました（HTTP %s）: %s", resp.status_code, self.url)
                    return False
                cl_raw = resp.headers.get("content-length")
                if cl_raw and cl_raw.isdigit() and int(cl_raw) > MAX_IMAGE_BYTES:
                    logger.warning("画像サイズが上限を超えているため破棄します: %s", self.url)
                    return False
                buf = bytearray()
                for chunk in resp.iter_bytes(STREAM_CHUNK_BYTES):
                    buf.extend(chunk)
                    if len(buf) > MAX_IMAGE_BYTES:
                        logger.warning("画像サイズが上限を超えているため破棄します: %s", self.url)
                        return False
                if not buf:
                    return False
                data = bytes(buf)
                try:
                    self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_path.write_bytes(data)
                except OSError as exc:
                    logger.warning("画像キャッシュの書き込みに失敗しました %s: %s", self.cache_path, exc)
                self.signals.loaded.emit(self.url, data)
                return True

        try:
            if self._client is not None:
                return _do_stream(self._client)
            with httpx.Client(
                timeout=10.0,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as temp_client:
                return _do_stream(temp_client)
        except (httpx.HTTPError, ValueError) as exc:
            logger.warning("画像の取得に失敗しました: %s: %s", self.url, exc)
            return False


class ImageLoader(QObject):
    """Asynchronous remote image fetcher with LRU in-memory cache, disk cache, and dedicated thread pool."""

    image_ready = Signal(str, QPixmap)

    def __init__(self, cache_dir: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache_dir = cache_dir or (Path.home() / ".config" / "aircheck" / "cache" / "images")
        self._memory: OrderedDict[str, QPixmap] = OrderedDict()
        self._failed_until: dict[str, float] = {}
        self._in_flight: set[str] = set()
        self._tasks: set[_ImageFetchTask] = set()
        self._closed = False
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(IMAGE_FETCH_WORKERS)
        self._http: httpx.Client | None = None
        self._purge_expired_disk_cache()

    def _get_http_client(self) -> httpx.Client:
        if self._http is None:
            def _guard_url(request: httpx.Request) -> None:
                validate_public_http_url(str(request.url))

            self._http = httpx.Client(
                timeout=10.0,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
                event_hooks={"request": [_guard_url]},
                limits=httpx.Limits(
                    max_connections=IMAGE_FETCH_WORKERS + 2,
                    max_keepalive_connections=IMAGE_FETCH_WORKERS,
                ),
            )
        return self._http

    def _purge_expired_disk_cache(self) -> None:
        """期限切れの古いディスクキャッシュを削除し、無制限の肥大化を防ぐ。"""
        if not self._cache_dir.is_dir():
            return
        cutoff = time.time() - CACHE_TTL_SEC
        try:
            for path in self._cache_dir.glob("*.img"):
                try:
                    if path.is_file() and path.stat().st_mtime < cutoff:
                        path.unlink(missing_ok=True)
                except OSError:
                    continue
        except OSError:
            pass

    def close(self) -> None:
        """進行中の画像タスクを待機し、HTTP クライアントを閉じる。"""
        self._closed = True
        if hasattr(self._pool, "clear"):
            self._pool.clear()
        if hasattr(self._pool, "waitForDone"):
            self._pool.waitForDone(1500)
        if self._http is not None:
            try:
                self._http.close()
            except Exception:
                pass
            self._http = None

    def _cache_path_for(self, url: str) -> Path:
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        return self._cache_dir / f"{digest}.img"

    def _put_memory(self, url: str, pix: QPixmap) -> None:
        self._memory[url] = pix
        self._memory.move_to_end(url)
        while len(self._memory) > MAX_MEMORY_CACHE_ITEMS:
            self._memory.popitem(last=False)

    def get_cached(self, url: str) -> QPixmap | None:
        pix = self._memory.get(url)
        if pix is not None:
            self._memory.move_to_end(url)
        return pix

    def request(self, url: str) -> QPixmap | None:
        """Return cached pixmap immediately if available, else fetch asynchronously."""
        if self._closed or not url:
            return None
        try:
            safe_url = validate_public_http_url(url)
        except ValueError:
            return None

        cached = self.get_cached(safe_url)
        if cached is not None:
            return cached

        failed_until = self._failed_until.get(safe_url)
        if failed_until is not None:
            if time.monotonic() < failed_until:
                return None
            self._failed_until.pop(safe_url, None)

        if safe_url in self._in_flight:
            return None

        self._in_flight.add(safe_url)
        cache_path = self._cache_path_for(safe_url)
        task = _ImageFetchTask(safe_url, cache_path, self._get_http_client())
        self._tasks.add(task)

        def _on_loaded(loaded_url: str, data: bytes) -> None:
            if self._closed:
                return
            pix = QPixmap()
            if pix.loadFromData(data):
                self._failed_until.pop(loaded_url, None)
                self._put_memory(loaded_url, pix)
                self.image_ready.emit(loaded_url, pix)
            else:
                logger.warning("画像データのデコードに失敗したためキャッシュを削除します: %s", loaded_url)
                cache_path.unlink(missing_ok=True)
                self._failed_until[loaded_url] = time.monotonic() + NEGATIVE_CACHE_TTL_SEC

        def _on_failed(failed_url: str) -> None:
            if self._closed:
                return
            self._failed_until[failed_url] = time.monotonic() + NEGATIVE_CACHE_TTL_SEC

        def _on_finished(done_url: str) -> None:
            self._in_flight.discard(done_url)
            self._tasks.discard(task)

        task.signals.loaded.connect(_on_loaded)
        task.signals.failed.connect(_on_failed)
        task.signals.finished.connect(_on_finished)
        self._pool.start(task)
        return None
