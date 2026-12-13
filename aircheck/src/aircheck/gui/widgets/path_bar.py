from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QStyle,
    QWidget,
)


class MacPathBar(QScrollArea):
    """Emulates macOS NSPathControl breadcrumb path display (Macintosh HD ▸ Users ▸ ...)."""

    def __init__(self, path: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        self._ui_scale = 1.0
        self.setFixedHeight(24)

        self._container = QWidget(self)
        self._layout = QHBoxLayout(self._container)
        self._layout.setContentsMargins(2, 0, 2, 0)
        self._layout.setSpacing(4)
        self.setWidget(self._container)

        self._path = ""
        if path:
            self.set_path(path)

    def path(self) -> str:
        return self._path

    def set_ui_scale(self, scale: float) -> None:
        """表示倍率に合わせて高さ・文字・アイコンの大きさを変え、表示中のパスを作り直す。

        Args:
            scale: 表示倍率（1.0 が 100%）。
        """
        self._ui_scale = float(scale)
        self.setFixedHeight(self._scaled(24))
        if self._path:
            self.set_path(self._path)

    def _scaled(self, base: int) -> int:
        """倍率 100% 時の基準 px を現在の表示倍率で換算する。"""
        return int(round(base * self._ui_scale))

    def set_path(self, path: str) -> None:
        self._path = path
        self.setToolTip(path)

        while self._layout.count():
            item = self._layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                # deleteLater はイベントループまで破棄されないため、それまで描画されないよう隠す
                w.hide()
                w.deleteLater()

        p = Path(path).expanduser()
        parts = [part for part in p.parts if part not in ("", "/")]
        segments = ["Macintosh HD", *parts] if str(p).startswith("/") else (parts or ["."])

        folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        drive_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DriveHDIcon)

        for idx, seg in enumerate(segments):
            if idx > 0:
                arrow = QLabel("▸", self._container)
                arrow.setStyleSheet(f"color: palette(mid); font-size: {self._scaled(11)}px;")
                self._layout.addWidget(arrow)

            icon_lbl = QLabel(self._container)
            icon = drive_icon if idx == 0 and str(p).startswith("/") else folder_icon
            icon_size = self._scaled(14)
            icon_lbl.setPixmap(icon.pixmap(icon_size, icon_size))
            self._layout.addWidget(icon_lbl)

            text_lbl = QLabel(seg, self._container)
            text_lbl.setStyleSheet(f"font-size: {self._scaled(13)}px; font-weight: 500;")
            self._layout.addWidget(text_lbl)

        self._layout.addStretch()
