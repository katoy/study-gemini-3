from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)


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
        self.viewer.setOpenExternalLinks(True)
        self.viewer.setStyleSheet("QTextBrowser { padding: 8px; font-size: 13px; }")
        if markdown_path.exists():
            self.viewer.setMarkdown(markdown_path.read_text(encoding="utf-8"))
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
