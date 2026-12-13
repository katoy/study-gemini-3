"""GUI モジュールの未カバー分岐を網羅するテスト。"""

from __future__ import annotations

import os
import time
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QApplication, QMessageBox
from pytest_httpx import HTTPXMock

from aircheck.core.config import AppSettings, ConfigStore
from aircheck.core.models import (
    OnDemandEpisode,
    OnDemandSeries,
    Program,
    RecordingJob,
    RecordingProgress,
    RecordingStatus,
    ServiceType,
    Station,
)
from aircheck.core.timeutil import now_jst
from aircheck.gui.help_dialog import HelpDialog
from aircheck.gui.main_window import MainWindow
from aircheck.gui.recording_dialog import RecordingDialog
from aircheck.gui.tabs.settings_tab import SettingsTab
from aircheck.gui.tabs.station_detail_tab import StationDetailTab
from aircheck.gui.widgets import image_cache as ic_mod
from aircheck.gui.widgets.image_cache import ImageLoader
from aircheck.gui.widgets.station_grid import StationCardGrid


def _ensure_app() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


def test_help_dialog_error_and_link_guard(tmp_path: Path, monkeypatch):
    _ensure_app()
    opened: list[str] = []
    monkeypatch.setattr("aircheck.gui.help_dialog.QDesktopServices.openUrl", lambda u: opened.append(u.toString()))

    # 読み込みエラー (UnicodeDecodeError)
    bad_md = tmp_path / "bad.md"
    bad_md.write_bytes(b"\xff\xfe\xfd")
    dlg = HelpDialog("ヘルプ", bad_md)
    assert "読み込めませんでした" in dlg.viewer.toPlainText()

    # http/https は開き、file:// や javascript: は拒否
    dlg._on_anchor_clicked(QUrl("https://example.com/help"))
    dlg._on_anchor_clicked(QUrl("file:///etc/passwd"))
    dlg._on_anchor_clicked(QUrl("javascript:alert(1)"))
    assert opened == ["https://example.com/help"]
    dlg.close()


def test_image_loader_lru_negative_cache_purge_and_decode_fail(
    tmp_path: Path, httpx_mock: HTTPXMock, monkeypatch
):
    app = _ensure_app()

    # 期限切れディスクキャッシュが初期化時に削除される
    expired_file = tmp_path / "old.img"
    expired_file.write_bytes(b"old")
    old_mtime = time.time() - ic_mod.CACHE_TTL_SEC - 100
    os.utime(expired_file, (old_mtime, old_mtime))

    loader = ImageLoader(cache_dir=tmp_path)
    assert not expired_file.exists()

    class SyncPool:
        def start(self, task):
            task.run()

        def clear(self):
            pass

        def waitForDone(self, _ms):
            return True

    loader._pool = SyncPool()  # type: ignore[assignment]

    # LRU 上限追い出し
    monkeypatch.setattr(ic_mod, "MAX_MEMORY_CACHE_ITEMS", 2)
    for i in range(3):
        p = QPixmap(4, 4)
        loader._put_memory(f"https://img.example/{i}.png", p)
    assert len(loader._memory) == 2
    assert loader.get_cached("https://img.example/0.png") is None
    assert loader.get_cached("https://img.example/2.png") is not None

    # 壊れた画像データ (200 OK だが非画像) → キャッシュ削除 + ネガティブキャッシュ
    httpx_mock.add_response(url="https://img.example/broken.png", content=b"not-an-image")
    loader.request("https://img.example/broken.png")
    app.processEvents()
    assert "https://img.example/broken.png" in loader._failed_until
    # ネガティブキャッシュ期間内は再リクエストしない
    assert loader.request("https://img.example/broken.png") is None

    # ネガティブキャッシュ期限切れ後は再取得する
    loader._failed_until["https://img.example/broken.png"] = time.monotonic() - 1.0
    httpx_mock.add_response(url="https://img.example/broken.png", status_code=404)
    loader.request("https://img.example/broken.png")
    app.processEvents()
    assert "https://img.example/broken.png" in loader._failed_until

    # Content-Length 超過 & 空レスポンス
    monkeypatch.setattr(ic_mod, "MAX_IMAGE_BYTES", 4)
    httpx_mock.add_response(url="https://img.example/cl.png", headers={"content-length": "999"}, content=b"12")
    loader.request("https://img.example/cl.png")
    app.processEvents()

    httpx_mock.add_response(url="https://img.example/empty.png", content=b"")
    loader.request("https://img.example/empty.png")
    app.processEvents()

    # 上限超過の既存ディスクキャッシュは _read_cache で削除
    oversize_cache = tmp_path / "oversize.img"
    oversize_cache.write_bytes(b"123456789")
    t_over = ic_mod._ImageFetchTask("https://img.example/over.png", oversize_cache)
    assert t_over._read_cache() is None
    assert not oversize_cache.exists()
    assert t_over._is_fresh() is False

    # close 後のリクエストは無視される
    loader.close()
    assert loader.request("https://img.example/after_close.png") is None


def test_settings_tab_detail_tab_grid_and_recording_dialog_edges(tmp_path: Path, monkeypatch):
    _ensure_app()
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Ok)

    # SettingsTab: 不正な Google Drive フォルダ名の検証＆フォールバック
    tab = SettingsTab(AppSettings(save_dir=str(tmp_path)))
    tab.gdrive_folder_edit.setText("../evil")
    tab._on_gdrive_folder_edited()
    assert tab.gdrive_folder_edit.text() == "AirCheck"
    tab.gdrive_folder_edit.setText("/MyRadio/Sub/")
    tab._on_gdrive_folder_edited()
    assert tab.gdrive_folder_edit.text() == "MyRadio/Sub"
    # _build_settings で不正値が直接入っていた場合のフォールバック
    tab.gdrive_folder_edit.setText("bad:name")
    assert tab._build_settings().gdrive_folder_name == "MyRadio/Sub"
    tab.close()

    # StationDetailTab: show_ondemand_error, set_ui_scale (行あり), debounce flush
    detail = StationDetailTab()
    st = Station("TBS", "TBSラジオ", ServiceType.RADIKO, "JP13", logo_url="https://img.example/tbs.png")
    now = now_jst()
    detail.show_station(st, [now.date()], False)
    detail.set_programs(
        [
            Program(
                station_id="TBS",
                station_name="TBSラジオ",
                service=ServiceType.RADIKO,
                title="P1",
                start_time=now - timedelta(hours=2),
                end_time=now - timedelta(hours=1),
                image_url="https://img.example/p1.png",
            )
        ]
    )
    detail.show_ondemand_series([OnDemandSeries("s1", "", "英会話")], station=st, loading=True)
    detail.set_ondemand_episodes([OnDemandEpisode("英会話", "第1回", "https://nhk.example/1.m3u8")])
    detail.set_ui_scale(1.25)
    assert detail.program_table.rowHeight(0) == 32
    detail.show_ondemand_error()
    assert detail.ondemand_loading_bar.isVisible() is False

    # _set_header_image with cached/debounce & _flush_pending_image_request
    pix = QPixmap(10, 10)
    detail._image_loader._put_memory("https://img.example/cached.png", pix)
    detail._set_header_image("https://img.example/cached.png", debounce=True)
    detail._set_header_image("https://img.example/notcached.png", debounce=True)
    detail._image_loader._put_memory("https://img.example/notcached.png", pix)
    detail._flush_pending_image_request()
    detail.close()

    # StationCardGrid: activate_on_single_click=False で double_clicked 接続
    grid = StationCardGrid(activate_on_single_click=False)
    activated: list[Station] = []
    grid.station_activated.connect(activated.append)
    grid.set_stations([st])
    grid._cards[0].double_clicked.emit(st)
    assert activated == [st]
    grid.close()

    # RecordingDialog: close 後の handle_progress_from_thread と stop_recording 例外ハンドリング
    class FailingRecorder:
        def stop_recording(self, _jid):
            raise RuntimeError("stop boom")

    job = RecordingJob(
        job_id="j1",
        title="T",
        station_name="TBS",
        service=ServiceType.RADIKO,
        stream_url="u",
        output_path=tmp_path / "a.m4a",
    )
    dlg = RecordingDialog(FailingRecorder(), job)  # type: ignore[arg-type]
    dlg._request_stop_async()
    dlg._request_stop_async()  # 2回目はガードで早期リターン
    time.sleep(0.05)
    dlg.close()
    dlg.handle_progress_from_thread(RecordingProgress("j1", RecordingStatus.FINISHED))


def test_main_window_remaining_edge_branches(tmp_path: Path, monkeypatch):
    _ensure_app()
    warnings: list[str] = []
    infos: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, t, m: warnings.append(f"{t}:{m}") or QMessageBox.StandardButton.Ok)
    monkeypatch.setattr(QMessageBox, "information", lambda _p, t, m: infos.append(f"{t}:{m}") or QMessageBox.StandardButton.Ok)

    store = ConfigStore(config_dir=tmp_path)
    store.save_settings(AppSettings(save_dir=str(tmp_path / "rec"), radiko_email="old@example.com"))
    win = MainWindow(config_store=store, auto_load=False)

    class SyncPool:
        def start(self, worker):
            worker.run()

        def waitForDone(self, _ms):
            return True

    win.thread_pool = SyncPool()  # type: ignore[assignment]
    try:
        # 起動時自動ログイン失敗 (False / 例外)
        win.radiko_password = "pw"
        monkeypatch.setattr(win.radiko, "login", lambda _e, _p: False)
        monkeypatch.setattr(win.radiko, "detect_area", lambda: "JP13")
        monkeypatch.setattr(win.radiko, "get_stations", lambda _a: [])
        win._init_load()

        monkeypatch.setattr(win.radiko, "login", lambda _e, _p: (_ for _ in ()).throw(RuntimeError("net")))
        win._init_load()

        # 放送終了済み & タイムフリー非対応の番組で再生/録音 → 案内ダイアログ
        st = Station("tokyo_r1", "NHKラジオ第1", ServiceType.RADIRU, "tokyo", channel_key="r1")
        past_prog = Program(
            station_id="tokyo_r1",
            station_name="NHKラジオ第1",
            service=ServiceType.RADIRU,
            title="終了番組",
            start_time=datetime(2020, 1, 1, 8, 0),
            end_time=datetime(2020, 1, 1, 9, 0),
            can_timefree=False,
        )
        win._play_program(st, past_prog)
        win._record_program(st, past_prog)
        assert len(infos) == 2

        # 聴き逃し一覧 / エピソード取得エラー時に on_error が呼ばれる
        od_st = Station("radiru_ondemand", "聴き逃し", ServiceType.RADIRU_ONDEMAND, "all")
        monkeypatch.setattr(win.radiru, "get_ondemand_series", lambda gogaku=False: (_ for _ in ()).throw(RuntimeError("od err")))
        win._load_ondemand_series(od_st, gogaku=False)
        monkeypatch.setattr(win.radiru, "get_ondemand_episodes", lambda _s, _c="": (_ for _ in ()).throw(RuntimeError("ep err")))
        win._load_ondemand_episodes(OnDemandSeries("s1", "", "T"))
        assert any("聴き逃し" in w or "エピソード" in w for w in warnings)

        # _start_recording_job: ダイアログ生成前に即時進捗が飛ぶ場合のバッファ再生
        def _instant_progress_start(**kw):
            cb = kw["on_progress"]
            cb(RecordingProgress("imm", RecordingStatus.FINISHED))
            return RecordingJob(
                job_id="imm",
                title="T",
                station_name="S",
                service=ServiceType.RADIKO,
                stream_url="https://example.com/a.m3u8",
                output_path=tmp_path / "imm.m4a",
                status=RecordingStatus.FINISHED,
            )

        monkeypatch.setattr(win.recorder, "start_recording", _instant_progress_start)
        win._start_recording_job(title="T", station_name="S", service=ServiceType.RADIKO, stream_url="https://example.com/a.m3u8")

        # _on_settings_saved: 保存失敗 & メール変更時の旧パスワード削除
        deleted_emails: list[str] = []
        monkeypatch.setattr(win.store, "delete_radiko_password", deleted_emails.append)
        monkeypatch.setattr(win.store, "set_radiko_password", lambda _e, _p: True)
        monkeypatch.setattr(win.store, "save_settings", lambda _s: (_ for _ in ()).throw(OSError("disk full")))
        win._on_settings_saved(AppSettings(save_dir=str(tmp_path / "rec"), radiko_email="new@example.com"), "newpw")
        assert deleted_emails == ["old@example.com"]

        # _disconnect_gdrive 例外ハンドリング
        class BadGDrive:
            def disconnect(self):
                raise OSError("cannot unlink")

        monkeypatch.setattr(win, "_make_gdrive_client", lambda: BadGDrive())
        win._disconnect_gdrive()
        assert any("解除エラー" in w for w in warnings)

        # _closing = True で _run_async がスキップされる
        win._closing = True
        ran: list[bool] = []
        win._run_async(lambda: ran.append(True), lambda _r: None)
        assert ran == []
    finally:
        win.close()
