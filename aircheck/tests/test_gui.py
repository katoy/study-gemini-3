from __future__ import annotations

import os
from datetime import date, timedelta
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QContextMenuEvent, QMouseEvent, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox, QPushButton

from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import (
    AreaInfo,
    OnDemandEpisode,
    OnDemandSeries,
    Program,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    ServiceType,
    Station,
)
from aircheck.core.timeutil import now_jst, today_jst
from aircheck.gui import main_window as mw_mod
from aircheck.gui.help_dialog import HelpDialog
from aircheck.gui.main_window import APP_ICON_PATH, HELP_FAQ_PATH, HELP_HOWTO_PATH, MainWindow
from aircheck.gui.recording_dialog import RecordingDialog, _parse_time_seconds
from aircheck.gui.widgets import image_cache as ic_mod
from aircheck.gui.widgets import station_grid as sg_mod
from aircheck.gui.widgets.image_cache import ImageLoader, _ImageFetchTask
from aircheck.gui.widgets.mac_controls import apply_app_style
from aircheck.gui.widgets.path_bar import MacPathBar
from aircheck.gui.widgets.station_grid import (
    StationCard,
    StationCardGrid,
    _FlowLayout,
    make_station_placeholder_pixmap,
)
from aircheck.gui.workers import FunctionWorker
from aircheck.media.recorder import RadioRecorder


def _make_png_bytes() -> bytes:
    pix = QPixmap(16, 16)
    pix.fill(Qt.GlobalColor.blue)
    from PySide6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    pix.save(buf, "PNG")
    return bytes(buf.data())


def test_gui_workers_help_controls_and_pathbar(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    apply_app_style(app)

    # FunctionWorker success and error
    ok_res: list[object] = []
    err_res: list[str] = []
    w1 = FunctionWorker(lambda x: x + 1, 41)
    w1.signals.finished.connect(ok_res.append)
    w1.run()
    assert ok_res == [42]

    def _fail():
        raise ValueError("worker boom")

    w2 = FunctionWorker(_fail)
    w2.signals.error.connect(err_res.append)
    w2.run()
    assert err_res == ["worker boom"]

    # HelpDialog missing file branch
    missing_dlg = HelpDialog("Missing", tmp_path / "nope.md")
    assert "見つかりませんでした" in missing_dlg.viewer.toPlainText()
    missing_dlg.close()

    # MacPathBar repeated set_path cleans previous child widgets
    bar = MacPathBar(str(tmp_path))
    bar.set_path("relative/path")
    assert bar.path() == "relative/path"


def test_gui_image_cache_and_station_grid(tmp_path: Path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    png_bytes = _make_png_bytes()

    # _ImageFetchTask: disk cache hit, HTTP fetch + disk write, write OSError, HTTP exception
    cache_file = tmp_path / "cached.img"
    cache_file.write_bytes(png_bytes)
    received: list[tuple[str, bytes]] = []
    t_hit = _ImageFetchTask("https://img/hit.png", cache_file)
    t_hit.signals.loaded.connect(lambda u, d: received.append((u, d)))
    t_hit.run()
    assert len(received) == 1

    class FakeResp:
        status_code = 200
        headers: dict[str, str] = {}
        content = png_bytes

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def iter_bytes(self, _chunk=65536):
            yield self.content

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def stream(self, _method, url):
            if "fail" in url:
                raise httpx.ConnectError("err")
            return FakeResp()

    monkeypatch.setattr(ic_mod.httpx, "Client", FakeClient)

    t_http = _ImageFetchTask("https://img/net.png", tmp_path / "sub" / "net.img")
    t_http.signals.loaded.connect(lambda u, d: received.append((u, d)))
    t_http.run()
    assert len(received) == 2

    # OSError during cache write still emits loaded
    monkeypatch.setattr(Path, "write_bytes", lambda self, data: (_ for _ in ()).throw(OSError("ro")))
    t_ro = _ImageFetchTask("https://img/ro.png", tmp_path / "ro.img")
    t_ro.signals.loaded.connect(lambda u, d: received.append((u, d)))
    t_ro.run()
    assert len(received) == 3

    t_err = _ImageFetchTask("https://img/fail.png", tmp_path / "fail.img")
    t_err.run()

    # ImageLoader synchronous pool execution
    class SyncPool:
        def start(self, task):
            task.run()

    loader = ImageLoader(cache_dir=tmp_path / "ic")
    loader._pool = SyncPool()
    assert loader.request("") is None
    assert loader.get_cached("https://img/net2.png") is None
    ready: list[str] = []
    loader.image_ready.connect(lambda u, _p: ready.append(u))
    assert loader.request("https://img/net2.png") is None
    assert "https://img/net2.png" in ready
    assert loader.request("https://img/net2.png") is not None
    assert loader.get_cached("https://img/net2.png") is not None

    # in_flight guard
    loader._in_flight.add("https://img/busy.png")
    assert loader.request("https://img/busy.png") is None

    # StationCardGrid, StationCard, _FlowLayout
    nhk_st = Station("tokyo_r1", "NHK R1", ServiceType.RADIRU, "tokyo", logo_url="https://img/net2.png")
    radiko_st = Station("TBS", "TBSラジオ", ServiceType.RADIKO, "JP13", logo_url="https://img/new.png")
    assert not make_station_placeholder_pixmap(nhk_st).isNull()

    grid = StationCardGrid(image_loader=loader, allow_remove_menu=True)
    grid.resize(300, 200)
    grid.show()
    app.processEvents()
    grid.set_stations([nhk_st, radiko_st, Station("QRR", "文化放送", ServiceType.RADIKO, "JP13")])
    grid._flow.setGeometry(QRect(0, 0, 180, 300))  # Force multi-line wrap with test_only=False
    assert len(grid.stations()) == 3
    assert grid._flow.itemAt(0) is not None
    assert grid._flow.itemAt(99) is None
    assert grid._flow.takeAt(99) is None
    assert grid._flow.expandingDirections() == Qt.Orientation(0)
    assert grid._flow.sizeHint().width() >= 0

    # Card interactions: set_logo_pixmap (null + valid), press, double click, context menu
    card = grid._cards[0]
    card.set_logo_pixmap(QPixmap())
    pix = QPixmap(20, 20)
    pix.fill(Qt.GlobalColor.red)
    card.set_logo_pixmap(pix)
    grid._on_image_ready("https://img/new.png", pix)

    activated: list[Station] = []
    grid.station_activated.connect(activated.append)
    press_ev = QMouseEvent(
        QEvent.Type.MouseButtonPress,
        QPointF(10, 10),
        QPointF(10, 10),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    dbl_ev = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(10, 10),
        QPointF(10, 10),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    card.mousePressEvent(press_ev)
    card.mouseDoubleClickEvent(dbl_ev)
    assert len(activated) >= 2

    # Context menu when allowed and disallowed
    class FakeMenu:
        def __init__(self, parent=None):
            self.actions_added = []

        def addAction(self, act):
            self.actions_added.append(act)

        def addSeparator(self):
            pass

        def exec(self, pos):
            return None

    monkeypatch.setattr(sg_mod, "QMenu", FakeMenu)
    ctx_ev = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, QPoint(5, 5), QPoint(5, 5))
    card.contextMenuEvent(ctx_ev)
    no_menu_card = StationCard(radiko_st, allow_remove_menu=False)
    no_menu_card.contextMenuEvent(ctx_ev)

    # Empty flow layout test
    fl = _FlowLayout()
    assert fl.count() == 0
    grid.close()


def test_gui_recording_dialog_all_branches(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    assert _parse_time_seconds("") is None
    assert _parse_time_seconds("12:34") is None
    assert _parse_time_seconds("aa:bb:cc") is None
    assert _parse_time_seconds("01:02:03.5") == 3723.5

    stopped: list[str] = []

    class FakeRec(RadioRecorder):
        def stop_recording(self, job_id: str, timeout: float = 5.0) -> None:
            stopped.append(job_id)

    rec = FakeRec()

    # Live recording (indeterminate bar) + cancel button + closeEvent
    live_job = RecordingJob(
        job_id="live-1",
        title="ライブ",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/live.m3u8",
        output_path=tmp_path / "live.m4a",
        is_timefree=False,
    )
    dlg_live = RecordingDialog(rec, live_job)
    dlg_live.handle_progress_from_thread(RecordingProgress("other-id", RecordingStatus.RECORDING))
    app.processEvents()
    dlg_live._on_cancel_or_close()  # stops live job asynchronously
    import time as _time

    for _ in range(50):
        if "live-1" in stopped:
            break
        _time.sleep(0.01)
    assert "live-1" in stopped
    dlg_live._apply_progress(RecordingProgress("live-1", RecordingStatus.RECORDING, time="00:00:05.00", speed="1.0x"))
    assert "時間 : 00:00:05.00" in dlg_live.info_label.text()
    dlg_live._apply_progress(RecordingProgress("live-1", RecordingStatus.CANCELED))
    assert dlg_live.info_label.text() == "キャンセルされました"
    dlg_live._on_cancel_or_close()  # closes after finished

    # Error status + closeEvent while unfinished
    err_job = RecordingJob(
        job_id="err-1",
        title="Err",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="u",
        output_path=tmp_path / "err.m4a",
    )
    dlg_err = RecordingDialog(rec, err_job)
    dlg_err._apply_progress(RecordingProgress("err-1", RecordingStatus.ERROR, error_message="fail"))
    assert "fail" in dlg_err.info_label.text() or "録音できませんでした" in dlg_err.info_label.text()
    dlg_err._finished = False
    dlg_err.close()  # triggers closeEvent -> async stop_recording
    for _ in range(50):
        if "err-1" in stopped:
            break
        _time.sleep(0.01)
    assert "err-1" in stopped

    # TimeFree recording with percentage progress and FINISHED status
    tf_job = RecordingJob(
        job_id="tf-1",
        title="TF番組",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="https://example.com/tf.m3u8",
        output_path=tmp_path / "tf.m4a",
        duration_sec=100,
        is_timefree=True,
    )
    dlg_tf = RecordingDialog(rec, tf_job)
    assert (dlg_tf.width(), dlg_tf.height()) == (300, 100)
    dlg_tf._apply_progress(
        RecordingProgress("tf-1", RecordingStatus.RECORDING, time="00:00:50.00", speed="2.0x")
    )
    assert dlg_tf.progress_bar.value() == 50
    dlg_tf._apply_progress(RecordingProgress("tf-1", RecordingStatus.UPLOADING))
    assert "アップロード中" in dlg_tf.info_label.text()
    assert dlg_tf.cancel_btn.isEnabled() is False
    dlg_tf._apply_progress(RecordingProgress("tf-1", RecordingStatus.FINISHED))
    assert dlg_tf.info_label.text() == "録音を終了しました。"
    dlg_tf.close()


def test_gui_tabs_and_mainwindow_full_flows(tmp_path: Path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path), radiko_email="u@example.com"))
    monkeypatch.setattr(store, "get_radiko_password", lambda _e: "pw")
    monkeypatch.setattr(store, "set_radiko_password", lambda _e, _p: True)

    # Cover auto_load=True path cleanly
    monkeypatch.setattr(MainWindow, "_init_load", lambda self: None)
    win_auto = MainWindow(config_store=store, auto_load=True)
    win_auto.close()
    monkeypatch.undo()
    monkeypatch.setattr(store, "get_radiko_password", lambda _e: "pw")
    monkeypatch.setattr(store, "set_radiko_password", lambda _e, _p: True)

    # Synchronous _run_async helper for deterministic MainWindow flow coverage
    win = MainWindow(config_store=store, auto_load=False)

    # Verify Help & Menu bar
    menu_actions = win.menuBar().actions()
    assert [act.text() for act in menu_actions] == ["AirCheck", "Window", "ヘルプ"]
    assert [a.text() for a in menu_actions[2].menu().actions()] == ["操作説明", "FAQ"]
    assert APP_ICON_PATH.exists() and HELP_HOWTO_PATH.exists() and HELP_FAQ_PATH.exists()

    # Exercise real _run_async with synchronous pool
    class SyncPool:
        def start(self, worker):
            worker.run()

    win.thread_pool = SyncPool()
    win.image_loader._pool = type("NoopPool", (), {"start": lambda self, _t: None})()
    err_caught: list[str] = []
    win._run_async(lambda: (_ for _ in ()).throw(RuntimeError("async-err")), lambda _r: None, err_caught.append)
    assert err_caught == ["async-err"]
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: None)
    win._run_async(lambda: (_ for _ in ()).throw(RuntimeError("no-cb")), lambda _r: None)

    # Mock services, player, recorder, and dialogs
    now = now_jst()
    on_air_prog = Program(
        station_id="TBS",
        station_name="TBSラジオ",
        service=ServiceType.RADIKO,
        title="放送中番組",
        start_time=now - timedelta(minutes=10),
        end_time=now + timedelta(minutes=50),
        performer="出演者A",
        description="説明" * 120,
        image_url="https://img/prog.png",
        can_timefree=True,
    )
    past_prog = Program(
        station_id="TBS",
        station_name="TBSラジオ",
        service=ServiceType.RADIKO,
        title="過去番組",
        start_time=now - timedelta(hours=3),
        end_time=now - timedelta(hours=2),
        can_timefree=True,
    )
    tbs = Station("TBS", "TBSラジオ", ServiceType.RADIKO, "JP13", logo_url="https://img/tbs.png", timefree=True)
    nhk_r1 = Station("tokyo_r1", "NHK R1", ServiceType.RADIRU, "tokyo", stream_url="https://nhk/r1.m3u8", channel_key="r1")
    nhk_empty = Station("tokyo_x", "NHK Empty", ServiceType.RADIRU, "tokyo", stream_url="", channel_key="r1")
    od_station = Station("ondemand", "聴き逃しサービス", ServiceType.RADIRU_ONDEMAND, "tokyo")
    od_series = OnDemandSeries("s1", "c1", "英会話", onair_date="11/28")
    od_ep = OnDemandEpisode("英会話", "第1回", "https://nhk/ep1.m3u8", onair_date="11/28", duration_sec=600)

    monkeypatch.setattr(win.radiko, "login", lambda e, p: e == "u@example.com" and p == "pw")
    monkeypatch.setattr(win.radiko, "detect_area", lambda: "JP13")
    monkeypatch.setattr(win.radiko, "get_stations", lambda _a: [tbs])
    monkeypatch.setattr(win.radiko, "get_programs_by_date", lambda _a, _d, station_id=None: [on_air_prog, past_prog])
    monkeypatch.setattr(win.radiko, "get_live_stream", lambda _s: ("https://radiko/live.m3u8", {"X-Radiko-AuthToken": "t"}))
    monkeypatch.setattr(win.radiko, "get_timefree_stream", lambda _s, _ft, _to: ("https://radiko/tf.m3u8", {"X-Radiko-AuthToken": "t"}))
    monkeypatch.setattr(win.radiko, "get_timefree_record_source", lambda _s, _ft, _to: ("/tmp/tf.m3u8", {}))

    monkeypatch.setattr(win.radiru, "list_areas", lambda include_all=False: [AreaInfo("all", "すべて", ServiceType.RADIRU)])
    monkeypatch.setattr(win.radiru, "get_stations", lambda _a: [nhk_r1])
    monkeypatch.setattr(win.radiru, "get_programs_by_date", lambda _a, _ch, _d: [])
    monkeypatch.setattr(win.radiru, "get_ondemand_series", lambda gogaku=False: [od_series])
    monkeypatch.setattr(win.radiru, "get_ondemand_episodes", lambda _s, _c: [od_ep])

    played: list[str] = []
    monkeypatch.setattr(win.player, "play", lambda url, title="", headers=None: played.append(url))

    rec_callbacks: list = []

    def _fake_start_rec(**kwargs):
        job = RecordingJob(
            job_id="rec-1",
            title=kwargs["title"],
            station_name=kwargs["station_name"],
            service=kwargs["service"],
            stream_url=kwargs["stream_url"],
            output_path=kwargs["output_path"],
            duration_sec=kwargs.get("duration_sec"),
            is_timefree=kwargs.get("is_timefree", False),
        )
        cb = kwargs.get("on_progress")
        if cb:
            rec_callbacks.append(cb)
        return job

    monkeypatch.setattr(win.recorder, "start_recording", _fake_start_rec)
    monkeypatch.setattr(win.recorder, "stop_recording", lambda _j: None)
    monkeypatch.setattr(win.recorder, "stop_all", lambda: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: None)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: None)
    monkeypatch.setattr(QMessageBox, "about", lambda *a, **kw: None)
    monkeypatch.setattr(mw_mod.HelpDialog, "exec", lambda self: 0)

    # _init_load (radiko login + detect_area) + detect_area exception fallback
    win._init_load()
    assert win.search_tab.current_service() == ServiceType.RADIKO
    monkeypatch.setattr(win.radiko, "detect_area", lambda: (_ for _ in ()).throw(RuntimeError("net")))
    win._on_service_changed(ServiceType.RADIKO)

    # Switch to Radiru
    win.search_tab.rb_radiru.setChecked(True)
    assert win.search_tab.current_service() == ServiceType.RADIRU
    win._on_service_changed(ServiceType.RADIRU)
    assert win.search_tab.card_grid.count() == 3  # nhk_r1 + 2 ondemand cards
    win.search_tab._on_area_index_changed(0)

    # Open regular station (radiko & radiru) + detail tab interactions
    win._open_station_detail(tbs)
    assert win.detail_tab.program_table.rowCount() == 2
    win.detail_tab.program_table.selectRow(0)
    win.detail_tab._on_program_row_selected()
    win.detail_tab.program_table.clearSelection()
    win.detail_tab._on_program_row_selected()
    win.detail_tab._on_fav_clicked()
    win.detail_tab._on_live_play_clicked()
    win.detail_tab._on_live_rec_clicked()
    win.detail_tab._on_date_changed(0)
    win.detail_tab._emit_program_play(on_air_prog)
    win.detail_tab._emit_program_play(past_prog)
    win.detail_tab._emit_program_record(on_air_prog)
    win.detail_tab._emit_program_record(past_prog)
    if rec_callbacks:
        rec_callbacks[-1](RecordingProgress("rec-1", RecordingStatus.RECORDING, time="00:00:05", speed="1.0x"))

    # Past-only programs branch (elif programs:)
    win.detail_tab.set_programs([past_prog])
    assert win.detail_tab.program_name_label.text() == "過去番組"

    # Cached header image + _on_image_ready + null pixmap + empty station image
    pix = QPixmap(30, 20)
    pix.fill(Qt.GlobalColor.green)
    win.image_loader._memory["https://img/prog.png"] = pix
    win.detail_tab._set_header_image("https://img/prog.png")
    win.detail_tab._on_image_ready("https://img/prog.png", pix)
    win.detail_tab._apply_header_pixmap(QPixmap())
    win.detail_tab._station = None
    win.detail_tab._set_header_image("")

    # Open NHK station (empty programs branch) + empty stream_url warning
    win._open_station_detail(nhk_r1)
    assert win.detail_tab.program_name_label.text() == "番組情報無し"
    win._play_live_station(nhk_r1)
    win._play_live_station(nhk_empty)
    win._record_live_station(nhk_r1)
    win.detail_tab.show_station(nhk_r1, [date(2020, 1, 1)], False)
    assert "01/01" in win.detail_tab.date_combo.itemText(0)
    win.detail_tab.show_station(nhk_r1, [], False)
    assert win.detail_tab.selected_date() == today_jst()

    # Open On-Demand station + click series + play & record episode
    win._open_station_detail(od_station)
    win.detail_tab._on_series_row_clicked(0, 0)
    win._play_ondemand_episode(od_ep)
    win._record_ondemand_episode(od_ep)
    assert win._recording_dialogs[-1].job.station_name == "らじる★らじる 聴き逃しサービス"
    assert win._recording_dialogs[-1].job.output_path.parent == (
        win.settings.save_path / "らじる★らじる" / "聴き逃しサービス"
    )
    assert "英会話" in win._recording_dialogs[-1].job.title

    # Play error & Record error branches
    monkeypatch.setattr(win.player, "play", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("no vlc")))
    win._start_playback("https://x", "T")
    monkeypatch.setattr(win.recorder, "start_recording", lambda **kw: (_ for _ in ()).throw(RuntimeError("no ffmpeg")))
    win._start_recording_job(title="T", station_name="S", service=ServiceType.RADIKO, stream_url="u")

    # Settings tab interactions: browse dir (cancel + ok), version msg, login test (empty / ok / fail / err)
    win.settings_tab.set_version_message("最新です")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: "")
    win.settings_tab._browse_save_dir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path / "new_dir"))
    win.settings_tab._browse_save_dir()
    win.settings_tab._on_save_and_test_login()
    win._test_radiko_login("", "")
    win._test_radiko_login("bad@example.com", "wrong")
    monkeypatch.setattr(win.radiko, "login", lambda e, p: (_ for _ in ()).throw(RuntimeError("timeout")))
    win._test_radiko_login("u@example.com", "pw")

    # Help & About dialogs + closeEvent with open recording dialogs
    win._show_help("操作説明", HELP_HOWTO_PATH)
    win._show_about()
    assert len(win._recording_dialogs) >= 1
    win.close()
    app.processEvents()


def test_station_card_name_not_elided():
    app = QApplication.instance() or QApplication([])
    apply_app_style(app)

    def _card(name: str) -> StationCard:
        return StationCard(Station("x", name, ServiceType.RADIKO, "JP6"))

    # 文字サイズは常に 12px、局名ラベルは 2 行分の高さで折り返す
    short = _card("NHK-FM(東京)")
    assert short.name_label.text() == "NHK-FM(東京)"
    assert short.name_label.wordWrap() is True
    assert short.name_label.font().pixelSize() == StationCard.NAME_FONT_PX
    assert short.height() == StationCard.CARD_HEIGHT

    # 1 行に入りきらない名前も省略せず 2 行で全文を表示する
    long_name = "Rhythm Station\u3000エフエム山形ああああ"
    wide = _card(long_name)
    # 空白の位置で改行し、単語の途中では切らない
    assert wide.name_label.text() == "Rhythm Station\nエフエム山形ああああ"
    # 区切り位置がなく 1 行に入らない名前は QLabel の折り返しに任せる
    no_break = _card("あ" * 12)
    assert no_break.name_label.text() == "あ" * 12
    assert wide.name_label.font().pixelSize() == StationCard.NAME_FONT_PX

    # 括弧付きの名前は地名の途中ではなく括弧の直前で改行する
    paren = _card("NHKラジオ第１(名古屋)ああああ")
    assert paren.name_label.text() == "NHKラジオ第１\n(名古屋)ああああ"
    # 1 行に収まる括弧付きの名前は改行しない
    assert _card("NHK-FM(東京)").name_label.text() == "NHK-FM(東京)"

    # 2 行にも収まらない極端に長い名前だけは末尾を省略（全文はツールチップ）
    huge = _card("あ" * 60)
    assert huge.name_label.text().endswith("…")
    assert len(huge.name_label.text()) < 60
    assert huge.toolTip() == "あ" * 60


def test_async_errors_are_shown_to_user(tmp_path: Path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    apply_app_style(app)
    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path), radiko_email="u@example.com"))
    monkeypatch.setattr(store, "get_radiko_password", lambda _e: "pw")
    win = MainWindow(config_store=store, auto_load=False)

    class SyncPool:
        def start(self, worker):
            worker.run()

    win.thread_pool = SyncPool()
    warnings: list[tuple[str, str]] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, title, text: warnings.append((title, text)))

    def _boom(*_a, **_kw):
        raise RuntimeError("400 Bad Request")

    # 既定のエラー処理: 読み込み表示を止め、警告ダイアログで原因を知らせる
    win.search_tab.set_loading(True)
    win._run_async(_boom, lambda _r: None)
    assert warnings and warnings[-1][0] == "通信エラー"
    assert "400 Bad Request" in warnings[-1][1]

    # 番組表の取得失敗: ダイアログではなく局画面内に表示する
    warnings.clear()
    monkeypatch.setattr(win.radiru, "get_programs_by_date", _boom)
    station = Station("tokyo_r1", "NHKラジオ第1", ServiceType.RADIRU, "tokyo", channel_key="r1")
    win.detail_tab.show_station(station, [date(2026, 11, 28)], False)
    win._load_station_programs(station, date(2026, 11, 28))
    assert win.detail_tab.program_name_label.text() == "番組表を取得できませんでした"
    assert "400 Bad Request" in win.detail_tab.program_desc_label.text()
    assert win.detail_tab.program_table.rowCount() == 0
    assert win.detail_tab.program_loading_bar.isHidden()
    assert warnings == []

    # 起動時の自動ログイン失敗はダイアログを出さない（ログにのみ記録）
    monkeypatch.setattr(win.radiko, "login", _boom)
    monkeypatch.setattr(win, "_on_service_changed", lambda _s: None)
    win._init_load()
    assert warnings == []
    win.close()


def test_image_cache_expires_and_falls_back(tmp_path: Path, monkeypatch):
    QApplication.instance() or QApplication([])
    old_bytes, new_bytes = b"old-logo", b"new-logo"
    fetched: list[str] = []
    fail = {"on": False}

    class FakeResp:
        status_code = 200
        headers: dict[str, str] = {}
        content = new_bytes

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def iter_bytes(self, _chunk=65536):
            yield self.content

    class FakeClient:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def stream(self, _method, url):
            fetched.append(url)
            if fail["on"]:
                raise httpx.ConnectError("offline")
            return FakeResp()

    monkeypatch.setattr(ic_mod.httpx, "Client", FakeClient)

    def _run(cache: Path) -> list[bytes]:
        got: list[bytes] = []
        task = _ImageFetchTask("https://img/logo.png", cache)
        task.signals.loaded.connect(lambda _u, d: got.append(d))
        task.run()
        return got

    # 有効期限内のキャッシュはそのまま使い、通信しない
    fresh = tmp_path / "fresh.img"
    fresh.write_bytes(old_bytes)
    assert _run(fresh) == [old_bytes] and fetched == []

    # 期限切れのキャッシュは取り直して最新ロゴに更新する
    stale = tmp_path / "stale.img"
    stale.write_bytes(old_bytes)
    expired = stale.stat().st_mtime - ic_mod.CACHE_TTL_SEC - 10
    os.utime(stale, (expired, expired))
    assert _run(stale) == [new_bytes]
    assert stale.read_bytes() == new_bytes

    # 取り直しに失敗したときは期限切れのキャッシュで表示を続ける
    os.utime(stale, (expired, expired))
    stale.write_bytes(old_bytes)
    os.utime(stale, (expired, expired))
    fail["on"] = True
    assert _run(stale) == [old_bytes]

    # HTTP エラー応答でキャッシュも無い場合は何も表示しない
    fail["on"] = False
    FakeResp.status_code = 404
    assert _run(tmp_path / "none.img") == []

    # 想定外の例外はワーカー内でログに記録し、落とさない
    monkeypatch.setattr(_ImageFetchTask, "_read_cache", lambda self: (_ for _ in ()).throw(PermissionError("denied")))
    assert _run(tmp_path / "x.img") == []


def test_radiru_stations_use_channel_logos():
    from aircheck.services import radiru as radiru_mod

    assert radiru_mod.NHK_CHANNEL_LOGOS["r1"].endswith("/badge_2026am.svg")
    assert radiru_mod.NHK_CHANNEL_LOGOS["fm"].endswith("/badge_2026fm.svg")


def test_logo_areas_have_light_background():
    # 黒・濃色のロゴがダークモードでも見えるよう、ロゴ領域は常に明るい背景にする
    app = QApplication.instance() or QApplication([])
    apply_app_style(app)
    from aircheck.gui.tabs.station_detail_tab import StationDetailTab
    from aircheck.gui.widgets.mac_controls import LOGO_BACKGROUND

    assert LOGO_BACKGROUND.lower() == "#ffffff"
    card = StationCard(Station("QRR", "文化放送", ServiceType.RADIKO, "JP13"))
    assert f"background-color: {LOGO_BACKGROUND}" in card.logo_label.styleSheet()
    detail = StationDetailTab()
    assert f"background-color: {LOGO_BACKGROUND}" in detail.logo_view.styleSheet()


def test_program_table_column_widths_resizable_and_persisted(tmp_path: Path):
    from PySide6.QtWidgets import QHeaderView

    from aircheck.core.config import _sanitize_column_widths

    # 不正な列幅データは安全に除外される
    assert _sanitize_column_widths("invalid") == {}
    assert _sanitize_column_widths(
        {
            "ok": [60, 120],
            "bad_bool": [True, 100],
            "bad_zero": [0, 100],
            "bad_empty": [],
        }
    ) == {"ok": [60, 120]}

    app = QApplication.instance() or QApplication([])
    store = ConfigStore(config_dir=tmp_path)

    win = MainWindow(config_store=store, auto_load=False)
    try:
        # 番組表・聞き逃し一覧の全列がユーザー操作でリサイズ可能（Interactive）であること
        for tbl in (
            win.detail_tab.program_table,
            win.detail_tab.series_table,
            win.detail_tab.episode_table,
        ):
            hdr = tbl.horizontalHeader()
            assert hdr.stretchLastSection() is True
            for i in range(tbl.columnCount()):
                assert hdr.sectionResizeMode(i) == QHeaderView.ResizeMode.Interactive

        # 列幅を変更すると settings.json に永続化される
        win.detail_tab.program_table.setColumnWidth(2, 140)
        win.detail_tab.series_table.setColumnWidth(0, 160)
        app.processEvents()

        saved = store.load_settings()
        assert saved.table_column_widths["program_table"][2] == 140
        assert saved.table_column_widths["series_table"][0] == 160

        # 設定タブで別設定を保存しても列幅設定は失われない
        win._on_settings_saved(AppSettings(save_dir=str(tmp_path / "rec")), "")
        assert store.load_settings().table_column_widths["program_table"][2] == 140
    finally:
        win.close()

    # 新しくウィンドウを開き直すと列幅が復元される（列数不一致のエントリは無視される）
    win2 = MainWindow(config_store=store, auto_load=False)
    try:
        assert win2.detail_tab.program_table.columnWidth(2) == 140
        assert win2.detail_tab.series_table.columnWidth(0) == 160
        # 列数が合わない保存データは無視されエラーにならない
        win2.detail_tab.apply_column_widths({"program_table": [100]})
    finally:
        win2.close()


def test_station_detail_scrolls_to_on_air_and_shows_radiru_note(tmp_path: Path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(config_dir=tmp_path)
    win = MainWindow(config_store=store, auto_load=False)

    class SyncPool:
        def start(self, worker):
            worker.run()

    win.thread_pool = SyncPool()
    monkeypatch.setattr(
        win.radiru,
        "get_ondemand_series",
        lambda gogaku=False: [OnDemandSeries("s1", "c1", "聴き逃しテスト", onair_date="11/28")],
    )

    try:
        detail = win.detail_tab
        nhk_r1 = Station("tokyo_r1", "NHKラジオ第1 (東京)", ServiceType.RADIRU, "tokyo", channel_key="r1")
        detail.show_station(nhk_r1, [today_jst()], is_favorite=True)
        assert "放送中の番組のみ" in detail.schedule_note_label.text()
        assert detail.open_ondemand_btn.isHidden() is False

        now = now_jst()
        progs = [
            Program("tokyo_r1", nhk_r1.name, ServiceType.RADIRU, "過去番組", now - timedelta(hours=3), now - timedelta(hours=2)),
            Program("tokyo_r1", nhk_r1.name, ServiceType.RADIRU, "放送中番組", now - timedelta(minutes=10), now + timedelta(minutes=20)),
        ]
        detail.set_programs(progs)
        app.processEvents()
        # 現在放送中の行（row 1）が自動選択され、再生・録音ボタンが表示されている
        assert detail.program_table.currentRow() == 1
        assert detail.program_table.cellWidget(0, 0) is None
        assert detail.program_table.cellWidget(1, 0) is not None
        assert detail.program_table.cellWidget(1, 1) is not None

        # 「聴き逃しを開く」ボタンで聴き逃し一覧へ直接遷移できる
        detail.open_ondemand_btn.click()
        assert detail.stack.currentIndex() == 1
        assert detail.series_table.rowCount() == 1

        tbs = Station("TBS", "TBSラジオ", ServiceType.RADIKO, "JP13", timefree=True)
        detail.show_station(tbs, [today_jst()], is_favorite=False)
        assert detail.schedule_note_label.text() == ""
        assert detail.open_ondemand_btn.isHidden() is True
    finally:
        win.close()


def test_settings_tab_shows_current_save_path_and_browses_parent(tmp_path: Path, monkeypatch):
    from aircheck.gui.tabs.settings_tab import SettingsTab

    QApplication.instance() or QApplication([])

    parent_dir = tmp_path / "GoogleDrive" / "マイドライブ"
    parent_dir.mkdir(parents=True)
    missing_sub = parent_dir / "AirCheck"

    tab = SettingsTab(AppSettings(save_dir=str(missing_sub)))
    assert tab.save_path_edit.isReadOnly() is True
    assert tab.save_path_edit.text() == str(missing_sub)

    seen_start_dirs: list[str] = []
    chosen_dir = parent_dir / "Radio"
    chosen_dir.mkdir()

    def _fake_get_dir(_parent, _title, start_dir):
        seen_start_dirs.append(start_dir)
        return str(chosen_dir)

    saved: list[AppSettings] = []
    tab.settings_saved.connect(lambda s, _pw: saved.append(s))
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", _fake_get_dir)
    tab._browse_save_dir()

    # 未作成サブディレクトリが設定されているときは存在する親フォルダを初期位置にする
    assert seen_start_dirs == [str(parent_dir)]
    assert tab.path_bar.path() == str(chosen_dir)
    assert tab.save_path_edit.text() == str(chosen_dir)
    assert saved and saved[-1].save_dir == str(chosen_dir)
    assert saved[-1].save_dir_history[:2] == [str(chosen_dir), str(missing_sub)]

    # 空パスは無視される
    tab._apply_save_dir("   ")
    assert tab.path_bar.path() == str(chosen_dir)

    # 履歴コンボボックスから過去の保存先に戻せる
    idx_prev = tab.save_history_combo.findData(str(missing_sub))
    assert idx_prev >= 0
    tab.save_history_combo.setCurrentIndex(idx_prev)
    assert tab.path_bar.path() == str(missing_sub)
    assert tab.save_path_edit.text() == str(missing_sub)

    # 「既定に戻す」ボタンでデフォルト保存先に戻る
    from aircheck.core.config import default_save_dir

    tab.reset_dir_btn.click()
    assert tab.path_bar.path() == str(default_save_dir())
    assert tab.save_path_edit.text() == str(default_save_dir())
    assert "（デフォルト）" in tab.save_history_combo.currentText()
    tab.close()


def test_settings_tab_and_mainwindow_gdrive_oauth_flows(tmp_path: Path, monkeypatch):
    from aircheck.core.models import SaveTarget
    from aircheck.gui.tabs.settings_tab import SettingsTab

    QApplication.instance() or QApplication([])

    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path / "recs")))
    monkeypatch.setattr(store, "get_radiko_password", lambda _e: "")
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: None)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: None)

    # SettingsTab: GDRIVE 初期選択・チェックボックス・トグル
    tab = SettingsTab(
        AppSettings(save_dir=str(tmp_path), save_target=SaveTarget.GDRIVE.value),
        gdrive_connected=True,
    )
    assert tab.rb_gdrive.isChecked() is True
    assert tab.gdrive_status_label.text() == "接続済み"
    tab.rb_local.setChecked(True)
    tab.rb_gdrive.setChecked(True)
    tab.gdrive_keep_local_cb.setChecked(True)
    tab.close()

    # MainWindow: Google Drive 接続・未接続チェック・アップロード・解除・エラー
    state = {"connected": False, "fail_connect": False}
    uploaded_dests: list[tuple[str, str, str]] = []

    class FakeGDrive:
        def __init__(self, *, config_path: Path, rclone_path: str = ""):
            pass

        def is_connected(self) -> bool:
            return state["connected"]

        def connect(self) -> None:
            if state["fail_connect"]:
                raise RuntimeError("brew install rclone")
            state["connected"] = True

        def disconnect(self) -> None:
            state["connected"] = False

        def upload_file(self, file_path: Path, *, folder_name: str = "AirCheck", subfolder: str = "") -> str:
            uploaded_dests.append((folder_name, subfolder, file_path.name))
            return f"aircheck_gdrive:{folder_name}/{subfolder}/{file_path.name}"

        def update_catalog(self, *, folder_name: str = "AirCheck") -> str:
            uploaded_dests.append((folder_name, "", "AirCheck_録音一覧.xlsm"))
            return f"aircheck_gdrive:{folder_name}/AirCheck_録音一覧.xlsm"

    monkeypatch.setattr(mw_mod, "GoogleDriveClient", FakeGDrive)
    win = MainWindow(config_store=store, auto_load=False)

    class SyncPool:
        def start(self, worker):
            worker.run()

    win.thread_pool = SyncPool()
    win.settings_tab.rb_gdrive.setChecked(True)

    # 未接続の状態で録音開始すると警告で中断される
    started: list[object] = []
    monkeypatch.setattr(win.recorder, "start_recording", lambda **kw: started.append(kw))
    win._start_recording_job(title="T", station_name="S", service=ServiceType.RADIKO, stream_url="https://x")
    assert started == []

    # 接続成功
    win.settings_tab._on_gdrive_auth_clicked()
    assert state["connected"] is True
    assert win.settings_tab.gdrive_status_label.text() == "接続済み"

    # 接続済みで録音開始すると post_upload が渡される
    def _fake_rec(**kw):
        started.append(kw)
        return RecordingJob(
            job_id="g1",
            title=kw["title"],
            station_name=kw["station_name"],
            service=kw["service"],
            stream_url=kw["stream_url"],
            output_path=kw["output_path"],
        )

    monkeypatch.setattr(win.recorder, "start_recording", _fake_rec)
    win._start_recording_job(title="T", station_name="S", service=ServiceType.RADIKO, stream_url="https://x")
    assert len(started) == 1
    assert started[0]["post_upload"] is not None

    # _upload_recording_to_gdrive: keep_local=False でローカル削除 / True で保持 & 局別サブフォルダ＋Excel一覧更新
    audio = win.settings.save_path / "S" / "rec.m4a"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"data")
    win.settings.gdrive_keep_local = False
    started[0]["post_upload"](audio)
    assert not audio.exists()
    assert uploaded_dests[-2:] == [
        ("AirCheck", "S", "rec.m4a"),
        ("AirCheck", "", "AirCheck_録音一覧.xlsm"),
    ]

    audio.write_bytes(b"data")
    win.settings.gdrive_keep_local = True
    win._upload_recording_to_gdrive(audio, station_name="TBSラジオ")
    assert audio.exists()
    assert uploaded_dests[-2:] == [
        ("AirCheck", "TBSラジオ", "rec.m4a"),
        ("AirCheck", "", "AirCheck_録音一覧.xlsm"),
    ]
    assert (win.settings.save_path / "AirCheck_録音一覧.xlsm").is_file()

    # ローカル録音時は on_recorded でローカル Excel 一覧が更新される
    win.settings_tab.rb_local.setChecked(True)
    started.clear()
    win._start_recording_job(title="LocalT", station_name="TBS", service=ServiceType.RADIKO, stream_url="https://x")
    assert started and started[0]["on_recorded"] is not None
    started[0]["on_recorded"](audio)
    assert (win.settings.save_path / "AirCheck_録音一覧.xlsm").is_file()

    # 接続解除
    win.settings_tab._on_gdrive_disconnect_clicked()
    assert state["connected"] is False
    assert win.settings_tab.gdrive_status_label.text() == "未接続"

    # 接続失敗
    state["fail_connect"] = True
    win.settings_tab._on_gdrive_auth_clicked()
    assert win.settings_tab.gdrive_status_label.text() == "未接続"
    win.close()


def test_settings_ui_scale_persists_and_applies_immediately(tmp_path: Path):
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path / "rec"), ui_scale=1.0))

    win = MainWindow(config_store=store, auto_load=False)
    try:
        assert win.settings.ui_scale == 1.0
        assert win.settings_tab.selected_ui_scale() == 1.0

        # 150% を選択すると即座に保存・スタイルシート反映される
        idx_150 = win.settings_tab.ui_scale_combo.findData(1.5)
        assert idx_150 >= 0
        win.settings_tab.ui_scale_combo.setCurrentIndex(idx_150)

        assert win.settings.ui_scale == 1.5
        assert store.load_settings().ui_scale == 1.5
        assert "font-size: 20px;" in app.styleSheet()
        assert win.detail_tab._ui_scale == 1.5
    finally:
        win.close()

    # 範囲外・不正値のサニタイズ確認
    assert AppSettings(ui_scale=9.9).ui_scale == 2.0
    assert AppSettings(ui_scale=0.1).ui_scale == 0.75
    assert AppSettings(ui_scale="bad").ui_scale == 1.0  # type: ignore[arg-type]


def test_settings_tab_set_ui_scale_fits_label_and_button_text(tmp_path: Path):
    # 表示倍率 175% でも設定タブの固定幅ラベル・ボタンの文字が見切れず、100% に戻すと基準幅へ戻る
    QApplication.instance() or QApplication([])
    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path / "rec"), ui_scale=1.75))

    win = MainWindow(config_store=store, auto_load=False)
    try:
        tab = win.settings_tab
        widgets = [*tab.findChildren(QLabel), *tab.findChildren(QPushButton)]
        fixed = [w for w in widgets if 0 < w.minimumWidth() == w.maximumWidth()]
        assert len(fixed) >= 10
        for w in fixed:
            w.ensurePolished()
            assert w.fontMetrics().horizontalAdvance(w.text()) <= w.maximumWidth(), w.text()

        # チェックボックスの字下げは「Drive フォルダ」ラベルの右端に揃う
        assert tab._keep_row.contentsMargins().left() == 16 + int(round(96 * 1.75)) + 8

        idx_100 = tab.ui_scale_combo.findData(1.0)
        tab.ui_scale_combo.setCurrentIndex(idx_100)
        assert tab.reset_dir_btn.maximumWidth() == 84
        assert tab.premium_check_btn.maximumWidth() == 112
        assert tab._keep_row.contentsMargins().left() == 120

        # 100% 未満ではボタンの左右余白が足りなくなるため基準幅より縮めない
        tab.set_ui_scale(0.75)
        assert tab.reset_dir_btn.maximumWidth() == 84
    finally:
        win.close()


def test_settings_tab_set_ui_scale_scales_status_path_bar_and_edits():
    # 接続状態ラベルの文字・パスバー・固定幅入力欄も表示倍率に追従する
    from aircheck.gui.tabs.settings_tab import SettingsTab

    QApplication.instance() or QApplication([])
    tab = SettingsTab(AppSettings(), gdrive_connected=True)
    assert "font-size: 12px;" in tab.gdrive_status_label.styleSheet()
    assert tab.email_edit.maximumWidth() == 200

    tab.set_ui_scale(1.75)
    assert "font-size: 21px;" in tab.gdrive_status_label.styleSheet()
    assert tab.gdrive_folder_edit.maximumWidth() == 315
    assert tab.email_edit.maximumWidth() == 350
    assert tab.password_edit.maximumWidth() == 350
    assert tab.path_bar.maximumHeight() == 42

    # 倍率変更後に接続状態が変わっても文字サイズは倍率を保つ
    tab.set_gdrive_connected(False)
    assert tab.gdrive_status_label.text() == "未接続"
    assert "font-size: 21px;" in tab.gdrive_status_label.styleSheet()


def test_mac_path_bar_set_ui_scale_rebuilds_segments():
    # パスバーは倍率に合わせて高さ・文字・アイコンを作り直し、パスは保持する
    QApplication.instance() or QApplication([])
    bar = MacPathBar("/Users/demo")
    bar.set_ui_scale(1.75)
    assert bar.path() == "/Users/demo"
    assert bar.maximumHeight() == 42

    # イベントループ開始前でも、レイアウトから外した旧部品は描画されないよう非表示になっている
    old_parts = [w for w in bar._container.findChildren(QLabel) if bar._layout.indexOf(w) == -1]
    assert old_parts
    assert all(w.isHidden() for w in old_parts)

    # 作り直しで deleteLater された旧部品を破棄してから検査する
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    labels = bar._container.findChildren(QLabel)
    texts = [w for w in labels if w.text() == "demo"]
    arrows = [w for w in labels if w.text() == "▸"]
    icons = [w for w in labels if not w.pixmap().isNull()]
    assert texts and "font-size: 23px;" in texts[-1].styleSheet()
    assert arrows and "font-size: 19px;" in arrows[-1].styleSheet()
    # QIcon は要求サイズ以下で最も近い既存サイズを返すため範囲で検査する
    assert icons and 14 < icons[-1].pixmap().width() <= 25

    # 倍率を戻すと新しい部品は基準サイズで作られる
    bar.set_ui_scale(1.0)
    assert bar.maximumHeight() == 24
    bar.set_path("/tmp")
    assert bar.path() == "/tmp"


