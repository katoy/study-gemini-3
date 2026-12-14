"""表示設定ダイアログ (開き方、未保存の変更の確認、確認ダイアログの親) のブラウザでのテスト。"""

import tkinter as tk
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from tests.gui.helpers import BrowserTestCase


class BrowserSettingsTest(BrowserTestCase):
    """表示設定ダイアログの操作。"""

    def _make_settings_dirty(self) -> None:
        self.browser._show_screen("settings")
        self.browser.ui_settings.dirty = True

    # --- M1: 未保存の表示設定 ---

    def test_leave_settings_cancel_stays_on_settings(self):
        """未保存の変更があり、確認でキャンセルすると設定画面に留まる。"""
        self._make_settings_dirty()
        with patch("nhk_radio.gui.browser.messagebox.askyesnocancel", return_value=None):
            self.browser._toggle_settings_screen()
        self.assertEqual(self.browser.current_screen, "settings")
        self.assertTrue(self.browser.ui_settings.dirty)

    def test_leave_settings_save(self):
        """確認で「はい」を選ぶと保存してからブラウザ画面に戻る。"""
        self._make_settings_dirty()
        self.browser._save_ui_settings_from_screen = MagicMock()
        with patch("nhk_radio.gui.browser.messagebox.askyesnocancel", return_value=True):
            self.browser.key_router.handle_escape()
        self.browser._save_ui_settings_from_screen.assert_called_once()
        self.assertEqual(self.browser.current_screen, "browser")

    def test_leave_settings_discard(self):
        """確認で「いいえ」を選ぶと変更を破棄してブラウザ画面に戻る。"""
        self._make_settings_dirty()
        self.browser._discard_unsaved_settings = MagicMock()
        with patch("nhk_radio.gui.browser.messagebox.askyesnocancel", return_value=False):
            self.browser._toggle_settings_screen()
        self.browser._discard_unsaved_settings.assert_called_once()
        self.assertEqual(self.browser.current_screen, "browser")

    def test_leave_settings_without_changes_does_not_ask(self):
        """未保存の変更がなければ確認しない。"""
        self.browser._show_screen("settings")
        with patch("nhk_radio.gui.browser.messagebox.askyesnocancel") as ask:
            self.browser._toggle_settings_screen()
        ask.assert_not_called()
        self.assertEqual(self.browser.current_screen, "browser")

    def test_cancel_asks_for_dirty_settings_on_browser_screen(self):
        """ブラウザ画面にいても、未保存の表示設定があれば終了時に確認する。"""
        self.browser.ui_settings.dirty = True
        with (
            patch("nhk_radio.gui.browser.messagebox.askyesno", return_value=False) as ask,
            patch.object(self.browser, "_destroy_root") as destroy,
        ):
            self.browser._cancel()
        ask.assert_called_once()
        destroy.assert_not_called()

    def test_save_updates_discard_target(self):
        """保存後に破棄すると、最後に保存した値に戻る。"""
        self.browser.ui_settings.set_theme("dark")
        with patch("nhk_radio.gui.theme_manager.config.save_ui_settings"):
            self.browser._save_ui_settings_from_screen()
        self.browser.ui_settings.set_theme("light")
        self.browser._apply_current_theme = MagicMock()
        self.browser._discard_unsaved_settings()
        self.assertEqual(self.browser.ui_settings.theme, "dark")
        self.assertFalse(self.browser.ui_settings.dirty)

    # --- M2 / L3: 設定ボタンのラベルと設定ダイアログ ---

    def test_settings_button_label_is_constant(self):
        """設定はダイアログで開くため、ボタンのラベルは常に「表示設定」。"""
        self.browser._show_screen("settings")
        self.assertEqual(self.browser.settings_button_var.get(), "表示設定")
        self.browser._show_screen("browser")
        self.assertEqual(self.browser.settings_button_var.get(), "表示設定")

    def test_settings_opens_as_dialog_over_browser(self):
        """表示設定はダイアログで開き、番組ブラウザ画面はそのまま残る (L3)。"""
        # X11 では親が非表示だと transient なダイアログも表示されないため、root を表示しておく
        self.root.deiconify()
        dialog = self.browser.shell.settings_dialog
        self.assertEqual(dialog.state(), "withdrawn")
        self.assertIs(self.browser.settings_view.settings_screen.master, dialog)
        self.browser._toggle_settings_screen()
        self.assertEqual(dialog.state(), "normal")
        self.assertTrue(self.browser.shell.browser_screen.grid_info())
        self.browser._toggle_settings_screen()
        self.assertEqual(dialog.state(), "withdrawn")

    def test_settings_dialog_has_single_preview(self):
        """表示設定のプレビューは 1 か所だけ (L3)。"""
        from tkinter import ttk

        from nhk_radio.gui.settings_view import SettingsView

        # 本テストでは Canvas がモックのため、実フレームに直接組み立てて数える
        container = tk.Toplevel(self.root)
        SettingsView(
            container,
            self.browser.shell.callbacks.settings,
            lambda parent, _style, padding=0: (None, None, ttk.Frame(parent), None),
            theme_var=tk.StringVar(master=self.root),
            font_size_var=tk.IntVar(master=self.root),
            font_size_display_var=tk.StringVar(master=self.root),
            settings_save_button_var=tk.StringVar(master=self.root),
            settings_summary_var=tk.StringVar(master=self.root),
        )
        found = []
        stack = [container]
        while stack:
            widget = stack.pop()
            stack.extend(widget.winfo_children())
            with suppress(tk.TclError):
                if widget.cget("text") == "プレビュー":
                    found.append(widget)
        self.assertEqual(len(found), 1)

    def test_settings_dialog_close_button_confirms_unsaved(self):
        """ウィンドウの閉じるボタンも未保存の確認を通す。"""
        # X11 では親が非表示だと transient なダイアログも表示されないため、root を表示しておく
        self.root.deiconify()
        self._make_settings_dirty()
        dialog = self.browser.shell.settings_dialog
        close = dialog.tk.call("wm", "protocol", dialog._w, "WM_DELETE_WINDOW")
        with patch("nhk_radio.gui.browser.messagebox.askyesnocancel", return_value=None) as ask:
            dialog.tk.call(close)
        ask.assert_called_once()
        self.assertEqual(self.browser.current_screen, "settings")
        self.assertEqual(dialog.state(), "normal")

    def test_settings_dialog_opens_modeless_when_grab_fails(self):
        """grab に失敗してもダイアログは開く。"""
        # X11 では親が非表示だと transient なダイアログも表示されないため、root を表示しておく
        self.root.deiconify()
        dialog = self.browser.shell.settings_dialog
        with patch.object(dialog, "grab_set", side_effect=tk.TclError("not viewable")):
            self.browser._show_screen("settings")
        self.assertEqual(dialog.state(), "normal")

    # --- B5: 設定ダイアログ上の確認ダイアログの parent ---

    def test_settings_confirm_dialogs_use_settings_dialog_as_parent(self):
        """表示設定ダイアログが開いている間は確認ダイアログの parent に設定ダイアログを使う (B5)。"""
        self.root.deiconify()
        self.browser._show_screen("settings")
        dialog = self.browser.shell.settings_dialog

        with patch("nhk_radio.gui.browser.messagebox.askyesno", return_value=False) as ask_no:
            self.browser._reset_ui_settings()
        self.assertIs(ask_no.call_args.kwargs["parent"], dialog)

        self.browser.ui_settings.dirty = True
        with patch("nhk_radio.gui.browser.messagebox.askyesnocancel", return_value=None) as ask_cancel:
            self.browser._toggle_settings_screen()
        self.assertIs(ask_cancel.call_args.kwargs["parent"], dialog)

    # --- Task 1: ヘッダースリム化・キャッシュ削除ボタンの設定ダイアログ移設 ---

    def test_header_is_slim_and_clear_cache_button_is_in_settings_dialog(self):
        """キャッシュ削除ボタンは設定ダイアログ内にあり、ヘッダーロゴは 40px へスリム化されている。"""
        self.assertIs(
            self.browser.settings_view.settings_screen.master,
            self.browser.shell.settings_dialog,
        )
        ancestors: list[object] = []
        cur: object | None = self.browser.settings_view.clear_cache_button
        while isinstance(cur, tk.Misc):
            ancestors.append(cur)
            cur = getattr(cur, "master", None)
        self.assertIn(self.browser.settings_view.settings_inner, ancestors)
        self.assertNotIn(self.browser.shell.main, ancestors)
        with patch("nhk_radio.gui.build.create_brand_logo", return_value=MagicMock()) as logo_mock:
            EpisodeGuiBrowser(self.programs, Path(self.tmp.name), root=self.root)
        self.assertEqual(logo_mock.call_args.kwargs["size"], 40)


def test_settings_roundtrip(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """表示設定を保存すると、次に起動したブラウザが同じ設定で始まる。"""
    first = make_browser()
    assert first.ui_settings.theme == "light"
    first.ui_settings.set_theme("dark")
    first.ui_settings.set_font_size(14)
    first._save_ui_settings_from_screen()

    second = make_browser()

    assert second.ui_settings.theme == "dark"
    assert second.ui_settings.font_size == 14
