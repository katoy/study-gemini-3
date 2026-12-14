"""wiring (ブラウザのメソッドから callback を組み立てる処理) のテスト。"""

from __future__ import annotations

from dataclasses import fields
from typing import Any
from unittest.mock import MagicMock

import pytest

from nhk_radio.gui.wiring import build_key_actions, build_shell_callbacks

# 各ビューの callback 名と、それを受け持つブラウザの属性
PROGRAM_TARGETS = {
    "open_ondemand_site": "_open_ondemand_site",
    "refresh_program_list": "_refresh_program_list",
    "bind_tooltip": "tooltip.bind",
    "on_genre_change": "_on_program_filter_change",
    "clear_search": "_clear_program_search",
    "focus_tree_from_search": "_focus_program_tree_from_search",
    "commit_search": "_commit_program_search",
    "on_search_focus_in": "_on_program_search_focus_in",
    "on_search_focus_out": "_on_program_search_focus_out",
    "toggle_sort": "_toggle_program_sort",
    "on_select": "_on_program_select",
    "on_tree_click": "_on_program_tree_click",
    "on_double_click": "_on_program_double_click",
    "start_fetch": "_start_fetch_selected",
    "copy_selected_cell": "cell_selection.copy_to_clipboard",
    "move_selected_cell": "cell_selection.move",
}
EPISODE_TARGETS = {
    "start_fetch": "_start_fetch_selected",
    "start_download": "_start_download_selected",
    "toggle_favorite": "_toggle_favorite_selected",
    "open_program_folder": "_open_selected_program_folder",
    "select_unsaved": "_select_unsaved_episodes",
    "clear_search": "_clear_episode_search",
    "hide_error_banner": "_hide_error_banner",
    "toggle_sort": "_toggle_episode_sort",
    "on_tree_click": "_on_episode_tree_click",
    "on_tree_motion": "_on_episode_tree_motion",
    "on_tree_leave": "_on_episode_tree_leave",
    "on_selection_change": "_on_episode_selection_change",
    "copy_selected_cell": "cell_selection.copy_to_clipboard",
    "on_right_click": "_on_episode_tree_right_click",
    "on_menu_key": "_on_episode_tree_menu_key",
    "move_selected_cell": "cell_selection.move",
}
SETTINGS_TARGETS = {
    "close": "_toggle_settings_screen",
    "clear_cache": "_clear_cache",
    "reset": "_reset_ui_settings",
    "save": "_save_ui_settings_from_screen",
    "apply_theme": "_apply_theme",
    "decrease_font_size": "_decrease_font_size",
    "increase_font_size": "_increase_font_size",
    "apply_font_size_preset": "_apply_font_size_preset",
    "on_scale": "_on_font_size_scale",
    "on_scale_left": "_on_font_size_scale_left",
    "on_scale_right": "_on_font_size_scale_right",
    "on_scale_home": "_on_font_size_scale_home",
    "on_scale_end": "_on_font_size_scale_end",
}


def _resolve(obj: Any, dotted: str) -> Any:
    for name in dotted.split("."):
        obj = getattr(obj, name)
    return obj


@pytest.mark.parametrize(
    ("group", "targets"),
    [("program", PROGRAM_TARGETS), ("episode", EPISODE_TARGETS), ("settings", SETTINGS_TARGETS)],
)
def test_build_shell_callbacks_views(group: str, targets: dict[str, str]) -> None:
    """各ビューの callback は、対応するブラウザの処理そのものになる。"""
    browser = MagicMock()
    callbacks = getattr(build_shell_callbacks(browser), group)
    assert {field.name for field in fields(callbacks)} == set(targets)
    for name, target in targets.items():
        assert getattr(callbacks, name) is _resolve(browser, target), name


def test_build_shell_callbacks_shell() -> None:
    """画面全体の callback は、ヘルプ・表示設定・ダウンロード中止の処理になる。"""
    browser = MagicMock()
    callbacks = build_shell_callbacks(browser)
    assert callbacks.show_help is browser.help_dialog.show
    assert callbacks.toggle_settings is browser._toggle_settings_screen
    assert callbacks.cancel_download is browser._on_cancel_one
    assert callbacks.cancel_all_downloads is browser._on_cancel_all


def test_build_key_actions_reads_state_when_called() -> None:
    """画面の状態は、呼んだ時点のブラウザの値を返す。"""
    browser = MagicMock()
    actions = build_key_actions(browser)
    browser.current_screen = "settings"
    browser.loading = True
    assert actions.current_screen() == "settings"
    assert actions.is_loading() is True
    assert actions.focus_program_search is browser._focus_program_search
    assert actions.focus_episode_search is browser._focus_episode_search


@pytest.mark.parametrize(
    ("name", "target"),
    [
        ("clear_program_search", "_clear_program_search"),
        ("clear_episode_search", "_clear_episode_search"),
        ("fetch_selected", "_start_fetch_selected"),
        ("download_selected", "_start_download_selected"),
        ("toggle_favorite", "_toggle_favorite_selected"),
        ("select_unsaved", "_select_unsaved_episodes"),
    ],
)
def test_build_key_actions_calls_latest_method(name: str, target: str) -> None:
    """キー操作は、呼んだ時点でブラウザが持つメソッドを呼ぶ (後から差し替えても効く)。"""
    browser = MagicMock()
    actions = build_key_actions(browser)
    replaced = MagicMock(return_value="break")
    setattr(browser, target, replaced)
    assert getattr(actions, name)() == "break"
    replaced.assert_called_once_with()


def test_build_key_actions_close_settings_and_sort() -> None:
    """表示設定はメイン画面へ戻して閉じ、並べ替えは押した一覧を渡す。"""
    browser = MagicMock()
    actions = build_key_actions(browser)
    actions.close_settings()
    browser._show_screen.assert_called_once_with("browser")
    tree = MagicMock()
    assert actions.sort_by_selected_cell(tree) is browser._sort_tree_by_selected_cell.return_value
    browser._sort_tree_by_selected_cell.assert_called_once_with(tree)
