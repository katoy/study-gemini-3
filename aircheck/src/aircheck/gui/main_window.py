from __future__ import annotations

import logging
import threading
from datetime import date, datetime
from pathlib import Path

from PySide6.QtCore import QThreadPool
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QMessageBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from aircheck import APP_DISPLAY_NAME, __version__
from aircheck.core.catalog import probe_audio_duration, update_local_catalog
from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.filename import build_recording_path, station_subfolder_rel
from aircheck.core.models import (
    AreaInfo,
    OnDemandEpisode,
    OnDemandSeries,
    Program,
    SaveTarget,
    ServiceType,
    Station,
)
from aircheck.core.timeutil import now_jst
from aircheck.gui.help_dialog import HelpDialog
from aircheck.gui.recording_dialog import RecordingDialog
from aircheck.gui.tabs.my_radio_tab import MyRadioTab
from aircheck.gui.tabs.search_tab import SearchStationTab
from aircheck.gui.tabs.settings_tab import SettingsTab
from aircheck.gui.tabs.station_detail_tab import StationDetailTab
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.gui.widgets.mac_controls import apply_app_style
from aircheck.gui.workers import FunctionWorker
from aircheck.media.player import RadioPlayer
from aircheck.media.recorder import RadioRecorder
from aircheck.services.gdrive import GoogleDriveClient
from aircheck.services.radiko import RadikoClient
from aircheck.services.radiru import NHK_BRAND_LOGO, NHK_GOGAKU_LOGO, RadiruClient

logger = logging.getLogger(__name__)

RESOURCES_DIR = Path(__file__).resolve().parent.parent / "resources"
APP_ICON_PATH = RESOURCES_DIR / "app_icon.png"
HELP_HOWTO_PATH = RESOURCES_DIR / "help_howto.md"
HELP_FAQ_PATH = RESOURCES_DIR / "help_faq.md"


def _make_ondemand_stations() -> list[Station]:
    """らじる★らじるの局一覧に追加する NHK 聞き逃し用の仮想カード。"""
    return [
        Station(
            station_id="ondemand",
            name="聴き逃しサービス",
            service=ServiceType.RADIRU_ONDEMAND,
            area_id="tokyo",
            logo_url=NHK_BRAND_LOGO,
        ),
        Station(
            station_id="gogakuondemand",
            name="NHKゴガク(聴き逃し)",
            service=ServiceType.RADIRU_GOGAKU,
            area_id="tokyo",
            logo_url=NHK_GOGAKU_LOGO,
        ),
    ]


class MainWindow(QMainWindow):
    """メインウィンドウ（800x600、4 タブ構成）。"""

    def __init__(
        self,
        config_store: ConfigStore | None = None,
        auto_load: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(APP_DISPLAY_NAME)
        self.resize(800, 600)
        self.setMinimumSize(760, 540)
        if APP_ICON_PATH.exists():
            self.setWindowIcon(QIcon(str(APP_ICON_PATH)))

        self.store = config_store or ConfigStore()
        self.settings = self.store.load_settings()
        self.radiko_password = self.store.get_radiko_password(self.settings.radiko_email)

        self.radiko = RadikoClient()
        self.radiru = RadiruClient()
        self.recorder = RadioRecorder(ffmpeg_path=self.settings.ffmpeg_path)
        self.player = RadioPlayer.from_settings(self.settings)
        self.thread_pool = QThreadPool.globalInstance()
        self._active_workers: set[FunctionWorker] = set()
        self._recording_dialogs: list[RecordingDialog] = []
        self._closing = False
        self._service_req_id = 0
        self._stations_req_id = 0
        self._programs_req_id = 0
        self._ondemand_series_req_id = 0
        self._ondemand_ep_req_id = 0
        self.image_loader = ImageLoader(parent=self)

        self._build_menu_bar()
        self._build_ui()
        self._connect_signals()
        self._refresh_favorites_ui()
        self._apply_ui_scale(self.settings.ui_scale, resize_window=(self.settings.ui_scale != 1.0))

        # お気に入りがあればマイラジオ、なければ放送局を探すタブで開始する
        self.tabs.setCurrentIndex(0 if self.my_radio_tab.count() > 0 else 1)

        if auto_load:
            self._init_load()

    def _build_menu_bar(self) -> None:
        """メニューバー（アプリ名 / Window / ヘルプ）を構築する。"""
        menu_bar = self.menuBar()

        # アプリメニュー
        app_menu = menu_bar.addMenu(APP_DISPLAY_NAME)
        about_act = QAction(f"{APP_DISPLAY_NAME} について", self)
        about_act.setMenuRole(QAction.MenuRole.AboutRole)
        about_act.triggered.connect(self._show_about)
        app_menu.addAction(about_act)

        app_menu.addSeparator()

        pref_act = QAction("プレファレンス…", self)
        pref_act.setMenuRole(QAction.MenuRole.PreferencesRole)
        pref_act.setShortcut(QKeySequence("Ctrl+,"))
        pref_act.triggered.connect(lambda: self.tabs.setCurrentWidget(self.settings_tab))
        app_menu.addAction(pref_act)

        app_menu.addSeparator()

        quit_act = QAction("終了", self)
        quit_act.setMenuRole(QAction.MenuRole.QuitRole)
        quit_act.setShortcut(QKeySequence("Ctrl+Q"))
        quit_act.triggered.connect(self.close)
        app_menu.addAction(quit_act)

        # Window menu
        window_menu = menu_bar.addMenu("Window")
        minimize_act = QAction("しまう", self)
        minimize_act.setShortcut(QKeySequence("Ctrl+M"))
        minimize_act.triggered.connect(self.showMinimized)
        window_menu.addAction(minimize_act)

        # Help menu (ヘルプ)
        help_menu = menu_bar.addMenu("ヘルプ")
        howto_act = QAction("操作説明", self)
        howto_act.triggered.connect(lambda: self._show_help("操作説明", HELP_HOWTO_PATH))
        help_menu.addAction(howto_act)

        faq_act = QAction("FAQ", self)
        faq_act.triggered.connect(lambda: self._show_help("FAQ", HELP_FAQ_PATH))
        help_menu.addAction(faq_act)

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        main_layout = QVBoxLayout(central)
        main_layout.setContentsMargins(6, 6, 6, 6)
        main_layout.setSpacing(0)

        # 4 タブ構成
        self.tabs = QTabWidget(self)
        self.my_radio_tab = MyRadioTab(image_loader=self.image_loader, parent=self)
        self.search_tab = SearchStationTab(image_loader=self.image_loader, parent=self)
        self.detail_tab = StationDetailTab(image_loader=self.image_loader, parent=self)
        self.detail_tab.apply_column_widths(self.settings.table_column_widths)
        self.settings_tab = SettingsTab(
            self.settings,
            self.radiko_password,
            parent=self,
            gdrive_connected=self._make_gdrive_client().is_connected(),
        )

        self.tabs.addTab(self.my_radio_tab, "マイラジオ")
        self.tabs.addTab(self.search_tab, "ラジオ局を選ぶ")
        self.tabs.addTab(self.detail_tab, "ラジオ局")
        self.tabs.addTab(self.settings_tab, "設定")
        main_layout.addWidget(self.tabs)

    def _connect_signals(self) -> None:
        self.my_radio_tab.station_selected.connect(self._open_station_detail)
        self.my_radio_tab.favorite_removed.connect(self._toggle_favorite)

        self.search_tab.service_changed.connect(self._on_service_changed)
        self.search_tab.area_changed.connect(self._on_area_changed)
        self.search_tab.station_selected.connect(self._open_station_detail)

        self.detail_tab.favorite_toggled.connect(self._toggle_favorite)
        self.detail_tab.date_changed.connect(self._load_station_programs)
        self.detail_tab.live_play_requested.connect(self._play_live_station)
        self.detail_tab.live_record_requested.connect(self._record_live_station)
        self.detail_tab.program_play_requested.connect(self._play_program)
        self.detail_tab.program_record_requested.connect(self._record_program)
        self.detail_tab.ondemand_series_selected.connect(self._load_ondemand_episodes)
        self.detail_tab.ondemand_play_requested.connect(self._play_ondemand_episode)
        self.detail_tab.ondemand_record_requested.connect(self._record_ondemand_episode)
        self.detail_tab.open_ondemand_requested.connect(self._open_ondemand_shortcut)
        self.detail_tab.column_widths_changed.connect(self._on_column_widths_changed)

        self.settings_tab.settings_saved.connect(self._on_settings_saved)
        self.settings_tab.radiko_login_test_requested.connect(self._test_radiko_login)
        self.settings_tab.gdrive_auth_requested.connect(self._connect_gdrive)
        self.settings_tab.gdrive_disconnect_requested.connect(self._disconnect_gdrive)

    def _run_async(self, fn, on_success, on_error=None) -> None:
        if self._closing:
            return
        worker = FunctionWorker(fn)
        self._active_workers.add(worker)

        def _cleanup_success(res):
            self._active_workers.discard(worker)
            if self._closing:
                return
            on_success(res)

        def _cleanup_error(msg):
            self._active_workers.discard(worker)
            if self._closing:
                return
            if on_error:
                on_error(msg)
            else:
                # 失敗を黙って空表示にせず、原因をユーザーに知らせる（詳細はログに記録済み）
                self.search_tab.set_loading(False)
                QMessageBox.warning(self, "通信エラー", f"データを取得できませんでした。\n\n{msg}")

        worker.signals.finished.connect(_cleanup_success)
        worker.signals.error.connect(_cleanup_error)
        self.thread_pool.start(worker)

    def _init_load(self) -> None:
        if self.settings.radiko_email and self.radiko_password:
            def _on_auto_login(ok: bool) -> None:
                if not ok:
                    logger.warning("起動時の radiko プレミアム自動ログインに失敗しました")

            self._run_async(
                lambda: self.radiko.login(self.settings.radiko_email, self.radiko_password),
                _on_auto_login,
                # 起動のたびにダイアログが出ないよう、自動ログインの失敗はログのみに残す
                lambda msg: logger.warning("起動時の radiko 自動ログインで通信エラー: %s", msg),
            )
        self._on_service_changed(ServiceType.RADIKO)

    def _refresh_favorites_ui(self) -> None:
        self.my_radio_tab.set_favorites(self.store.load_favorites())

    def _toggle_favorite(self, station: Station) -> None:
        is_fav = self.store.toggle_favorite(station)
        self._refresh_favorites_ui()
        self.detail_tab.set_favorite_state(is_fav)

    def _on_service_changed(self, service: ServiceType) -> None:
        self._service_req_id += 1
        req_id = self._service_req_id
        if service == ServiceType.RADIKO:
            self.search_tab.set_loading(True)
            areas = self.radiko.list_areas(include_all=True)

            def _detect():
                try:
                    return self.radiko.detect_area()
                except Exception:
                    logger.exception("radiko のエリア判定に失敗したため JP13 を使用します")
                    return "JP13"

            def _after_detect(area_id: str) -> None:
                if req_id != self._service_req_id:
                    return
                self.search_tab.set_areas(areas, select_area_id=area_id)
                cur = self.search_tab.current_area()
                if cur is not None:
                    self._on_area_changed(cur)

            self._run_async(_detect, _after_detect)
        elif service == ServiceType.RADIRU:
            self.search_tab.set_loading(True)

            def _after_areas(areas: list[AreaInfo]) -> None:
                if req_id != self._service_req_id:
                    return
                self.search_tab.set_areas(areas, select_area_id="all")
                cur = self.search_tab.current_area()
                if cur is not None:
                    self._on_area_changed(cur)

            self._run_async(lambda: self.radiru.list_areas(include_all=True), _after_areas)

    def _on_area_changed(self, area: AreaInfo) -> None:
        self._stations_req_id += 1
        req_id = self._stations_req_id
        self.search_tab.set_loading(True)

        def _apply_stations(stations: list[Station]) -> None:
            if req_id != self._stations_req_id:
                return
            self.search_tab.set_stations(stations)

        if area.service == ServiceType.RADIKO:
            self._run_async(
                lambda: self.radiko.get_stations(area.area_id),
                _apply_stations,
            )
        elif area.service == ServiceType.RADIRU:
            def _fetch_radiru_with_ondemand() -> list[Station]:
                stations = self.radiru.get_stations(area.area_id)
                return [*stations, *_make_ondemand_stations()]

            self._run_async(_fetch_radiru_with_ondemand, _apply_stations)

    def _open_ondemand_shortcut(self) -> None:
        self._open_station_detail(_make_ondemand_stations()[0])

    def _open_station_detail(self, station: Station) -> None:
        if station.service in (ServiceType.RADIRU_ONDEMAND, ServiceType.RADIRU_GOGAKU):
            self._load_ondemand_series(
                station=station,
                gogaku=(station.service == ServiceType.RADIRU_GOGAKU),
            )
            return

        dates = (
            self.radiko.available_dates()
            if station.service == ServiceType.RADIKO
            else self.radiru.available_dates()
        )
        is_fav = self.store.is_favorite(station)
        self.detail_tab.show_station(station, dates, is_fav)
        self.tabs.setCurrentWidget(self.detail_tab)
        self._load_station_programs(station, self.detail_tab.selected_date())

    def _load_station_programs(self, station: Station, target_date: date) -> None:
        self._programs_req_id += 1
        req_id = self._programs_req_id

        def _on_ok(programs: list[Program]) -> None:
            if req_id != self._programs_req_id:
                return
            self.detail_tab.set_programs(programs)

        def _on_err(msg: str) -> None:
            if req_id != self._programs_req_id:
                return
            self.detail_tab.show_programs_error(msg)

        if station.service == ServiceType.RADIKO:
            self._run_async(
                lambda: self.radiko.get_programs_by_date(
                    station.area_id or "JP13", target_date, station_id=station.station_id
                ),
                _on_ok,
                _on_err,
            )
        else:
            self._run_async(
                lambda: self.radiru.get_programs_by_date(
                    station.area_id or "tokyo", station.channel_key or "r1", target_date
                ),
                _on_ok,
                _on_err,
            )

    def _load_ondemand_series(self, station: Station, gogaku: bool) -> None:
        self._ondemand_series_req_id += 1
        req_id = self._ondemand_series_req_id
        is_fav = self.store.is_favorite(station)
        self.detail_tab.show_ondemand_series(
            [], station=station, gogaku=gogaku, is_favorite=is_fav, loading=True
        )
        self.tabs.setCurrentWidget(self.detail_tab)

        def _done(series_list: list[OnDemandSeries]) -> None:
            if req_id != self._ondemand_series_req_id:
                return
            self.detail_tab.show_ondemand_series(
                series_list,
                station=station,
                gogaku=gogaku,
                is_favorite=self.store.is_favorite(station),
                loading=False,
            )

        def _err(msg: str) -> None:
            if req_id != self._ondemand_series_req_id:
                return
            self.detail_tab.show_ondemand_error()
            QMessageBox.warning(self, "通信エラー", f"聴き逃し番組一覧を取得できませんでした。\n\n{msg}")

        self._run_async(lambda: self.radiru.get_ondemand_series(gogaku=gogaku), _done, _err)

    def _load_ondemand_episodes(self, series: OnDemandSeries) -> None:
        self._ondemand_ep_req_id += 1
        req_id = self._ondemand_ep_req_id

        def _done(episodes: list[OnDemandEpisode]) -> None:
            if req_id != self._ondemand_ep_req_id:
                return
            self.detail_tab.set_ondemand_episodes(episodes)

        def _err(msg: str) -> None:
            if req_id != self._ondemand_ep_req_id:
                return
            self.detail_tab.show_ondemand_error()
            QMessageBox.warning(self, "通信エラー", f"エピソード一覧を取得できませんでした。\n\n{msg}")

        self._run_async(
            lambda: self.radiru.get_ondemand_episodes(series.site_id, series.corner_site_id),
            _done,
            _err,
        )

    def _start_playback(
        self,
        stream_url: str,
        title: str,
        headers: dict[str, str] | None = None,
    ) -> None:
        try:
            self.player.play(stream_url, title=title, headers=headers)
        except Exception as exc:
            logger.exception("再生の開始に失敗しました: %s", title)
            QMessageBox.warning(self, "再生出来ません", f"再生を開始できませんでした:\n{exc}")

    def _resolve_live_stream(self, station: Station, on_ready) -> None:
        if station.service == ServiceType.RADIKO:
            self._run_async(
                lambda: self.radiko.get_live_stream(station.station_id),
                lambda res: on_ready(res[0], res[1]),
            )
            return
        if not station.stream_url:
            QMessageBox.warning(self, "再生出来ません", "ストリーム URL が取得できませんでした。")
            return
        on_ready(station.stream_url, None)

    def _play_live_station(self, station: Station) -> None:
        self._resolve_live_stream(
            station,
            lambda url, headers: self._start_playback(url, f"{station.name} (ライブ)", headers),
        )

    def _play_program(self, station: Station, program: Program) -> None:
        if program.is_on_air:
            self._play_live_station(station)
            return
        if station.service == ServiceType.RADIKO and program.can_timefree:
            self._run_async(
                lambda: self.radiko.get_timefree_stream(
                    station.station_id, program.start_time, program.end_time
                ),
                lambda res: self._start_playback(res[0], f"{program.title} (TimeFree)", res[1]),
            )
            return
        QMessageBox.information(self, "再生できません", "この番組は現在再生できません（放送終了済み、またはタイムフリー非対応）。")

    def _play_ondemand_episode(self, ep: OnDemandEpisode) -> None:
        self._start_playback(ep.stream_url, f"{ep.series_title} - {ep.episode_title}")

    def _start_recording_job(
        self,
        *,
        title: str,
        station_name: str,
        service: ServiceType,
        stream_url: str,
        headers: dict[str, str] | None = None,
        timestamp: datetime | None = None,
        duration_sec: int | None = None,
        is_timefree: bool = False,
    ) -> None:
        fmt = self.settings.format_enum
        out_path = build_recording_path(
            self.settings.save_path,
            station_name=station_name,
            title=title,
            ext=fmt.value,
            timestamp=timestamp,
            is_timefree=is_timefree,
        )

        dlg_lock = threading.Lock()
        dlg_holder: list[RecordingDialog] = []
        pending_progress: list = []

        def _forward_progress(progress) -> None:
            with dlg_lock:
                if dlg_holder:
                    dlg = dlg_holder[0]
                else:
                    pending_progress.append(progress)
                    return
            dlg.handle_progress_from_thread(progress)

        post_upload = None
        on_recorded = None
        if self.settings.save_target_enum == SaveTarget.GDRIVE:
            if not self._make_gdrive_client().is_connected():
                QMessageBox.warning(
                    self,
                    "Google Drive 未接続",
                    "Google Drive へ直接アップロードするには、設定タブの「Google Drive に接続」ボタンからログインしてください。",
                )
                return

            def _do_gdrive_upload(path: Path) -> None:
                self._upload_recording_to_gdrive(path, station_name=station_name)

            post_upload = _do_gdrive_upload
        else:
            save_root = self.settings.save_path

            def _do_local_catalog(_path: Path) -> None:
                update_local_catalog(save_root)

            on_recorded = _do_local_catalog

        try:
            job = self.recorder.start_recording(
                title=title,
                station_name=station_name,
                service=service,
                stream_url=stream_url,
                output_path=out_path,
                output_format=fmt,
                headers=headers,
                duration_sec=duration_sec,
                is_timefree=is_timefree,
                on_progress=_forward_progress,
                post_upload=post_upload,
                on_recorded=on_recorded,
            )
        except Exception as exc:
            logger.exception("録音の開始に失敗しました")
            QMessageBox.warning(self, "録音開始出来ません", f"録音を開始できませんでした:\n{exc}")
            return

        dlg = RecordingDialog(self.recorder, job, self)
        with dlg_lock:
            dlg_holder.append(dlg)
            buffered = list(pending_progress)
            pending_progress.clear()
        self._recording_dialogs.append(dlg)
        dlg.finished.connect(
            lambda _res, d=dlg: self._recording_dialogs.remove(d)
            if d in self._recording_dialogs
            else None
        )
        for prog in buffered:
            dlg.handle_progress_from_thread(prog)
        dlg.show()
        dlg.raise_()

    def _record_live_station(self, station: Station) -> None:
        self._resolve_live_stream(
            station,
            lambda url, headers: self._start_recording_job(
                title=f"{station.name}_Live",
                station_name=station.name,
                service=station.service,
                stream_url=url,
                headers=headers,
            ),
        )

    def _record_program(self, station: Station, program: Program) -> None:
        if program.is_on_air:
            remaining = max(1, int((program.end_time - now_jst()).total_seconds()))
            self._resolve_live_stream(
                station,
                lambda url, headers: self._start_recording_job(
                    title=program.title,
                    station_name=station.name,
                    service=station.service,
                    stream_url=url,
                    headers=headers,
                    timestamp=program.start_time,
                    duration_sec=remaining,
                ),
            )
            return
        if station.service == ServiceType.RADIKO and program.can_timefree:
            duration = max(0, int((program.end_time - program.start_time).total_seconds()))
            self._run_async(
                # 録音は番組全体のプレイリストを先に作って高速取得する（再生は従来どおり）
                lambda: self.radiko.get_timefree_record_source(
                    station.station_id, program.start_time, program.end_time
                ),
                lambda res: self._start_recording_job(
                    title=program.title,
                    station_name=station.name,
                    service=station.service,
                    stream_url=res[0],
                    headers=res[1],
                    timestamp=program.start_time,
                    duration_sec=duration or None,
                    is_timefree=True,
                ),
            )
            return
        QMessageBox.information(self, "録音できません", "この番組は現在録音できません（放送終了済み、またはタイムフリー非対応）。")

    def _record_ondemand_episode(self, ep: OnDemandEpisode) -> None:
        current_station = self.detail_tab._station
        is_gogaku = current_station is not None and current_station.service == ServiceType.RADIRU_GOGAKU
        station_name = "NHKゴガク(聴き逃し)" if is_gogaku else "らじる★らじる 聴き逃しサービス"
        service = ServiceType.RADIRU_GOGAKU if is_gogaku else ServiceType.RADIRU_ONDEMAND
        title = ep.episode_title
        if ep.series_title and ep.series_title not in title:
            title = f"{ep.series_title} {title}"
        self._start_recording_job(
            title=title,
            station_name=station_name,
            service=service,
            stream_url=ep.stream_url,
            timestamp=ep.start_time,
            duration_sec=ep.duration_sec or None,
        )

    def _on_column_widths_changed(self, table_key: str, widths: list[int]) -> None:
        self.settings.table_column_widths[table_key] = list(widths)
        self.store.save_settings(self.settings)

    def _apply_ui_scale(self, scale: float, *, resize_window: bool = False) -> None:
        """表示倍率をアプリ全体のスタイル・テーブル行高・ウィンドウサイズへ即時反映する。"""
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_app_style(app, scale)
        self.detail_tab.set_ui_scale(scale)
        if resize_window:
            target_w = int(round(800 * scale))
            target_h = int(round(600 * scale))
            screen = self.screen() or (app.primaryScreen() if isinstance(app, QApplication) else None)
            if screen is not None:
                avail = screen.availableGeometry()
                if avail.width() > 0 and avail.height() > 0:
                    target_w = min(target_w, int(avail.width() * 0.92))
                    target_h = min(target_h, int(avail.height() * 0.92))
            self.resize(max(self.minimumWidth(), target_w), max(self.minimumHeight(), target_h))

    def _on_settings_saved(self, new_settings: AppSettings, password: str | None) -> None:
        old_email = self.settings.radiko_email
        old_scale = self.settings.ui_scale
        new_settings.table_column_widths = dict(self.settings.table_column_widths)
        self.settings = new_settings
        if password is not None:
            self.radiko_password = password
        try:
            self.store.save_settings(new_settings)
        except Exception as exc:
            logger.exception("設定ファイルの保存に失敗しました")
            QMessageBox.warning(self, "設定保存エラー", f"設定を保存できませんでした:\n{exc}")

        if new_settings.ui_scale != old_scale:
            self._apply_ui_scale(new_settings.ui_scale, resize_window=True)

        if password is not None:
            if old_email and old_email != new_settings.radiko_email:
                self.store.delete_radiko_password(old_email)
            if new_settings.radiko_email:
                self.store.set_radiko_password(new_settings.radiko_email, password)

        self.recorder.ffmpeg_path = new_settings.ffmpeg_path
        self.player.backend = new_settings.player_enum
        self.player.ffplay_path = new_settings.ffplay_path
        self.player.ffmpeg_path = new_settings.ffmpeg_path
        self.player.vlc_path = new_settings.vlc_path

    def _test_radiko_login(self, email: str, password: str) -> None:
        if not email or not password:
            self.settings_tab.show_login_result(False)
            return

        self._run_async(
            lambda: self.radiko.login(email, password),
            lambda ok: self.settings_tab.show_login_result(ok),
            lambda err: self.settings_tab.show_login_result(False, detail=err),
        )

    def _make_gdrive_client(self) -> GoogleDriveClient:
        return GoogleDriveClient(
            config_path=self.store.rclone_config_file,
            rclone_path=self.settings.rclone_path,
        )

    def _connect_gdrive(self) -> None:
        self._run_async(
            lambda: self._make_gdrive_client().connect(),
            lambda _res: self.settings_tab.show_gdrive_auth_result(True),
            lambda err: self.settings_tab.show_gdrive_auth_result(False, detail=err),
        )

    def _disconnect_gdrive(self) -> None:
        try:
            self._make_gdrive_client().disconnect()
            self.settings_tab.set_gdrive_connected(False)
        except Exception as exc:
            logger.exception("Google Drive の接続解除に失敗しました")
            QMessageBox.warning(self, "解除エラー", f"Google Drive の接続を解除できませんでした:\n{exc}")

    def _upload_recording_to_gdrive(self, file_path: Path, *, station_name: str = "") -> None:
        subfolder = station_subfolder_rel(station_name) if station_name else ""
        dur = probe_audio_duration(file_path)
        client = self._make_gdrive_client()
        client.upload_file(
            file_path,
            folder_name=self.settings.gdrive_folder_name,
            subfolder=subfolder,
        )
        if dur is not None:
            rel_key = f"{subfolder}/{file_path.name}" if subfolder else file_path.name
            client.update_catalog(
                folder_name=self.settings.gdrive_folder_name,
                known_durations={rel_key: dur},
            )
        else:
            client.update_catalog(folder_name=self.settings.gdrive_folder_name)
        if not self.settings.gdrive_keep_local:
            file_path.unlink(missing_ok=True)
        else:
            update_local_catalog(self.settings.save_path)

    def _show_help(self, title: str, markdown_path: Path) -> None:
        dlg = HelpDialog(title, markdown_path, self)
        dlg.exec()

    def _show_about(self) -> None:
        QMessageBox.about(
            self,
            f"{APP_DISPLAY_NAME} について",
            f"{APP_DISPLAY_NAME}\nバージョン {__version__}\n\nMIT License",
        )

    def closeEvent(self, event) -> None:  # type: ignore[override]
        self._closing = True
        self.player.stop()
        self.recorder.stop_all()
        for dlg in list(self._recording_dialogs):
            dlg.close()
        self.image_loader.close()
        if hasattr(self.thread_pool, "waitForDone"):
            self.thread_pool.waitForDone(1500)
        self.radiko.close()
        self.radiru.close()
        super().closeEvent(event)
