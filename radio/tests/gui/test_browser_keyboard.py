"""ブラウザでのキー操作 (文字入力中の扱い、修飾キーとポップアップ) のテスト。"""

import tkinter as tk
from collections.abc import Callable
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from tests.gui.helpers import BrowserTestCase


class BrowserKeyboardTest(BrowserTestCase):
    """ショートカットが効く場面と効かない場面。"""

    # --- F5: ジャンル選択中のショートカット ---

    def test_genre_combo_focus_counts_as_text_input(self):
        """ジャンル選択にフォーカスがあるときは単キーショートカットを無効にする。"""
        with patch.object(self.browser.root, "focus_get", return_value=self.browser.program_view.genre_combo):
            self.assertTrue(self.browser.key_router.is_text_input_focus())


# キー操作の修飾キーのうち Control を表すビット
_CONTROL_MASK = 0x4


def test_handle_shortcut_ignores_modifiers_and_open_help(make_browser: Callable[..., EpisodeGuiBrowser], tk_root: tk.Tk) -> None:
    """修飾キー付きのキーと、ヘルプを開いている間のキーは無視し、ヘルプを閉じれば効く。"""
    browser = make_browser()
    browser._start_download_selected = MagicMock()  # type: ignore[method-assign]
    browser._start_fetch_selected = MagicMock()  # type: ignore[method-assign]

    # 1) Ctrl 付きの "d" は無視する
    event_ctrl = MagicMock(keysym="d", state=_CONTROL_MASK, widget=tk_root)
    assert browser.key_router.handle_shortcut(event_ctrl) is None
    browser._start_download_selected.assert_not_called()

    # 2) ヘルプを開いている間は "d" を無視する。D はエピソード一覧にフォーカスがあるときだけ効く (アクセシビリティレビュー B1)
    browser.help_dialog.popup = MagicMock()
    browser.help_dialog.popup.winfo_exists.return_value = True
    event_plain = MagicMock(keysym="d", state=0, widget=browser.episode_tree)
    assert browser.key_router.handle_shortcut(event_plain) is None
    browser._start_download_selected.assert_not_called()

    # 3) ヘルプを閉じていれば効く
    browser.help_dialog.popup.winfo_exists.return_value = False
    browser.key_router.handle_shortcut(event_plain)
    browser._start_download_selected.assert_called_once()
