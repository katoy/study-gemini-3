from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from aircheck.core.models import AreaInfo, ServiceType, Station
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.gui.widgets.mac_controls import SectionHeader
from aircheck.gui.widgets.station_grid import StationCardGrid


class SearchStationTab(QWidget):
    """タブ 2: 3 ステップで放送局を探すブラウザ。"""

    service_changed = Signal(object)  # ServiceType
    area_changed = Signal(object)  # AreaInfo
    station_selected = Signal(object)  # Station

    def __init__(self, image_loader: ImageLoader | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._all_stations: list[Station] = []
        self._areas: list[AreaInfo] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 4)
        layout.setSpacing(6)

        # Step 1: Service selector
        layout.addWidget(SectionHeader("１）利用したいラジオサービスを選択してください", bold=True, font_size=14))

        service_row = QHBoxLayout()
        service_row.setContentsMargins(22, 4, 0, 10)
        service_row.setSpacing(18)

        self.service_group = QButtonGroup(self)
        self.rb_radiko = QRadioButton("radiko.jp")
        self.rb_radiru = QRadioButton("らじる★らじる")
        self.rb_radiko.setChecked(True)

        self.service_group.addButton(self.rb_radiko)
        self.service_group.addButton(self.rb_radiru)
        service_row.addWidget(self.rb_radiko)
        service_row.addWidget(self.rb_radiru)
        service_row.addStretch()

        self.rb_radiko.toggled.connect(lambda c: self._emit_service_if_checked(c, ServiceType.RADIKO))
        self.rb_radiru.toggled.connect(lambda c: self._emit_service_if_checked(c, ServiceType.RADIRU))
        layout.addLayout(service_row)

        # Step 2: Area selector
        layout.addWidget(SectionHeader("２）エリアの選択", bold=True, font_size=14))

        area_row = QHBoxLayout()
        area_row.setContentsMargins(24, 2, 0, 0)
        area_row.setSpacing(10)

        self.area_combo = QComboBox()
        self.area_combo.setFixedWidth(190)
        self.area_combo.currentIndexChanged.connect(self._on_area_index_changed)
        area_row.addWidget(self.area_combo)

        self.loading_bar = QProgressBar()
        self.loading_bar.setFixedSize(100, 14)
        self.loading_bar.setTextVisible(False)
        self.loading_bar.setRange(0, 0)
        self.loading_bar.setVisible(False)
        area_row.addWidget(self.loading_bar)
        area_row.addStretch()
        layout.addLayout(area_row)

        self.premium_note = QLabel(
            "（ラジコプレミアムアカウントをお持ちの方は「設定」でアカウント情報を登録することでエリアフリーが有効になります）"
        )
        self.premium_note.setContentsMargins(24, 2, 10, 8)
        self.premium_note.setWordWrap(True)
        self.premium_note.setStyleSheet("font-size: 13px;")
        layout.addWidget(self.premium_note)

        # Step 3: Station card grid
        layout.addWidget(SectionHeader("３）ラジオ局を選ぶ", bold=True, font_size=14))

        self.card_grid = StationCardGrid(
            image_loader=image_loader,
            allow_remove_menu=False,
            activate_on_single_click=True,
            parent=self,
        )
        self.card_grid.station_activated.connect(self.station_selected.emit)
        layout.addWidget(self.card_grid, stretch=1)

    def _emit_service_if_checked(self, checked: bool, service: ServiceType) -> None:
        """ラジオボタンが選択されたときだけ service_changed を発行する。

        Args:
            checked: ボタンの選択状態。
            service: 選択されたサービス種別。
        """
        if checked:
            self.service_changed.emit(service)

    def current_service(self) -> ServiceType:
        if self.rb_radiru.isChecked():
            return ServiceType.RADIRU
        return ServiceType.RADIKO

    def set_areas(self, areas: list[AreaInfo], select_area_id: str = "") -> None:
        self._areas = list(areas)
        self.area_combo.blockSignals(True)
        self.area_combo.clear()
        target_idx = 0
        for idx, area in enumerate(self._areas):
            self.area_combo.addItem(area.name, area)
            if select_area_id and area.area_id.lower() == select_area_id.lower():
                target_idx = idx
        if self._areas:
            self.area_combo.setCurrentIndex(target_idx)
        self.area_combo.blockSignals(False)

    def current_area(self) -> AreaInfo | None:
        data = self.area_combo.currentData()
        return data if isinstance(data, AreaInfo) else None

    def set_stations(self, stations: list[Station]) -> None:
        self._all_stations = list(stations)
        self.loading_bar.setVisible(False)
        self.card_grid.set_stations(self._all_stations)

    def set_loading(self, loading: bool) -> None:
        self.loading_bar.setVisible(loading)

    def _on_area_index_changed(self, _index: int) -> None:
        area = self.current_area()
        if area is not None:
            self.area_changed.emit(area)
