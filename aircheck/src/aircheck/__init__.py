"""AirCheck — radiko と NHK らじる★らじるの聴取・録音アプリ。"""

from importlib.metadata import PackageNotFoundError, version

APP_DISPLAY_NAME = "AirCheck"

try:
    __version__ = version("aircheck")
except PackageNotFoundError:  # pragma: no cover - 未インストールでソースから直接実行した場合のみ
    __version__ = "0.0.0+unknown"
