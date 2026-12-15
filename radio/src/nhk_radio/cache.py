"""Cache helpers for program and episode data."""

import functools
import json
import logging
import time
from dataclasses import asdict, fields
from pathlib import Path

from . import _io
from .config import (
    _episode_cache_dir,
    _program_cache_dir,
)
from .constants import CACHE_TTL_SECONDS
from .text import _format_episode_date, _format_onair_date, _safe_name
from .types import Episode, Program

logger = logging.getLogger(__name__)

# 破壊的変更 (フィールド削除・型変更) 時にインクリメントして旧キャッシュを無効化する。
# フィールド追加は _filter_dataclass_kwargs 側で吸収されるため、バージョンを上げる必要はない。
CACHE_SCHEMA_VERSION = 1


@functools.cache
def _dataclass_field_names(cls) -> frozenset[str]:
    """dataclass フィールド名のセットをキャッシュして返す。"""
    return frozenset(f.name for f in fields(cls))


def _filter_dataclass_kwargs(cls, data: dict) -> dict:
    """dataclass のフィールドに存在するキーだけ残す。旧キャッシュとの互換性維持用。"""
    valid_keys = _dataclass_field_names(cls)
    return {k: v for k, v in data.items() if k in valid_keys}


def _program_cache_path(genre: str | None) -> Path:
    return _program_cache_dir() / f"{_safe_name(genre or 'all')}.json"


def _load_json_ttl_cache(
    cache_path: Path, data_key: str, ttl_seconds: int
) -> list[dict] | None:
    """JSON キャッシュを読み込む共通ヘルパー。

    TTL 切れ・破損・スキーマバージョン不一致の場合は None を返す (= 再取得を促す)。
    """
    if not cache_path.exists():
        return None
    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except OSError as e:
        logger.debug(f"キャッシュファイルの読み込みエラー: {cache_path} ({e})")
        return None
    except json.JSONDecodeError as e:
        logger.debug(f"キャッシュファイルの JSON デコードエラー: {cache_path} ({e})")
        return None
    if not isinstance(payload, dict):
        logger.debug(f"キャッシュペイロードが辞書ではありません: {cache_path}")
        return None
    # スキーマバージョン不一致 (旧フォーマット含む) は破棄して再取得
    if payload.get("schema_version") != CACHE_SCHEMA_VERSION:
        logger.debug(
            f"キャッシュスキーマバージョン不一致: {cache_path} (期待: {CACHE_SCHEMA_VERSION})"
        )
        return None
    fetched_at = payload.get("fetched_at")
    items = payload.get(data_key)
    # bool は int の派生なので明示除外 (fetched_at=True が通過しないように)
    if isinstance(fetched_at, bool) or not isinstance(fetched_at, (int, float)):
        logger.debug(f"キャッシュタイムスタンプが無効です: {cache_path}")
        return None
    if not isinstance(items, list):
        logger.debug(f"キャッシュアイテムがリストではありません: {cache_path}")
        return None
    if time.time() - float(fetched_at) > ttl_seconds:
        logger.debug(f"キャッシュが期限切れです: {cache_path}")
        return None
    return [item for item in items if isinstance(item, dict)]


def _load_dataclass_list[T](
    cache_path: Path, data_key: str, cls: type[T], ttl_seconds: int, label: str
) -> list[T] | None:
    """JSON キャッシュを読み込み、各要素を dataclass に戻す。

    Args:
        cache_path: キャッシュファイルのパス。
        data_key: 要素の一覧を入れたキー。
        cls: 要素を戻す先の dataclass。
        ttl_seconds: キャッシュの有効秒数。
        label: 復元に失敗したときのログに使う、キャッシュの名前。

    Returns:
        復元した一覧。キャッシュが無い、古い、壊れている、または要素を復元できないときは None。
    """
    items = _load_json_ttl_cache(cache_path, data_key, ttl_seconds)
    if items is None:
        return None
    try:
        return [cls(**_filter_dataclass_kwargs(cls, item)) for item in items]
    except (TypeError, ValueError) as e:
        logger.debug(f"{label}の復元に失敗: {e}")
        return None


def _save_json_cache(cache_path: Path, payload: dict) -> None:
    """スキーマバージョンを付与してアトミックにキャッシュを書き込む。

    一時ファイルへ書き込んだ後に rename するため、書き込み中プロセスが終了しても
    キャッシュが破損しない。
    """
    payload_with_version = {"schema_version": CACHE_SCHEMA_VERSION, **payload}
    _io.atomic_write_json(cache_path, payload_with_version, indent=None)


def load_program_cache(
    genre: str | None, ttl_seconds: int = CACHE_TTL_SECONDS
) -> list[Program] | None:
    result = _load_dataclass_list(
        _program_cache_path(genre), "programs", Program, ttl_seconds, "番組キャッシュ"
    )
    if result is not None:
        logger.debug(
            f"番組キャッシュから読み込み: {len(result)} 件 (ジャンル: {genre or '全て'})"
        )
    return result


def save_program_cache(genre: str | None, programs: list[Program]) -> None:
    logger.debug(
        f"番組キャッシュを保存: {len(programs)} 件 (ジャンル: {genre or '全て'})"
    )
    program_dicts = []
    for p in programs:
        d = asdict(p)
        d["display_date"] = _format_onair_date(str(p.onair_date or ""))
        program_dicts.append(d)
    _save_json_cache(
        _program_cache_path(genre),
        {"fetched_at": time.time(), "genre": genre, "programs": program_dicts},
    )


def _clear_cache_dir(cache_dir: Path) -> int:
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
                logger.debug(f"キャッシュファイルを削除: {path.name}")
            except OSError as e:
                logger.warning(f"キャッシュ削除に失敗: {path} ({e})")
                continue
            removed += 1
    return removed


def clear_program_cache() -> int:
    logger.info("番組キャッシュをクリア中...")
    removed = _clear_cache_dir(_program_cache_dir())
    logger.info(f"番組キャッシュをクリアしました: {removed} 件")
    return removed


def _episode_cache_path(program: Program) -> Path:
    return (
        _episode_cache_dir()
        / f"{_safe_name(program.site_id)}_{_safe_name(program.corner_id)}.json"
    )


def load_episode_cache(
    program: Program, ttl_seconds: int = CACHE_TTL_SECONDS
) -> list[Episode] | None:
    result = _load_dataclass_list(
        _episode_cache_path(program),
        "episodes",
        Episode,
        ttl_seconds,
        "エピソードキャッシュ",
    )
    if result is not None:
        logger.debug(
            f"エピソードキャッシュから読み込み: {len(result)} 件 ({program.display_title})"
        )
    return result


def save_episode_cache(program: Program, episodes: list[Episode]) -> None:
    logger.debug(
        f"エピソードキャッシュを保存: {len(episodes)} 件 ({program.display_title})"
    )
    episode_dicts = []
    for e in episodes:
        d = asdict(e)
        # JST で作った表示日付を、UTC の upload_date から作り直して上書きしない (L1)
        d["display_date"] = e.display_date or _format_episode_date(str(e.date or ""))
        episode_dicts.append(d)
    _save_json_cache(
        _episode_cache_path(program),
        {"fetched_at": time.time(), "episodes": episode_dicts},
    )


def clear_episode_cache() -> int:
    logger.info("エピソードキャッシュをクリア中...")
    removed = _clear_cache_dir(_episode_cache_dir())
    logger.info(f"エピソードキャッシュをクリアしました: {removed} 件")
    return removed


def clear_all_cache() -> int:
    logger.info("全キャッシュをクリア中...")
    total = clear_program_cache() + clear_episode_cache()
    logger.info(f"全キャッシュをクリアしました: {total} 件")
    return total
