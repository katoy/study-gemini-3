from __future__ import annotations

import html
from datetime import date

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from aircheck.core.models import OnDemandEpisode, OnDemandSeries, Program, ServiceType, Station
from aircheck.core.timeutil import today_jst
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.gui.widgets.mac_controls import LOGO_BACKGROUND, ActionBarBox
from aircheck.gui.widgets.station_grid import make_station_placeholder_pixmap

_WEEKDAYS_JA = ("月", "火", "水", "木", "金", "土", "日")


def _format_date_label(d: date) -> str:
    if d == today_jst():
        return f"今日({d.strftime('%m/%d')})"
    return f"{d.strftime('%m/%d')}({_WEEKDAYS_JA[d.weekday()]})"


MIN_COLUMN_WIDTH = 32


def _create_table(
    headers: list[str],
    col_widths: list[int | None],
    parent: QWidget,
) -> QTableWidget:
    """Create a read-only single-row-select table matching macOS NSTableView styling."""
    table = QTableWidget(0, len(headers), parent)
    table.setHorizontalHeaderLabels(headers)
    table.verticalHeader().setVisible(False)
    table.setAlternatingRowColors(True)
    table.setShowGrid(False)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)

    header = table.horizontalHeader()
    header.setMinimumSectionSize(MIN_COLUMN_WIDTH)
    header.setStretchLastSection(True)
    for idx, width in enumerate(col_widths):
        header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
        if width is not None:
            table.setColumnWidth(idx, width)
    return table


def _make_table_button(label: str, on_click) -> QPushButton:
    btn = QPushButton(label)
    btn.setObjectName("tableActionBtn")
    btn.clicked.connect(on_click)
    return btn


class StationDetailTab(QWidget):
    """Tab 3: Station detail & schedule (station page) or NHK On-Demand (ondemand page)."""

    favorite_toggled = Signal(object)  # Station
    date_changed = Signal(object, object)  # (Station, date)
    live_play_requested = Signal(object)  # Station
    live_record_requested = Signal(object)  # Station
    program_play_requested = Signal(object, object)  # (Station, Program)
    program_record_requested = Signal(object, object)  # (Station, Program)
    ondemand_series_selected = Signal(object)  # OnDemandSeries
    ondemand_play_requested = Signal(object)  # OnDemandEpisode
    ondemand_record_requested = Signal(object)  # OnDemandEpisode
    open_ondemand_requested = Signal()
    column_widths_changed = Signal(str, list)  # (table_key, list[int])

    def __init__(self, image_loader: ImageLoader | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._station: Station | None = None
        self._programs: list[Program] = []
        self._series_list: list[OnDemandSeries] = []
        self._current_image_url: str = ""
        self._pending_image_url: str = ""
        self._ui_scale: float = 1.0
        self._restoring_column_widths = False
        self._image_loader = image_loader or ImageLoader(parent=self)
        self._image_loader.image_ready.connect(self._on_image_ready)
        self._image_debounce_timer = QTimer(self)
        self._image_debounce_timer.setSingleShot(True)
        self._image_debounce_timer.setInterval(150)
        self._image_debounce_timer.timeout.connect(self._flush_pending_image_request)

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(self)
        root_layout.addWidget(self.stack)

        # Page 0: Regular Station (radiko / NHK Radiru live + schedule)
        self.station_page = QWidget(self)
        self._build_station_page()
        self.stack.addWidget(self.station_page)

        # Page 1: NHK Radiru On-Demand / Gogaku
        self.ondemand_page = QWidget(self)
        self._build_ondemand_page()
        self.stack.addWidget(self.ondemand_page)

        self._tables: dict[str, QTableWidget] = {
            "program_table": self.program_table,
            "series_table": self.series_table,
            "episode_table": self.episode_table,
        }
        for key, tbl in self._tables.items():
            tbl.horizontalHeader().sectionResized.connect(
                lambda _idx, _old, _new, k=key: self._on_column_resized(k)
            )

    def _build_station_page(self) -> None:
        layout = QVBoxLayout(self.station_page)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(6)

        # Station title (14pt Bold)
        self.station_title = QLabel("")
        self.station_title.setTextFormat(Qt.TextFormat.PlainText)
        self.station_title.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(self.station_title)

        # Station logo / program image (160x100) + program info
        info_row = QHBoxLayout()
        info_row.setSpacing(14)

        self.logo_view = QLabel()
        self.logo_view.setFixedSize(160, 100)
        self.logo_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.logo_view.setStyleSheet(
            f"border: 1px solid palette(mid); border-radius: 4px; background-color: {LOGO_BACKGROUND};"
        )
        info_row.addWidget(self.logo_view)

        meta_col = QVBoxLayout()
        meta_col.setSpacing(2)

        time_row = QHBoxLayout()
        time_row.setSpacing(4)
        time_prefix = QLabel("放送時間：")
        time_prefix.setStyleSheet("font-size: 13px;")
        time_row.addWidget(time_prefix)
        self.onair_time_label = QLabel("--:--〜--:--")
        self.onair_time_label.setStyleSheet("font-size: 13px;")
        time_row.addWidget(self.onair_time_label, stretch=1)
        meta_col.addLayout(time_row)

        self.program_name_label = QLabel("番組名")
        self.program_name_label.setTextFormat(Qt.TextFormat.PlainText)
        self.program_name_label.setStyleSheet("font-size: 13px;")
        meta_col.addWidget(self.program_name_label)

        self.program_desc_label = QLabel("")
        self.program_desc_label.setTextFormat(Qt.TextFormat.PlainText)
        self.program_desc_label.setWordWrap(True)
        self.program_desc_label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.program_desc_label.setFixedHeight(60)
        self.program_desc_label.setStyleSheet("font-size: 12px;")
        meta_col.addWidget(self.program_desc_label)

        info_row.addLayout(meta_col, stretch=1)
        layout.addLayout(info_row)

        # Framed action bar (NSBox height 36px: ▶︎ 再生 / ● 録音 / ★ マイラジオ登録)
        action_box = ActionBarBox(self)
        self.live_play_btn = QPushButton("▶︎ 再生")
        self.live_play_btn.setObjectName("actionBarBtn")
        self.live_play_btn.setFixedWidth(70)
        self.live_play_btn.setEnabled(False)
        self.live_play_btn.clicked.connect(self._on_live_play_clicked)
        action_box.bar_layout.addWidget(self.live_play_btn)

        self.live_rec_btn = QPushButton("● 録音")
        self.live_rec_btn.setObjectName("actionBarBtn")
        self.live_rec_btn.setFixedWidth(70)
        self.live_rec_btn.setEnabled(False)
        self.live_rec_btn.clicked.connect(self._on_live_rec_clicked)
        action_box.bar_layout.addWidget(self.live_rec_btn)

        self.fav_btn = QPushButton("★ マイラジオ登録")
        self.fav_btn.setObjectName("actionBarBtn")
        self.fav_btn.setFixedWidth(124)
        self.fav_btn.setEnabled(False)
        self.fav_btn.clicked.connect(self._on_fav_clicked)
        action_box.bar_layout.addWidget(self.fav_btn)

        action_box.bar_layout.addStretch()
        layout.addWidget(action_box)

        # Schedule bar: 番組表   日付 [combo]
        sched_row = QHBoxLayout()
        sched_row.setSpacing(8)
        sched_lbl = QLabel("番組表")
        sched_lbl.setStyleSheet("font-size: 13px;")
        sched_row.addWidget(sched_lbl)
        sched_row.addSpacing(28)

        date_lbl = QLabel("日付")
        date_lbl.setStyleSheet("font-size: 13px;")
        sched_row.addWidget(date_lbl)

        self.date_combo = QComboBox()
        self.date_combo.setFixedWidth(110)
        self.date_combo.currentIndexChanged.connect(self._on_date_changed)
        sched_row.addWidget(self.date_combo)

        self.program_loading_bar = QProgressBar()
        self.program_loading_bar.setFixedSize(120, 14)
        self.program_loading_bar.setTextVisible(False)
        self.program_loading_bar.setRange(0, 0)
        self.program_loading_bar.setVisible(False)
        sched_row.addWidget(self.program_loading_bar)

        self.schedule_note_label = QLabel("")
        self.schedule_note_label.setStyleSheet("font-size: 11px; color: palette(placeholder-text);")
        sched_row.addWidget(self.schedule_note_label)

        self.open_ondemand_btn = QPushButton("聴き逃しを開く")
        self.open_ondemand_btn.setObjectName("actionBarBtn")
        self.open_ondemand_btn.setVisible(False)
        self.open_ondemand_btn.clicked.connect(self.open_ondemand_requested.emit)
        sched_row.addWidget(self.open_ondemand_btn)

        sched_row.addStretch()
        layout.addLayout(sched_row)

        # 4 列の番組表: 再生(50) | 録音(50) | 時間(86) | 番組名(stretch)
        self.program_table = _create_table(["再生", "録音", "時間", "番組名"], [50, 50, 86, None], self)
        self.program_table.itemSelectionChanged.connect(self._on_program_row_selected)
        layout.addWidget(self.program_table, stretch=1)

    def _build_ondemand_page(self) -> None:
        layout = QVBoxLayout(self.ondemand_page)
        layout.setContentsMargins(12, 8, 12, 10)
        layout.setSpacing(6)

        # Top framed bar (NSBox height 36px): Title on left, ★ マイラジオ登録 on right
        top_box = ActionBarBox(self)
        self.ondemand_header = QLabel("らじる★らじる 聴き逃しサービス")
        self.ondemand_header.setStyleSheet("font-size: 14px; font-weight: bold;")
        top_box.bar_layout.addWidget(self.ondemand_header)
        top_box.bar_layout.addStretch()

        self.ondemand_loading_bar = QProgressBar()
        self.ondemand_loading_bar.setFixedSize(100, 14)
        self.ondemand_loading_bar.setTextVisible(False)
        self.ondemand_loading_bar.setRange(0, 0)
        self.ondemand_loading_bar.setVisible(False)
        top_box.bar_layout.addWidget(self.ondemand_loading_bar)

        self.ondemand_fav_btn = QPushButton("★ マイラジオ登録")
        self.ondemand_fav_btn.setObjectName("actionBarBtn")
        self.ondemand_fav_btn.setFixedWidth(124)
        self.ondemand_fav_btn.clicked.connect(self._on_fav_clicked)
        top_box.bar_layout.addWidget(self.ondemand_fav_btn)
        layout.addWidget(top_box)

        # 固定比率の 2 段テーブル（337px : 185px、スプリッタなし）
        self.series_table = _create_table(["時間", "番組名"], [105, None], self)
        self.series_table.cellClicked.connect(self._on_series_row_clicked)
        layout.addWidget(self.series_table, stretch=337)

        self.episode_table = _create_table(["再生", "録音", "時間", "番組名"], [50, 50, 170, None], self)
        layout.addWidget(self.episode_table, stretch=185)

    def apply_column_widths(self, saved: dict[str, list[int]]) -> None:
        """永続化された列幅を各番組一覧テーブルへ復元する。

        最終列（番組名）は stretchLastSection に任せて横スクロール発生を防ぐ。
        """
        self._restoring_column_widths = True
        try:
            for key, tbl in self._tables.items():
                widths = saved.get(key)
                if not widths or len(widths) != tbl.columnCount():
                    continue
                for idx in range(tbl.columnCount() - 1):
                    tbl.setColumnWidth(idx, max(MIN_COLUMN_WIDTH, widths[idx]))
        finally:
            self._restoring_column_widths = False

    def _on_column_resized(self, table_key: str) -> None:
        if self._restoring_column_widths:
            return
        tbl = self._tables[table_key]
        widths = [tbl.columnWidth(i) for i in range(tbl.columnCount())]
        self.column_widths_changed.emit(table_key, widths)

    def show_station(self, station: Station, dates: list[date], is_favorite: bool) -> None:
        self._station = station
        self.stack.setCurrentIndex(0)
        self.station_title.setText(station.name)
        self.set_favorite_state(is_favorite)
        self.fav_btn.setEnabled(True)
        self.live_play_btn.setEnabled(True)
        self.live_rec_btn.setEnabled(True)

        self._set_header_image(station.logo_url)
        self.onair_time_label.setText("--:--〜--:--")
        self.program_name_label.setText("")
        self.program_desc_label.setText("")

        self.date_combo.blockSignals(True)
        self.date_combo.clear()
        today = today_jst()
        target_idx = len(dates) - 1 if dates else 0
        for idx, d in enumerate(dates):
            self.date_combo.addItem(_format_date_label(d), d)
            if d == today:
                target_idx = idx
        if dates:
            self.date_combo.setCurrentIndex(target_idx)
        self.date_combo.blockSignals(False)

        self.program_table.setRowCount(0)
        self.program_loading_bar.setVisible(True)
        is_radiru = station.service == ServiceType.RADIRU
        self.schedule_note_label.setText("※ 放送中の番組のみ再生・録音可" if is_radiru else "")
        self.open_ondemand_btn.setVisible(is_radiru)

    def set_ui_scale(self, scale: float) -> None:
        """表示倍率に合わせてテーブルの行高を更新する。"""
        self._ui_scale = max(0.75, min(2.0, float(scale)))
        prog_h = max(20, int(round(26 * self._ui_scale)))
        series_h = max(20, int(round(24 * self._ui_scale)))
        for row in range(self.program_table.rowCount()):
            self.program_table.setRowHeight(row, prog_h)
        for row in range(self.episode_table.rowCount()):
            self.episode_table.setRowHeight(row, prog_h)
        for row in range(self.series_table.rowCount()):
            self.series_table.setRowHeight(row, series_h)

    def set_favorite_state(self, is_favorite: bool) -> None:
        label = "★ マイラジオ解除" if is_favorite else "★ マイラジオ登録"
        self.fav_btn.setText(label)
        self.ondemand_fav_btn.setText(label)

    def selected_date(self) -> date:
        d = self.date_combo.currentData()
        return d if isinstance(d, date) else today_jst()

    def set_programs(self, programs: list[Program]) -> None:
        self._programs = list(programs)
        self.program_table.setRowCount(0)
        self.program_loading_bar.setVisible(False)

        on_air_prog: Program | None = None
        on_air_row: int | None = None

        for prog in programs:
            row = self.program_table.rowCount()
            self.program_table.insertRow(row)
            self.program_table.setRowHeight(row, max(20, int(round(26 * self._ui_scale))))

            can_play_live = prog.is_on_air
            can_tf = prog.can_timefree and prog.is_past

            if prog.is_on_air:
                on_air_prog = prog
                on_air_row = row

            if can_play_live or can_tf:
                self.program_table.setCellWidget(
                    row, 0, _make_table_button("▶︎", lambda _c=False, p=prog: self._emit_program_play(p))
                )
                self.program_table.setCellWidget(
                    row, 1, _make_table_button("●", lambda _c=False, p=prog: self._emit_program_record(p))
                )

            time_str = f"{prog.start_time.strftime('%H:%M')}〜{prog.end_time.strftime('%H:%M')}"
            self.program_table.setItem(row, 2, QTableWidgetItem(time_str))

            title_item = QTableWidgetItem(prog.title)
            if prog.description:
                title_item.setToolTip(html.escape(prog.description[:300]))
            self.program_table.setItem(row, 3, title_item)

        if on_air_prog is not None and on_air_row is not None:
            self._display_program_meta(on_air_prog)
            self.program_table.selectRow(on_air_row)
            item = self.program_table.item(on_air_row, 2)
            if item is not None:
                self.program_table.scrollToItem(item, QAbstractItemView.ScrollHint.PositionAtCenter)
            self.program_table.horizontalScrollBar().setValue(0)
        elif programs:
            self._display_program_meta(programs[0])
        else:
            self.onair_time_label.setText("--:--〜--:--")
            self.program_name_label.setText("番組情報無し")
            self.program_desc_label.setText("")

    def show_programs_error(self, message: str) -> None:
        """番組表の取得に失敗したことを局画面内に表示する。

        Args:
            message: 失敗の原因（例外メッセージ）。
        """
        self._programs = []
        self.program_table.setRowCount(0)
        self.program_loading_bar.setVisible(False)
        self.onair_time_label.setText("--:--〜--:--")
        self.program_name_label.setText("番組表を取得できませんでした")
        self.program_desc_label.setText(message)

    def show_ondemand_series(
        self,
        series_list: list[OnDemandSeries],
        *,
        station: Station | None = None,
        gogaku: bool = False,
        is_favorite: bool = False,
        loading: bool = False,
    ) -> None:
        if station is not None:
            self._station = station
        self.stack.setCurrentIndex(1)
        self.ondemand_header.setText(
            "NHKゴガク(聴き逃し)" if gogaku else "らじる★らじる 聴き逃しサービス"
        )
        self.set_favorite_state(is_favorite)
        self.ondemand_fav_btn.setEnabled(self._station is not None)
        self.ondemand_loading_bar.setVisible(loading)

        self._series_list = list(series_list)
        self.series_table.setRowCount(0)
        self.episode_table.setRowCount(0)

        for series in self._series_list:
            row = self.series_table.rowCount()
            self.series_table.insertRow(row)
            self.series_table.setRowHeight(row, max(20, int(round(24 * self._ui_scale))))
            self.series_table.setItem(row, 0, QTableWidgetItem(series.onair_date or ""))
            self.series_table.setItem(row, 1, QTableWidgetItem(series.display_title))

    def set_ondemand_episodes(self, episodes: list[OnDemandEpisode]) -> None:
        self.ondemand_loading_bar.setVisible(False)
        self.episode_table.setRowCount(0)
        for ep in episodes:
            row = self.episode_table.rowCount()
            self.episode_table.insertRow(row)
            self.episode_table.setRowHeight(row, max(20, int(round(26 * self._ui_scale))))

            self.episode_table.setCellWidget(
                row, 0, _make_table_button("▶︎", lambda _c=False, e=ep: self.ondemand_play_requested.emit(e))
            )
            self.episode_table.setCellWidget(
                row, 1, _make_table_button("●", lambda _c=False, e=ep: self.ondemand_record_requested.emit(e))
            )
            self.episode_table.setItem(row, 2, QTableWidgetItem(ep.onair_date))
            self.episode_table.setItem(row, 3, QTableWidgetItem(ep.episode_title))

    def show_ondemand_error(self) -> None:
        """聴き逃し一覧／エピソード取得失敗時にローディング表示を終了する。"""
        self.ondemand_loading_bar.setVisible(False)

    def _display_program_meta(self, prog: Program, *, debounce_image: bool = False) -> None:
        self.onair_time_label.setText(
            f"{prog.start_time.strftime('%H:%M')}〜{prog.end_time.strftime('%H:%M')}"
        )
        self.program_name_label.setText(prog.title or "番組名情報なし")
        desc_parts = []
        if prog.performer:
            desc_parts.append(f"出演者：{prog.performer}")
        if prog.description:
            desc_parts.append(prog.description)
        full_desc = "  ".join(desc_parts)
        self.program_desc_label.setText(full_desc[:180] + (" ..." if len(full_desc) > 180 else ""))
        self.program_desc_label.setToolTip(html.escape(full_desc))

        img_url = prog.image_url or (self._station.logo_url if self._station else "")
        self._set_header_image(img_url, debounce=debounce_image)

    def _set_header_image(self, url: str, *, debounce: bool = False) -> None:
        self._current_image_url = url
        self._image_debounce_timer.stop()
        if self._station is not None:
            self.logo_view.setPixmap(make_station_placeholder_pixmap(self._station, 156, 96))
        else:
            self.logo_view.clear()
        if not url:
            self._pending_image_url = ""
            return
        cached = self._image_loader.get_cached(url)
        if cached is not None:
            self._pending_image_url = ""
            self._apply_header_pixmap(cached)
            return
        if debounce:
            self._pending_image_url = url
            self._image_debounce_timer.start()
            return
        self._pending_image_url = ""
        loaded = self._image_loader.request(url)
        if loaded is not None:
            self._apply_header_pixmap(loaded)

    def _flush_pending_image_request(self) -> None:
        url = self._pending_image_url
        self._pending_image_url = ""
        if url and url == self._current_image_url:
            loaded = self._image_loader.request(url)
            if loaded is not None:
                self._apply_header_pixmap(loaded)

    def _apply_header_pixmap(self, pixmap: QPixmap) -> None:
        if pixmap.isNull():
            return
        scaled = pixmap.scaled(
            156,
            96,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.logo_view.setPixmap(scaled)

    def _on_image_ready(self, url: str, pixmap: QPixmap) -> None:
        if url and url == self._current_image_url:
            self._apply_header_pixmap(pixmap)

    def _on_program_row_selected(self) -> None:
        rows = self.program_table.selectionModel().selectedRows()
        if not rows:
            return
        row = rows[0].row()
        if 0 <= row < len(self._programs):
            self._display_program_meta(self._programs[row], debounce_image=True)

    def _on_fav_clicked(self) -> None:
        if self._station is not None:
            self.favorite_toggled.emit(self._station)

    def _on_live_play_clicked(self) -> None:
        if self._station is not None:
            self.live_play_requested.emit(self._station)

    def _on_live_rec_clicked(self) -> None:
        if self._station is not None:
            self.live_record_requested.emit(self._station)

    def _on_date_changed(self, _index: int) -> None:
        if self._station is not None:
            self.program_loading_bar.setVisible(True)
            self.date_changed.emit(self._station, self.selected_date())

    def _emit_program_play(self, prog: Program) -> None:
        if self._station is not None:
            self.program_play_requested.emit(self._station, prog)

    def _emit_program_record(self, prog: Program) -> None:
        if self._station is not None:
            self.program_record_requested.emit(self._station, prog)

    def _on_series_row_clicked(self, row: int, _col: int) -> None:
        if 0 <= row < len(self._series_list):
            self.ondemand_loading_bar.setVisible(True)
            self.ondemand_series_selected.emit(self._series_list[row])
