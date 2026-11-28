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

    def set_path(self, path: str) -> None:
        self._path = path
        self.setToolTip(path)

        while self._layout.count():
            item = self._layout.takeAt(0)
            w = item.widget() if item is not None else None
            if w is not None:
                w.deleteLater()

        p = Path(path).expanduser()
        parts = [part for part in p.parts if part not in ("", "/")]
        segments = ["Macintosh HD", *parts] if str(p).startswith("/") else (parts or ["."])

        folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        drive_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DriveHDIcon)

        for idx, seg in enumerate(segments):
            if idx > 0:
                arrow = QLabel("▸", self._container)
                arrow.setStyleSheet("color: palette(mid); font-size: 11px;")
                self._layout.addWidget(arrow)

            icon_lbl = QLabel(self._container)
            icon = drive_icon if idx == 0 and str(p).startswith("/") else folder_icon
            icon_lbl.setPixmap(icon.pixmap(14, 14))
            self._layout.addWidget(icon_lbl)

            text_lbl = QLabel(seg, self._container)
            text_lbl.setStyleSheet("font-size: 13px; font-weight: 500;")
            self._layout.addWidget(text_lbl)

        self._layout.addStretch()
