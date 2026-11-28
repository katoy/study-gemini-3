from __future__ import annotations

import hashlib
import logging
import time
from pathlib import Path

import httpx
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal
from PySide6.QtGui import QPixmap

from aircheck import __version__

logger = logging.getLogger(__name__)

# 局ロゴの更新を反映するため、ディスクキャッシュは 7 日で取り直す
CACHE_TTL_SEC = 7 * 24 * 60 * 60
MAX_IMAGE_BYTES = 10 * 1024 * 1024

# 画像取得ではブラウザを装わず、アプリ名と HTTP ライブラリ名を名乗る
# （img.nhk.jp は古い Chrome を名乗る UA を 403 で拒否する。2026-11 確認）
USER_AGENT = f"AirCheck/{__version__} python-httpx/{httpx.__version__}"


class _ImageFetchSignals(QObject):
    loaded = Signal(str, bytes)
    finished = Signal(str)


class _ImageFetchTask(QRunnable):
    def __init__(self, url: str, cache_path: Path) -> None:
        super().__init__()
        self.url = url
        self.cache_path = cache_path
        self.signals = _ImageFetchSignals()

    def run(self) -> None:
        try:
            cached = self._read_cache()
            if cached is not None and self._is_fresh():
                self.signals.loaded.emit(self.url, cached)
                return
            if not self._fetch() and cached:
                # 取り直しに失敗した場合は期限切れのキャッシュで表示を続ける
                self.signals.loaded.emit(self.url, cached)
        except Exception:
            # ワーカースレッド内の例外は呼び出し元へ伝播しないため、ここで記録する
            logger.exception("画像の取得に失敗しました: %s", self.url)
        finally:
            self.signals.finished.emit(self.url)

    def _read_cache(self) -> bytes | None:
        """ディスクキャッシュを読む。無い・空の場合は None。"""
        if not self.cache_path.exists():
            return None
        return self.cache_path.read_bytes() or None

    def _is_fresh(self) -> bool:
        """キャッシュが有効期限（CACHE_TTL_SEC）内かどうか。"""
        return (time.time() - self.cache_path.stat().st_mtime) < CACHE_TTL_SEC

    def _fetch(self) -> bool:
        """画像をダウンロードしてキャッシュに保存し、loaded を発行する。

        Returns:
            取得に成功した場合は True。
        """
        try:
            with httpx.Client(
                timeout=10.0,
                follow_redirects=True,
                headers={"User-Agent": USER_AGENT},
            ) as client:
                resp = client.get(self.url)
                if resp.status_code == 200 and resp.content:
                    if len(resp.content) > MAX_IMAGE_BYTES:
                        logger.warning("画像サイズが上限を超えているため破棄します: %s", self.url)
                        return False
                    try:
                        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                        self.cache_path.write_bytes(resp.content)
                    except OSError as exc:
                        logger.warning("画像キャッシュの書き込みに失敗しました %s: %s", self.cache_path, exc)
                    self.signals.loaded.emit(self.url, resp.content)
                    return True
                logger.warning("画像の取得に失敗しました（HTTP %s）: %s", resp.status_code, self.url)
                return False
        except httpx.HTTPError as exc:
            logger.warning("画像の取得に失敗しました: %s: %s", self.url, exc)
            return False


class ImageLoader(QObject):
    """Asynchronous remote image fetcher with in-memory and disk cache."""

    image_ready = Signal(str, QPixmap)

    def __init__(self, cache_dir: Path | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._cache_dir = cache_dir or (Path.home() / ".config" / "aircheck" / "cache" / "images")
        self._memory: dict[str, QPixmap] = {}
        self._in_flight: set[str] = set()
        self._tasks: set[_ImageFetchTask] = set()
        self._pool = QThreadPool.globalInstance()

    def get_cached(self, url: str) -> QPixmap | None:
        return self._memory.get(url)

    def request(self, url: str) -> QPixmap | None:
        """Return cached pixmap immediately if available, else fetch asynchronously."""
        if not url or not url.startswith(("http://", "https://")):
            return None
        cached = self._memory.get(url)
        if cached is not None:
            return cached

        if url in self._in_flight:
            return None

        self._in_flight.add(url)
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        cache_path = self._cache_dir / f"{digest}.img"
        task = _ImageFetchTask(url, cache_path)
        self._tasks.add(task)

        def _on_loaded(loaded_url: str, data: bytes) -> None:
            pix = QPixmap()
            if pix.loadFromData(data):
                self._memory[loaded_url] = pix
                self.image_ready.emit(loaded_url, pix)

        def _on_finished(done_url: str) -> None:
            self._in_flight.discard(done_url)
            self._tasks.discard(task)

        task.signals.loaded.connect(_on_loaded)
        task.signals.finished.connect(_on_finished)
        self._pool.start(task)
        return None
