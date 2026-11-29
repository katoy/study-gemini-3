from __future__ import annotations

import logging
import sys
from typing import Any

from aircheck import APP_DISPLAY_NAME
from aircheck.cli import main as cli_main
from aircheck.core.logging_setup import setup_logging

# テストからのモンキーパッチ互換性を保ちつつ、CLI/MCP 起動時に PySide6 を読み込まないための遅延シンボル
QApplication: Any = None
QIcon: Any = None
APP_ICON_PATH: Any = None
MainWindow: Any = None
apply_app_style: Any = None

logger = logging.getLogger(__name__)


def _install_excepthook() -> None:
    """GUI 実行時の未捕捉例外をログファイルに記録する。"""
    prev_hook = sys.excepthook

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            prev_hook(exc_type, exc_value, exc_tb)
            return
        logger.critical("未捕捉例外が発生しました", exc_info=(exc_type, exc_value, exc_tb))
        prev_hook(exc_type, exc_value, exc_tb)

    sys.excepthook = _hook


def main(argv: list[str] | None = None) -> int:
    """aircheck コマンドのエントリポイント。

    引数なしなら GUI を起動し、引数があれば CLI（サブコマンド）として動作する。

    Args:
        argv: コマンドライン引数（プログラム名を除く）。省略時は sys.argv から取得する。

    Returns:
        終了コード。
    """
    args = sys.argv[1:] if argv is None else argv
    if args:
        return cli_main(args)

    setup_logging()
    _install_excepthook()

    qt_app_cls = QApplication
    qt_icon_cls = QIcon
    icon_path = APP_ICON_PATH
    win_cls = MainWindow
    style_fn = apply_app_style

    if qt_app_cls is None or qt_icon_cls is None:
        from PySide6.QtGui import QIcon as _QIcon
        from PySide6.QtWidgets import QApplication as _QApplication

        qt_app_cls = qt_app_cls or _QApplication
        qt_icon_cls = qt_icon_cls or _QIcon
    if icon_path is None or win_cls is None:
        from aircheck.gui.main_window import APP_ICON_PATH as _APP_ICON_PATH
        from aircheck.gui.main_window import MainWindow as _MainWindow

        icon_path = icon_path or _APP_ICON_PATH
        win_cls = win_cls or _MainWindow
    if style_fn is None:
        from aircheck.gui.widgets.mac_controls import apply_app_style as _apply_app_style

        style_fn = _apply_app_style

    app = qt_app_cls(sys.argv[:1])
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setOrganizationName(APP_DISPLAY_NAME)
    if icon_path.exists():
        app.setWindowIcon(qt_icon_cls(str(icon_path)))

    style_fn(app)

    window = win_cls()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
