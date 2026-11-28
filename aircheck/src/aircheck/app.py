from __future__ import annotations

import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from aircheck import APP_DISPLAY_NAME
from aircheck.cli import main as cli_main
from aircheck.core.logging_setup import setup_logging
from aircheck.gui.main_window import APP_ICON_PATH, MainWindow
from aircheck.gui.widgets.mac_controls import apply_app_style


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
    app = QApplication(sys.argv[:1])
    app.setApplicationName(APP_DISPLAY_NAME)
    app.setOrganizationName(APP_DISPLAY_NAME)
    if APP_ICON_PATH.exists():
        app.setWindowIcon(QIcon(str(APP_ICON_PATH)))

    apply_app_style(app)

    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
