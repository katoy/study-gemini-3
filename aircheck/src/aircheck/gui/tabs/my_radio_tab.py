from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

from aircheck.core.models import Station
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.gui.widgets.station_grid import StationCardGrid


class MyRadioTab(QWidget):
    """タブ 1: お気に入り放送局のグリッド。"""

    station_selected = Signal(object)  # Station
    favorite_removed = Signal(object)  # Station

    def __init__(self, image_loader: ImageLoader | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._stations: list[Station] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(5, 3, 5, 3)
        layout.setSpacing(0)

        self.card_grid = StationCardGrid(
            image_loader=image_loader,
            allow_remove_menu=True,
            activate_on_single_click=True,
            parent=self,
        )
        self.card_grid.station_activated.connect(self.station_selected.emit)
        self.card_grid.station_remove_requested.connect(self.favorite_removed.emit)
        layout.addWidget(self.card_grid)

    def set_favorites(self, stations: list[Station]) -> None:
        self._stations = list(stations)
        self.card_grid.set_stations(self._stations)

    def count(self) -> int:
        return self.card_grid.count()
