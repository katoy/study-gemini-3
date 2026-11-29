from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

logger = logging.getLogger(__name__)


class HelpDialog(QDialog):
    """In-app Markdown viewer dialog for 操作説明 and FAQ."""

    def __init__(self, title: str, markdown_path: Path, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(680, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 10)
        layout.setSpacing(8)

        self.viewer = QTextBrowser(self)
        self.viewer.setOpenExternalLinks(False)
        self.viewer.setOpenLinks(False)
        self.viewer.anchorClicked.connect(self._on_anchor_clicked)
        self.viewer.setStyleSheet("QTextBrowser { padding: 8px; font-size: 13px; }")
        if markdown_path.exists():
            try:
                self.viewer.setMarkdown(markdown_path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError) as exc:
                logger.warning("ヘルプファイルの読み込みに失敗しました (%s): %s", markdown_path, exc)
                self.viewer.setPlainText(f"ヘルプファイルを読み込めませんでした: {markdown_path.name}")
        else:
            self.viewer.setPlainText(f"ヘルプファイルが見つかりませんでした: {markdown_path.name}")
        layout.addWidget(self.viewer, stretch=1)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        close_btn = QPushButton("閉じる", self)
        close_btn.setFixedWidth(88)
        close_btn.clicked.connect(self.close)
        btn_row.addWidget(close_btn)
        layout.addLayout(btn_row)

    @staticmethod
    def _on_anchor_clicked(url: QUrl) -> None:
        if url.scheme().lower() in ("http", "https"):
            QDesktopServices.openUrl(url)
