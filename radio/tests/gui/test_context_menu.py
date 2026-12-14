"""エピソード一覧の右クリックメニュー (開くボタンとキー、メニューの使い回し、項目名) のテスト。"""

import tkinter as tk
from unittest.mock import MagicMock, patch

from nhk_radio.gui.episode_view import context_menu_buttons, keyboard_menu_sequences
from tests.gui.helpers import BrowserTestCase

# ── G12: 右クリックに使うボタン ─────────────────────────


def test_context_menu_buttons_on_aqua() -> None:
    """macOS (aqua) では Button-2 と Button-3 の両方で右クリックメニューを開く。"""
    assert context_menu_buttons("aqua") == ("<Button-2>", "<Button-3>")


def test_context_menu_buttons_on_x11_and_windows() -> None:
    """Linux (x11) と Windows (win32) では、中ボタンの Button-2 にメニューを割り当てない。"""
    assert context_menu_buttons("x11") == ("<Button-3>",)
    assert context_menu_buttons("win32") == ("<Button-3>",)


def test_keyboard_menu_sequences() -> None:
    """メニューキーの名前は OS ごとに選ぶ。x11 の Tk が知らない App を x11 では使わない。"""
    assert keyboard_menu_sequences("win32") == ("<Shift-F10>", "<Key-App>")
    assert keyboard_menu_sequences("x11") == ("<Shift-F10>", "<Key-Menu>")
    assert keyboard_menu_sequences("aqua") == ("<Shift-F10>",)


# ── G12: 右クリックメニューの使い回し、F2: 項目名 ─────────────────


class BrowserContextMenuTest(BrowserTestCase):
    """エピソード一覧の右クリックメニュー。"""

    def _open_context_menu(self) -> None:
        with patch.object(tk.Menu, "tk_popup"), patch.object(self.browser, "_is_saved_item", return_value=True):
            self.browser._show_episode_context_menu(MagicMock(x_root=0, y_root=0), "episode-0")

    def test_context_menu_is_reused(self):
        """右クリックのたびに Menu を作らず、1 つを使い回す。"""
        self._open_context_menu()
        first = self.browser.episode_context_menu
        menus_before = [w for w in self.root.winfo_children() if isinstance(w, tk.Menu)]
        self._open_context_menu()
        self._open_context_menu()
        menus_after = [w for w in self.root.winfo_children() if isinstance(w, tk.Menu)]

        self.assertIs(self.browser.episode_context_menu, first)
        self.assertEqual(len(menus_after), len(menus_before))

    def test_context_menu_entries_are_rebuilt(self):
        """使い回すメニューの項目は毎回作り直し、項目が増え続けない。"""
        self._open_context_menu()
        menu = self.browser.episode_context_menu
        assert menu is not None
        count = menu.index("end")
        self._open_context_menu()

        self.assertEqual(menu.index("end"), count)

    def _menu_labels(self, saved: bool) -> list[str]:
        # メニューは使い回すため、毎回作り直させて差し替えた tk.Menu の呼び出しを数える (G12)
        self.browser.episode_context_menu = None
        with (
            patch("nhk_radio.gui.listing.operations.tk.Menu") as menu_cls,
            patch.object(self.browser, "_is_saved_item", return_value=saved),
        ):
            self.browser._show_episode_context_menu(MagicMock(x_root=0, y_root=0), "episode-0")
        return [c.kwargs["label"] for c in menu_cls.return_value.add_command.call_args_list]

    # --- F2: 右クリックメニューのラベル ---

    def test_context_menu_download_label_matches_saved_state(self):
        """未保存の行は「ダウンロード」、保存済みの行は「再度ダウンロード」と表示する。"""
        self.assertIn("ダウンロード", self._menu_labels(saved=False))
        self.assertNotIn("再度ダウンロード", self._menu_labels(saved=False))
        self.assertIn("再度ダウンロード", self._menu_labels(saved=True))
