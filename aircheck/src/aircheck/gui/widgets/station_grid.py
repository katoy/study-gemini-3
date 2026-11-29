from __future__ import annotations

import html

from PySide6.QtCore import QPoint, QRect, QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QMouseEvent, QPainter, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QLabel,
    QLayout,
    QLayoutItem,
    QMenu,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from aircheck.core.models import ServiceType, Station
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.gui.widgets.mac_controls import LOGO_BACKGROUND


class _FlowLayout(QLayout):
    """Standard Qt flow layout mimicking NSCollectionViewFlowLayout."""

    def __init__(self, parent: QWidget | None = None, margin: int = 8, spacing: int = 8) -> None:
        super().__init__(parent)
        self.setContentsMargins(margin, margin, margin, margin)
        self._spacing = spacing
        self._items: list[QLayoutItem] = []

    def addItem(self, item: QLayoutItem) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items[index]
        return None

    def takeAt(self, index: int) -> QLayoutItem | None:
        if 0 <= index < len(self._items):
            return self._items.pop(index)
        return None

    def expandingDirections(self) -> Qt.Orientation:
        return Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect: QRect) -> None:
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self) -> QSize:
        return self.minimumSize()

    def minimumSize(self) -> QSize:
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do_layout(self, rect: QRect, *, test_only: bool) -> int:
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x = effective.x()
        y = effective.y()
        line_height = 0

        for item in self._items:
            w = item.sizeHint().width()
            h = item.sizeHint().height()
            next_x = x + w + self._spacing
            if next_x - self._spacing > effective.right() and line_height > 0:
                x = effective.x()
                y = y + line_height + self._spacing
                next_x = x + w + self._spacing
                line_height = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), item.sizeHint()))
            x = next_x
            line_height = max(line_height, h)

        return y + line_height - rect.y() + m.bottom()


def make_station_placeholder_pixmap(station: Station, width: int = 120, height: int = 53) -> QPixmap:
    """Render a clean station placeholder badge when no remote logo is loaded yet."""
    pix = QPixmap(width, height)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    if station.service in (ServiceType.RADIRU, ServiceType.RADIRU_ONDEMAND, ServiceType.RADIRU_GOGAKU):
        bg = QColor("#e8f4ec")
        fg = QColor("#1a7a42")
        badge_text = "NHK"
    else:
        bg = QColor("#e8f2fc")
        fg = QColor("#1864ab")
        badge_text = station.station_id or "radiko"

    painter.setBrush(bg)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(4, 4, width - 8, height - 8, 6, 6)

    font = QFont(".AppleSystemUIFont", 13)
    font.setBold(True)
    painter.setFont(font)
    painter.setPen(fg)
    painter.drawText(QRect(6, 4, width - 12, height - 8), Qt.AlignmentFlag.AlignCenter, badge_text)
    painter.end()
    return pix


class StationCard(QFrame):
    """130x94 の放送局カード（120x53 のロゴ + 2 行までの局名）。"""

    clicked = Signal(object)  # Station
    double_clicked = Signal(object)  # Station
    open_requested = Signal(object)  # Station
    remove_requested = Signal(object)  # Station

    CARD_WIDTH = 130
    CARD_HEIGHT = 94  # ロゴ 53 + 局名 2 行 30 + 余白
    LOGO_WIDTH = 120
    LOGO_HEIGHT = 53
    NAME_FONT_PX = 12
    NAME_MAX_LINES = 2
    NAME_LABEL_HEIGHT = 30  # 12px の文字 2 行分
    NAME_MAX_WIDTH = CARD_WIDTH - 8

    def __init__(
        self,
        station: Station,
        *,
        allow_remove_menu: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.station = station
        self._allow_remove_menu = allow_remove_menu
        self.setObjectName("stationCard")
        self.setFixedSize(self.CARD_WIDTH, self.CARD_HEIGHT)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(html.escape(station.name))
        self.setProperty("selected", False)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(2)

        self.logo_label = QLabel(self)
        self.logo_label.setFixedSize(self.LOGO_WIDTH, self.LOGO_HEIGHT)
        self.logo_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_label.setStyleSheet(f"background-color: {LOGO_BACKGROUND}; border-radius: 6px;")
        self.logo_label.setPixmap(make_station_placeholder_pixmap(station, self.LOGO_WIDTH, self.LOGO_HEIGHT))
        layout.addWidget(self.logo_label, alignment=Qt.AlignmentFlag.AlignHCenter)

        self.name_label = QLabel(self)
        self.name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.name_label.setStyleSheet(f"font-size: {self.NAME_FONT_PX}px;")
        self.name_label.ensurePolished()
        self.name_label.setWordWrap(True)
        self.name_label.setFixedSize(self.NAME_MAX_WIDTH, self.NAME_LABEL_HEIGHT)
        self.name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.name_label.setText(self._fit_name_to_two_lines(station.name))
        layout.addWidget(self.name_label, alignment=Qt.AlignmentFlag.AlignHCenter)

    def _fit_name_to_two_lines(self, name: str) -> str:
        """局名を 2 行以内に収める。

        通常は全文をそのまま返す（折り返しは QLabel に任せる）。2 行にも収まらない
        極端に長い名前のみ末尾を「…」で省略する（全文はツールチップで確認できる）。

        Args:
            name: 表示する局名。

        Returns:
            ラベルに設定する文字列。
        """
        fm = self.name_label.fontMetrics()
        max_height = fm.lineSpacing() * self.NAME_MAX_LINES

        def _fits(text: str) -> bool:
            rect = fm.boundingRect(
                QRect(0, 0, self.NAME_MAX_WIDTH, 10_000),
                int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignCenter),
                text,
            )
            return rect.height() <= max_height

        if fm.horizontalAdvance(name) <= self.NAME_MAX_WIDTH:
            return name
        # 単語の途中で折り返さないよう、括弧の直前か空白の位置で改行する
        # （例: NHKラジオ第１(名古屋) → NHKラジオ第１ / (名古屋)、Rhythm Station　エフエム山形 → 空白で改行）
        for idx in range(len(name) - 1, 0, -1):
            if name[idx] not in "(（ 　":
                continue
            head, tail = name[:idx].rstrip(), name[idx:].strip()
            if head and all(fm.horizontalAdvance(part) <= self.NAME_MAX_WIDTH for part in (head, tail)):
                return f"{head}\n{tail}"
        if _fits(name):
            return name
        text = name
        while text and not _fits(text + "…"):
            text = text[:-1]
        return text.rstrip() + "…"

    def set_logo_pixmap(self, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        scaled = pixmap.scaled(
            self.LOGO_WIDTH,
            self.LOGO_HEIGHT,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.logo_label.setPixmap(scaled)

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", selected)
        self.style().unpolish(self)
        self.style().polish(self)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit(self.station)
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # type: ignore[override]
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.station)
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event) -> None:  # type: ignore[override]
        if not self._allow_remove_menu:
            return
        menu = QMenu(self)
        open_act = QAction("ラジオ局を開く", self)
        open_act.triggered.connect(lambda: self.open_requested.emit(self.station))
        remove_act = QAction("★ マイラジオ解除", self)
        remove_act.triggered.connect(lambda: self.remove_requested.emit(self.station))
        menu.addAction(open_act)
        menu.addSeparator()
        menu.addAction(remove_act)
        menu.exec(event.globalPos())


class StationCardGrid(QScrollArea):
    """130x94 の放送局カードを並べるスクロール可能なグリッド。"""

    station_activated = Signal(object)  # Station
    station_remove_requested = Signal(object)  # Station

    def __init__(
        self,
        image_loader: ImageLoader | None = None,
        *,
        allow_remove_menu: bool = False,
        activate_on_single_click: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._image_loader = image_loader or ImageLoader(parent=self)
        self._image_loader.image_ready.connect(self._on_image_ready)
        self._allow_remove_menu = allow_remove_menu
        self._activate_on_single_click = activate_on_single_click

        self._cards: list[StationCard] = []
        self._cards_by_url: dict[str, list[StationCard]] = {}
        self._selected_station: Station | None = None

        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

        self._container = QWidget(self)
        self._flow = _FlowLayout(self._container, margin=10, spacing=10)
        self._container.setLayout(self._flow)
        self.setWidget(self._container)

    def _relayout(self) -> None:
        vw = self.viewport().width()
        if vw > 0:
            h = self._flow.heightForWidth(vw)
            self._container.setMinimumHeight(max(h, self.viewport().height()))
            self._flow.invalidate()
            self._container.updateGeometry()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._relayout()

    def showEvent(self, event) -> None:  # type: ignore[override]
        super().showEvent(event)
        self._relayout()

    def count(self) -> int:
        return len(self._cards)

    def stations(self) -> list[Station]:
        return [c.station for c in self._cards]

    def set_stations(self, stations: list[Station]) -> None:
        self.clear()
        for st in stations:
            card = StationCard(st, allow_remove_menu=self._allow_remove_menu, parent=self._container)
            card.clicked.connect(self._on_card_clicked)
            if not self._activate_on_single_click:
                card.double_clicked.connect(self.station_activated.emit)
            card.open_requested.connect(self.station_activated.emit)
            card.remove_requested.connect(self.station_remove_requested.emit)
            self._flow.addWidget(card)
            self._cards.append(card)

            if st.logo_url:
                self._cards_by_url.setdefault(st.logo_url, []).append(card)
                cached = self._image_loader.request(st.logo_url)
                if cached is not None:
                    card.set_logo_pixmap(cached)

        self._relayout()

    def clear(self) -> None:
        self._cards.clear()
        self._cards_by_url.clear()
        self._selected_station = None
        while self._flow.count():
            item = self._flow.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()

    def _on_card_clicked(self, station: Station) -> None:
        self._selected_station = station
        for card in self._cards:
            card.set_selected(card.station == station)
        if self._activate_on_single_click:
            self.station_activated.emit(station)

    def _on_image_ready(self, url: str, pixmap: QPixmap) -> None:
        for card in self._cards_by_url.get(url, []):
            card.set_logo_pixmap(pixmap)
