"""キャッシュ処理の共通ユーティリティ."""

import json
import logging
import time
from pathlib import Path
from typing import Generic, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class CacheEntry(Generic[T]):
    """キャッシュエントリの基本構造."""

    def __init__(
        self,
        path: Path,
        data_key: str,
        ttl_seconds: int,
        schema_version: int = 1,
    ):
        """
        Args:
            path: キャッシュファイルのパス
            data_key: JSON 内のデータキー（例：'programs', 'episodes'）
            ttl_seconds: キャッシュの有効秒数
            schema_version: スキーマバージョン
        """
        self.path = path
        self.data_key = data_key
        self.ttl_seconds = ttl_seconds
        self.schema_version = schema_version

    def _load_json(self) -> dict | None:
        """JSON ファイルを読み込む."""
        if not self.path.exists():
            logger.debug(f"キャッシュファイルが存在しません: {self.path}")
            return None

        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except OSError as e:
            logger.debug(f"キャッシュ読み込みエラー: {self.path} ({e})")
            return None
        except json.JSONDecodeError as e:
            logger.debug(f"キャッシュの JSON デコードエラー: {self.path} ({e})")
            return None

    def _validate_cache(self, payload: dict) -> bool:
        """キャッシュの妥当性を検証."""
        if not isinstance(payload, dict):
            logger.debug(f"キャッシュペイロードが辞書ではありません: {self.path}")
            return False

        if payload.get("schema_version") != self.schema_version:
            logger.debug(
                f"キャッシュスキーマバージョン不一致: {self.path} "
                f"(期待: {self.schema_version})"
            )
            return False

        fetched_at = payload.get("fetched_at")
        if isinstance(fetched_at, bool) or not isinstance(fetched_at, (int, float)):
            logger.debug(f"キャッシュタイムスタンプが無効です: {self.path}")
            return False

        if time.time() - float(fetched_at) > self.ttl_seconds:
            logger.debug(f"キャッシュが期限切れです: {self.path}")
            return False

        return True

    def load(self) -> list[dict] | None:
        """キャッシュを読み込む.

        Returns:
            キャッシュデータのリスト。キャッシュが無い、古い、破損している場合は None。
        """
        payload = self._load_json()
        if payload is None or not self._validate_cache(payload):
            return None

        items = payload.get(self.data_key)
        if not isinstance(items, list):
            logger.debug(f"キャッシュアイテムがリストではありません: {self.path}")
            return None

        return [item for item in items if isinstance(item, dict)]

    def save(self, data: list[dict], metadata: dict | None = None) -> bool:
        """キャッシュを保存する.

        Args:
            data: 保存するデータリスト
            metadata: 追加メタデータ

        Returns:
            保存成功時 True
        """
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)

            payload = {
                "schema_version": self.schema_version,
                "fetched_at": time.time(),
                self.data_key: data,
            }
            if metadata:
                payload.update(metadata)

            # アトミックライト（一時ファイル + rename）
            tmp_path = self.path.with_suffix(".tmp")
            tmp_path.write_text(json.dumps(payload), encoding="utf-8")
            tmp_path.replace(self.path)

            logger.debug(f"キャッシュを保存しました: {self.path.name} ({len(data)} 件)")
            return True

        except OSError as e:
            logger.warning(f"キャッシュ保存エラー: {self.path} ({e})")
            return False

    def clear(self) -> bool:
        """キャッシュを削除する."""
        try:
            if self.path.exists():
                self.path.unlink()
                logger.debug(f"キャッシュを削除しました: {self.path.name}")
            return True
        except OSError as e:
            logger.warning(f"キャッシュ削除エラー: {self.path} ({e})")
            return False


def clear_cache_dir(cache_dir: Path) -> int:
    """ディレクトリ内の全キャッシュファイルを削除.

    Args:
        cache_dir: キャッシュディレクトリ

    Returns:
        削除したファイル数
    """
    if not cache_dir.exists():
        logger.debug(f"キャッシュディレクトリが存在しません: {cache_dir}")
        return 0

    removed = 0
    for pattern in ("*.json", "*.tmp"):
        for path in cache_dir.glob(pattern):
            if not path.is_file():
                continue
            try:
                path.unlink()
                logger.debug(f"キャッシュファイル削除: {path.name}")
                removed += 1
            except OSError as e:
                logger.warning(f"キャッシュ削除失敗: {path} ({e})")

    return removed
