from __future__ import annotations

import json
import logging
import os
import shutil
import tempfile
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

import keyring
from keyring.errors import KeyringError

from aircheck.core.models import OutputFormat, PlayerBackend, SaveTarget, Station

KEYRING_SERVICE = "aircheck"
MAX_SAVE_DIR_HISTORY = 10
UI_SCALE_OPTIONS: tuple[float, ...] = (0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0)
UI_SCALE_MIN = 0.75
UI_SCALE_MAX = 2.0

logger = logging.getLogger(__name__)


def default_config_dir() -> Path:
    env_dir = os.environ.get("AIRCHECK_CONFIG_DIR")
    if env_dir:
        return Path(env_dir).expanduser()
    if os.name == "posix" and Path.home().joinpath("Library/Application Support").exists():
        return Path.home() / "Library" / "Application Support" / "AirCheck"
    return Path.home() / ".config" / "aircheck"


def default_save_dir() -> Path:
    return Path.home() / "Music" / "AirCheck"


def _detect_binary(name: str, fallbacks: list[str]) -> str:
    found = shutil.which(name)
    if found:
        return found
    for fb in fallbacks:
        if Path(fb).exists():
            return fb
    return name


def _atomic_write_text(path: Path, text: str) -> None:
    """一時ファイル経由でアトミックかつ所有者限定権限（0600）で書き込む。"""
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _backup_corrupt_file(path: Path, exc: Exception) -> None:
    """読み込めなかった設定ファイルを退避し、次回保存時の上書き消失を防ぐ。

    Args:
        path: 読み込みに失敗したファイル。
        exc: 発生した例外。
    """
    backup = path.with_name(f"{path.name}.broken-{datetime.now().strftime('%Y%m%d%H%M%S')}")
    try:
        path.rename(backup)
    except OSError:
        logger.exception("壊れた設定ファイル %s の退避に失敗しました", path)
        return
    logger.warning("設定ファイル %s を読み込めないため %s に退避しました: %s", path, backup, exc)


def _sanitize_column_widths(raw: object) -> dict[str, list[int]]:
    """設定ファイルの列幅マップを検証し、正の整数リストのみを残す。"""
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, list[int]] = {}
    for key, val in raw.items():
        if (
            isinstance(key, str)
            and isinstance(val, list)
            and val
            and all(isinstance(w, int) and not isinstance(w, bool) and w > 0 for w in val)
        ):
            cleaned[key] = list(val)
    return cleaned


def _sanitize_save_dir_history(raw: object) -> list[str]:
    """保存先履歴リストを検証し、空文字・重複を除いた最新順リストを返す。"""
    if not isinstance(raw, list):
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, str):
            continue
        val = item.strip()
        if not val or val in seen:
            continue
        seen.add(val)
        cleaned.append(val)
        if len(cleaned) >= MAX_SAVE_DIR_HISTORY:
            break
    return cleaned


def _sanitize_ui_scale(raw: object) -> float:
    """表示倍率を検証し、許容範囲内の数値に正規化する。"""
    if isinstance(raw, bool):
        return 1.0
    try:
        val = float(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 1.0
    if not (UI_SCALE_MIN <= val <= UI_SCALE_MAX):
        return max(UI_SCALE_MIN, min(UI_SCALE_MAX, val)) if val > 0 else 1.0
    return round(val, 2)


def record_save_dir_history(history: list[str], path: str) -> list[str]:
    """指定パスを保存先履歴の先頭へ追加し、重複除去・上限トリムしたリストを返す。"""
    val = path.strip()
    items = [val, *history] if val else list(history)
    return _sanitize_save_dir_history(items)


@dataclass
class AppSettings:
    save_dir: str = ""
    save_dir_history: list[str] = field(default_factory=list)
    save_target: str = SaveTarget.LOCAL.value
    gdrive_folder_name: str = "AirCheck"
    gdrive_keep_local: bool = False
    output_format: str = OutputFormat.M4A.value
    player_backend: str = PlayerBackend.AUTO.value
    ui_scale: float = 1.0
    radiko_email: str = ""
    ffmpeg_path: str = ""
    ffplay_path: str = ""
    vlc_path: str = ""
    rclone_path: str = ""
    table_column_widths: dict[str, list[int]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.table_column_widths = _sanitize_column_widths(self.table_column_widths)
        self.ui_scale = _sanitize_ui_scale(self.ui_scale)
        if not self.save_dir:
            self.save_dir = str(default_save_dir())
        self.save_dir_history = record_save_dir_history(
            _sanitize_save_dir_history(self.save_dir_history),
            self.save_dir,
        )
        if not self.gdrive_folder_name:
            self.gdrive_folder_name = "AirCheck"
        if not self.ffmpeg_path:
            self.ffmpeg_path = _detect_binary("ffmpeg", ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"])
        if not self.ffplay_path:
            self.ffplay_path = _detect_binary("ffplay", ["/opt/homebrew/bin/ffplay", "/usr/local/bin/ffplay"])
        if not self.vlc_path:
            self.vlc_path = _detect_binary(
                "vlc",
                [
                    "/Applications/VLC.app/Contents/MacOS/VLC",
                    "/opt/homebrew/bin/vlc",
                ],
            )
        if not self.rclone_path:
            self.rclone_path = _detect_binary("rclone", ["/opt/homebrew/bin/rclone", "/usr/local/bin/rclone"])

    @property
    def save_path(self) -> Path:
        return Path(self.save_dir).expanduser()

    @property
    def save_target_enum(self) -> SaveTarget:
        try:
            return SaveTarget(self.save_target)
        except ValueError:
            return SaveTarget.LOCAL

    @property
    def format_enum(self) -> OutputFormat:
        try:
            return OutputFormat(self.output_format)
        except ValueError:
            return OutputFormat.M4A

    @property
    def player_enum(self) -> PlayerBackend:
        try:
            return PlayerBackend(self.player_backend)
        except ValueError:
            return PlayerBackend.AUTO


class ConfigStore:
    def __init__(self, config_dir: Path | None = None) -> None:
        self.config_dir = config_dir or default_config_dir()
        self.settings_file = self.config_dir / "settings.json"
        self.favorites_file = self.config_dir / "favorites.json"
        self.rclone_config_file = self.config_dir / "rclone.conf"

    def ensure_dir(self) -> None:
        self.config_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            os.chmod(self.config_dir, 0o700)
        except OSError:
            pass

    def load_settings(self) -> AppSettings:
        if not self.settings_file.exists():
            return AppSettings()
        try:
            data = json.loads(self.settings_file.read_text(encoding="utf-8"))
            valid_keys = set(AppSettings.__dataclass_fields__)
            filtered = {k: v for k, v in data.items() if k in valid_keys}
            return AppSettings(**filtered)
        except (OSError, json.JSONDecodeError, TypeError, AttributeError) as exc:
            _backup_corrupt_file(self.settings_file, exc)
            return AppSettings()

    def save_settings(self, settings: AppSettings) -> None:
        self.ensure_dir()
        _atomic_write_text(
            self.settings_file,
            json.dumps(asdict(settings), ensure_ascii=False, indent=2),
        )

    def get_radiko_password(self, email: str) -> str:
        if not email:
            return ""
        try:
            return keyring.get_password(KEYRING_SERVICE, email) or ""
        except KeyringError as exc:
            logger.warning("Keyring からのパスワード取得に失敗しました: %s", exc)
            return ""

    def set_radiko_password(self, email: str, password: str) -> bool:
        if not email:
            return False
        try:
            if password:
                keyring.set_password(KEYRING_SERVICE, email, password)
            else:
                self.delete_radiko_password(email)
            return True
        except KeyringError as exc:
            logger.warning("Keyring へのパスワード保存に失敗しました: %s", exc)
            return False

    def delete_radiko_password(self, email: str) -> None:
        if not email:
            return
        try:
            keyring.delete_password(KEYRING_SERVICE, email)
        except KeyringError as exc:
            logger.warning("Keyring からのパスワード削除に失敗しました: %s", exc)

    def load_favorites(self) -> list[Station]:
        if not self.favorites_file.exists():
            return []
        try:
            items = json.loads(self.favorites_file.read_text(encoding="utf-8"))
            if not isinstance(items, list):
                raise ValueError("favorites.json のルートがリストではありません")
        except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
            _backup_corrupt_file(self.favorites_file, exc)
            return []

        stations: list[Station] = []
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                logger.warning("favorites.json の要素 #%d が不正な形式のためスキップします", idx)
                continue
            try:
                stations.append(Station.from_dict(item))
            except (ValueError, TypeError) as exc:
                logger.warning("favorites.json の要素 #%d を読み込めないためスキップします: %s", idx, exc)
        return stations

    def save_favorites(self, stations: list[Station]) -> None:
        self.ensure_dir()
        payload = [st.to_dict() for st in stations]
        _atomic_write_text(
            self.favorites_file,
            json.dumps(payload, ensure_ascii=False, indent=2),
        )

    def is_favorite(self, station: Station) -> bool:
        key = station.favorite_key()
        return any(st.favorite_key() == key for st in self.load_favorites())

    def toggle_favorite(self, station: Station) -> bool:
        """Toggle favorite status. Returns True if now favorited, False if removed."""
        favorites = self.load_favorites()
        key = station.favorite_key()
        remaining = [st for st in favorites if st.favorite_key() != key]
        if len(remaining) != len(favorites):
            self.save_favorites(remaining)
            return False
        favorites.append(station)
        self.save_favorites(favorites)
        return True
