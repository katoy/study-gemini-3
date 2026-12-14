"""KeyRouter (キー操作の振り分け) のテスト。ウィジェットはモックで代用し、Tk を使わない。"""

from __future__ import annotations

from dataclasses import fields
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from nhk_radio.gui.keyboard import (
    CONTROL_MASK,
    MAC_COMMAND_MASK,
    MOD1_MASK,
    SHIFT_MASK,
    KeyActions,
    KeyRouter,
)


class _Harness:
    """モックの部品で組み立てた KeyRouter。"""

    def __init__(self) -> None:
        self.root: Any = MagicMock()
        self.root.focus_get.return_value = None
        self.help_dialog: Any = MagicMock()
        self.help_dialog.handle_escape.return_value = None
        self.help_dialog.is_open.return_value = False
        self.help_dialog.show.return_value = "break"
        self.tooltip: Any = MagicMock()
        self.tooltip.is_visible.return_value = False
        self.program_view: Any = MagicMock(
            tree=self._widget(), search_entry=self._widget(), genre_combo=self._widget()
        )
        self.episode_view: Any = MagicMock(tree=self._widget(), search_entry=self._widget())
        self.cell_selection: Any = MagicMock(entry=self._widget())
        self.mocks = {field.name: MagicMock(return_value="break") for field in fields(KeyActions)}
        self.mocks["current_screen"].return_value = "browser"
        self.mocks["is_loading"].return_value = False
        self.router = KeyRouter(
            self.root,
            KeyActions(**self.mocks),
            self.help_dialog,
            self.tooltip,
            self.program_view,
            self.episode_view,
            self.cell_selection,
        )

    def _widget(self) -> MagicMock:
        widget = MagicMock()
        widget.winfo_toplevel.return_value = self.root
        return widget

    def key(self, keysym: str | None, widget: Any, state: int = 0) -> SimpleNamespace:
        return SimpleNamespace(keysym=keysym, state=state, widget=widget)


@pytest.fixture
def h() -> _Harness:
    return _Harness()


def test_install(h: _Harness) -> None:
    """全体の割り当てをすべて add で登録する。"""
    h.router.install()
    bound = {call.args[0]: call.args[1] for call in h.root.bind_all.call_args_list}
    assert bound == {
        "<Control-f>": h.mocks["focus_program_search"],
        "<Command-f>": h.mocks["focus_program_search"],
        "<Control-l>": h.mocks["focus_episode_search"],
        "<Command-l>": h.mocks["focus_episode_search"],
        "<F1>": h.help_dialog.show,
        "<Escape>": h.router.handle_escape,
        "<KeyPress>": h.router.handle_shortcut,
    }
    assert all(call.kwargs == {"add": "+"} for call in h.root.bind_all.call_args_list)


def test_is_text_input_focus(h: _Harness) -> None:
    """検索欄・選択セル欄・ジャンル選択にフォーカスがあるときだけ True。"""
    assert not h.router.is_text_input_focus()
    for widget in (
        h.program_view.search_entry,
        h.episode_view.search_entry,
        h.cell_selection.entry,
        h.program_view.genre_combo,
    ):
        h.root.focus_get.return_value = widget
        assert h.router.is_text_input_focus()
    h.root.focus_get.return_value = h.program_view.tree
    assert not h.router.is_text_input_focus()


def test_handle_escape_hides_tooltip_first(h: _Harness) -> None:
    """ツールチップが出ていれば、ほかより先に消す。"""
    h.tooltip.is_visible.return_value = True
    h.help_dialog.handle_escape.return_value = "break"
    assert h.router.handle_escape() == "break"
    h.tooltip.hide.assert_called_once()
    h.help_dialog.handle_escape.assert_not_called()


def test_handle_escape_help_dialog(h: _Harness) -> None:
    """ヘルプが処理したら、表示設定は閉じない。"""
    h.help_dialog.handle_escape.return_value = "break"
    h.mocks["current_screen"].return_value = "settings"
    assert h.router.handle_escape() == "break"
    h.mocks["close_settings"].assert_not_called()


def test_handle_escape_closes_settings(h: _Harness) -> None:
    """表示設定を開いていれば閉じる。"""
    h.mocks["current_screen"].return_value = "settings"
    assert h.router.handle_escape() == "break"
    h.mocks["close_settings"].assert_called_once()


def test_handle_escape_clears_search(h: _Harness) -> None:
    """検索欄にフォーカスがあれば、その欄の検索語を消す。"""
    h.root.focus_get.return_value = h.program_view.search_entry
    assert h.router.handle_escape() == "break"
    h.mocks["clear_program_search"].assert_called_once()

    h.root.focus_get.return_value = h.episode_view.search_entry
    assert h.router.handle_escape() == "break"
    h.mocks["clear_episode_search"].assert_called_once()


def test_handle_escape_does_nothing_elsewhere(h: _Harness) -> None:
    """ほかの入力欄や、入力欄以外にフォーカスがあれば何もしない。"""
    h.root.focus_get.return_value = h.cell_selection.entry
    assert h.router.handle_escape() is None
    h.root.focus_get.return_value = h.program_view.tree
    assert h.router.handle_escape() is None
    h.mocks["clear_program_search"].assert_not_called()


@pytest.mark.parametrize(
    ("keysym", "in_program", "action"),
    [
        ("f", True, "fetch_selected"),
        ("b", True, "toggle_favorite"),
        ("d", False, "download_selected"),
        ("u", False, "select_unsaved"),
        ("F", True, "fetch_selected"),
    ],
)
def test_handle_shortcut_single_keys(h: _Harness, keysym: str, in_program: bool, action: str) -> None:
    """1 文字のショートカットは対象の一覧にフォーカスがあるときだけ効く。"""
    own = h.program_view.tree if in_program else h.episode_view.tree
    other = h.episode_view.tree if in_program else h.program_view.tree
    assert h.router.handle_shortcut(h.key(keysym, other)) is None
    h.mocks[action].assert_not_called()
    assert h.router.handle_shortcut(h.key(keysym, own)) == "break"
    h.mocks[action].assert_called_once_with()


def test_handle_shortcut_sort(h: _Harness) -> None:
    """S はどちらの一覧でも、フォーカスのある一覧を並べ替える。"""
    for tree in (h.program_view.tree, h.episode_view.tree):
        assert h.router.handle_shortcut(h.key("s", tree)) == "break"
        h.mocks["sort_by_selected_cell"].assert_called_with(tree)
    assert h.router.handle_shortcut(h.key("s", h._widget())) is None


@pytest.mark.parametrize("keysym", ["question", "slash"])
def test_handle_shortcut_help(h: _Harness, keysym: str) -> None:
    """? (Shift 付き) は一覧にフォーカスがあるときだけヘルプを開く。"""
    assert h.router.handle_shortcut(h.key(keysym, h.episode_view.tree)) is None
    assert h.router.handle_shortcut(h.key(keysym, h._widget(), state=SHIFT_MASK)) is None
    h.help_dialog.show.assert_not_called()
    assert h.router.handle_shortcut(h.key(keysym, h.program_view.tree, state=SHIFT_MASK)) == "break"
    h.help_dialog.show.assert_called_once_with()


@pytest.mark.parametrize("modifier", [CONTROL_MASK, MOD1_MASK, MAC_COMMAND_MASK])
def test_handle_shortcut_ignores_modifiers(h: _Harness, modifier: int) -> None:
    """Control・Alt・Command 付きのキーは無視する。"""
    assert h.router.handle_shortcut(h.key("f", h.program_view.tree, state=modifier)) is None
    h.mocks["fetch_selected"].assert_not_called()


def test_handle_shortcut_ignored_by_screen_state(h: _Harness) -> None:
    """表示設定中・取得中・入力欄にフォーカス・ヘルプ表示中は効かない。"""
    event = h.key("f", h.program_view.tree)
    h.mocks["current_screen"].return_value = "settings"
    assert h.router.handle_shortcut(event) is None
    h.mocks["current_screen"].return_value = "browser"

    h.mocks["is_loading"].return_value = True
    assert h.router.handle_shortcut(event) is None
    h.mocks["is_loading"].return_value = False

    h.root.focus_get.return_value = h.program_view.search_entry
    assert h.router.handle_shortcut(event) is None
    h.root.focus_get.return_value = None

    h.help_dialog.is_open.return_value = True
    assert h.router.handle_shortcut(event) is None
    h.mocks["fetch_selected"].assert_not_called()


def test_handle_shortcut_ignores_other_toplevel(h: _Harness) -> None:
    """別のウィンドウのウィジェットで押されたキーは無視する。"""
    widget = h.program_view.tree
    widget.winfo_toplevel.return_value = MagicMock()
    assert h.router.handle_shortcut(h.key("f", widget)) is None
    h.mocks["fetch_selected"].assert_not_called()


def test_handle_shortcut_continues_when_toplevel_unknown(h: _Harness, caplog: pytest.LogCaptureFixture) -> None:
    """ウィンドウを判定できなくても、ショートカットの処理は続ける。"""
    caplog.set_level("DEBUG", logger="nhk_radio.gui.keyboard")
    widget = h.program_view.tree
    widget.winfo_toplevel.side_effect = RuntimeError("破棄済み")
    assert h.router.handle_shortcut(h.key("f", widget)) == "break"
    assert "ショートカットの対象ウィンドウを判定できませんでした" in caplog.text


def test_handle_shortcut_without_widget_or_keysym(h: _Harness) -> None:
    """ウィジェットやキー名の無いイベントでは何もしない。"""
    assert h.router.handle_shortcut(h.key(None, None)) is None
    assert h.router.handle_shortcut(SimpleNamespace(keysym="f")) is None
    assert h.router.handle_shortcut(h.key("x", h.program_view.tree)) is None
