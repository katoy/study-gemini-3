"""Configuration and UI settings helpers for the NHK radio downloader."""

import json
import logging
import os
import sys
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import TypedDict

from . import _io
from .text import _normalize_text

logger = logging.getLogger(__name__)


def _default_user_cache_root() -> Path:
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "nhk_radio"
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        if base:
            return Path(base) / "nhk_radio"
        return Path.home() / "AppData" / "Local" / "nhk_radio"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "nhk_radio"


def _default_user_config_root() -> Path:
    """ユーザー設定の保存先 (OS のパージ対象にならない場所)。"""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "nhk_radio"
    if os.name == "nt":
        base = os.environ.get("APPDATA")  # Roaming (設定はこちらが適切)
        if base:
            return Path(base) / "nhk_radio"
        return Path.home() / "AppData" / "Roaming" / "nhk_radio"
    return (
        Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "nhk_radio"
    )


def _find_project_root() -> Path | None:
    current = Path(__file__).resolve()
    for parent in current.parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return None


def _resolve_root_dir(
    env_var: str, project_subdir: str, default_root: Callable[[], Path]
) -> Path:
    """保存先のルートを、環境変数、プロジェクト直下、OS の既定の場所の順に決める。

    Args:
        env_var: 保存先を指定する環境変数の名前。
        project_subdir: プロジェクトの中で動くときに使う、プロジェクト直下のフォルダ名。
        default_root: プロジェクトの外で動くときの、OS ごとの既定の場所を返す関数。

    Returns:
        保存先のルートフォルダ。
    """
    configured = os.environ.get(env_var)
    if configured:
        return Path(configured).expanduser()
    project_root = _find_project_root()
    if project_root is not None:
        return project_root / project_subdir
    return default_root()


def _resolve_cache_root_dir() -> Path:
    return _resolve_root_dir("NHK_RADIO_CACHE_DIR", ".cache", _default_user_cache_root)


def _resolve_config_root_dir() -> Path:
    return _resolve_root_dir(
        "NHK_RADIO_CONFIG_DIR", ".config", _default_user_config_root
    )


def _program_cache_dir() -> Path:
    return _resolve_cache_root_dir() / "programs"


def _episode_cache_dir() -> Path:
    return _resolve_cache_root_dir() / "episodes"


def _ui_settings_path() -> Path:
    """UI設定ファイルのフルパスを返す。環境変数等の変更を即座に反映する。"""
    return _resolve_config_root_dir() / "ui_settings.json"


def _migrate_legacy_ui_settings():
    """旧バージョンがキャッシュディレクトリに書いていた ui_settings.json を移行する。

    べき等処理のため複数回実行しても安全。既に新パスが存在していたら何もしない。
    """
    legacy_path = _resolve_cache_root_dir() / "ui_settings.json"
    settings_path = _ui_settings_path()
    if legacy_path == settings_path:
        return
    if not legacy_path.exists() or settings_path.exists():
        return
    try:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        legacy_path.replace(settings_path)
    except OSError as e:
        # 移行失敗は致命的ではない (新規作成として扱う) が、原因を追えるよう記録する (L8)
        logger.warning(
            f"旧 UI 設定の移行に失敗しました: {legacy_path} -> {settings_path} ({e})"
        )


DEFAULT_UI_THEME = "light"
# 選べるテーマ。high_contrast は黒地に白文字のハイコントラスト表示 (アクセシビリティレビュー C6)
UI_THEMES = ("light", "dark", "high_contrast")
DEFAULT_UI_FONT_SIZE_PT = 11
# 文字サイズの範囲 (pt)。上限は既定の 11pt の 2 倍まで拡大できる値にする (アクセシビリティレビュー B4)
UI_FONT_SIZE_MIN_PT = 9
UI_FONT_SIZE_MAX_PT = 22
SEARCH_HISTORY_LIMIT = 30
HELP_CONTENT_VERSION = 1


class UiSettings(TypedDict, total=False):
    """ui_settings.json から読み込んだ UI 設定。値は検証済みで、無効な値のキーは含めない。"""

    theme: str
    font_size_pt: int
    program_search_history: list[str]
    help_seen_version: int
    favorite_programs: list[str]


def _normalize_search_history(items: list) -> list[str]:
    """検索履歴を正規化・重複除去して返す。"""
    result: list[str] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, str):
            continue
        term = _normalize_text(item)
        if not term:
            continue
        key = unicodedata.normalize("NFKC", term).casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(term)
        if len(result) >= SEARCH_HISTORY_LIMIT:
            break
    return result


def load_ui_settings() -> UiSettings:
    """UI 設定を読み込む。

    Returns:
        検証済みの UI 設定。ファイルが無いか壊れていれば空の設定。
    """
    _migrate_legacy_ui_settings()
    path = _ui_settings_path()
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(payload, dict):
        return {}

    settings: UiSettings = {}

    theme = payload.get("theme")
    if theme in UI_THEMES:
        settings["theme"] = theme

    font_size = payload.get("font_size_pt") or payload.get("font_size")
    if isinstance(font_size, bool):
        font_size = int(font_size)
    if isinstance(font_size, int | str):
        try:
            font_size_pt = min(
                max(int(font_size), UI_FONT_SIZE_MIN_PT), UI_FONT_SIZE_MAX_PT
            )
            settings["font_size_pt"] = font_size_pt
        except ValueError:
            pass

    search_history = payload.get("program_search_history")
    if isinstance(search_history, list):
        normalized = _normalize_search_history(search_history)
        if normalized:
            settings["program_search_history"] = normalized

    help_ver = payload.get("help_seen_version")
    if isinstance(help_ver, int):
        settings["help_seen_version"] = help_ver

    favorites = payload.get("favorite_programs")
    if isinstance(favorites, list):
        settings["favorite_programs"] = [
            str(x).strip() for x in favorites if isinstance(x, str) and str(x).strip()
        ]

    return settings


def _read_existing_ui_settings(path: Path) -> dict:
    """既存の設定ファイルを辞書として読み込む。存在しないか壊れていれば空辞書を返す。"""
    try:
        payload = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, json.JSONDecodeError):
        payload = {}
    return payload if isinstance(payload, dict) else {}


def _update_ui_settings(updates: dict[str, object]) -> None:
    """設定ファイルの指定したキーだけを書き換える。

    既存の内容 (ほかの設定や、新しい版が書いた未知のキー) は残す (L8)。

    Args:
        updates: 書き換えるキーと値。
    """
    _migrate_legacy_ui_settings()
    path = _ui_settings_path()
    _io.atomic_write_json(path, {**_read_existing_ui_settings(path), **updates})


def save_ui_settings(
    theme: str, font_size: int, program_search_history: list[str] | None = None
) -> None:
    """テーマ、文字サイズ、番組の検索履歴を保存する。

    Args:
        theme: テーマ名。
        font_size: 文字サイズ (pt)。
        program_search_history: 番組の検索履歴。None なら空の履歴を保存する。
    """
    _update_ui_settings(
        {
            "theme": theme,
            "font_size_pt": font_size,
            "program_search_history": program_search_history or [],
        }
    )


def save_help_seen_version(version: int) -> None:
    """表示済みのヘルプの版を保存する。

    Args:
        version: 表示済みのヘルプの版。
    """
    _update_ui_settings({"help_seen_version": version})


def save_favorite_programs(favorites: list[str]) -> None:
    """お気に入り番組のキーの一覧を保存する。

    Args:
        favorites: お気に入り番組のキーの一覧。
    """
    _update_ui_settings({"favorite_programs": list(favorites)})


def clear_ui_settings() -> int:
    """UI 設定のファイルを削除する。

    Returns:
        削除したファイルの数 (0 か 1)。削除に失敗したときは警告を記録して 0 を返す。
    """
    path = _ui_settings_path()
    if not path.exists():
        return 0
    try:
        path.unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"UI 設定の削除に失敗: {path} ({e})")
        return 0
    return 1
