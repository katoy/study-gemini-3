"""画面の部品とキー操作に渡す処理 (callback) を、ブラウザのメソッドから組み立てる。

どのボタンやキーがブラウザのどのメソッドを呼ぶかを、ここ 1 か所にまとめる。
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from .build import ShellCallbacks
from .episode_view import EpisodeCallbacks
from .keyboard import KeyActions
from .program_view import ProgramListCallbacks
from .settings_view import SettingsCallbacks

if TYPE_CHECKING:
    from .browser import EpisodeGuiBrowser


def build_shell_callbacks(browser: EpisodeGuiBrowser) -> ShellCallbacks:
    """画面全体と各ビューに渡す処理を組み立てる。

    help_dialog・tooltip・cell_selection を作った後に呼ぶ。

    Args:
        browser: 処理を持つブラウザ。

    Returns:
        AppShell に渡す処理。
    """
    return ShellCallbacks(
        program=ProgramListCallbacks(
            open_ondemand_site=browser._open_ondemand_site,
            refresh_program_list=browser._refresh_program_list,
            bind_tooltip=browser.tooltip.bind,
            on_genre_change=browser._on_program_filter_change,
            clear_search=browser._clear_program_search,
            focus_tree_from_search=browser._focus_program_tree_from_search,
            commit_search=browser._commit_program_search,
            on_search_focus_in=browser._on_program_search_focus_in,
            on_search_focus_out=browser._on_program_search_focus_out,
            toggle_sort=browser._toggle_program_sort,
            on_select=browser._on_program_select,
            on_tree_click=browser._on_program_tree_click,
            on_double_click=browser._on_program_double_click,
            start_fetch=browser._start_fetch_selected,
            copy_selected_cell=browser.cell_selection.copy_to_clipboard,
            move_selected_cell=browser.cell_selection.move,
        ),
        episode=EpisodeCallbacks(
            start_fetch=browser._start_fetch_selected,
            start_download=browser._start_download_selected,
            toggle_favorite=browser._toggle_favorite_selected,
            open_program_folder=browser._open_selected_program_folder,
            select_unsaved=browser._select_unsaved_episodes,
            clear_search=browser._clear_episode_search,
            hide_error_banner=browser._hide_error_banner,
            toggle_sort=browser._toggle_episode_sort,
            on_tree_click=browser._on_episode_tree_click,
            on_tree_motion=browser._on_episode_tree_motion,
            on_tree_leave=browser._on_episode_tree_leave,
            on_selection_change=browser._on_episode_selection_change,
            copy_selected_cell=browser.cell_selection.copy_to_clipboard,
            on_right_click=browser._on_episode_tree_right_click,
            on_menu_key=browser._on_episode_tree_menu_key,
            move_selected_cell=browser.cell_selection.move,
        ),
        settings=SettingsCallbacks(
            close=browser._toggle_settings_screen,
            clear_cache=browser._clear_cache,
            reset=browser._reset_ui_settings,
            save=browser._save_ui_settings_from_screen,
            apply_theme=browser._apply_theme,
            decrease_font_size=browser._decrease_font_size,
            increase_font_size=browser._increase_font_size,
            apply_font_size_preset=browser._apply_font_size_preset,
            on_scale=browser._on_font_size_scale,
            on_scale_left=browser._on_font_size_scale_left,
            on_scale_right=browser._on_font_size_scale_right,
            on_scale_home=browser._on_font_size_scale_home,
            on_scale_end=browser._on_font_size_scale_end,
        ),
        show_help=browser.help_dialog.show,
        toggle_settings=browser._toggle_settings_screen,
        cancel_download=browser._on_cancel_one,
        cancel_all_downloads=browser._on_cancel_all,
    )


def build_key_actions(browser: EpisodeGuiBrowser) -> KeyActions:
    """キー操作から呼ぶ処理を組み立てる。

    画面の状態はキーを押した時点の値を読むため、関数で包んで渡す。

    Args:
        browser: 処理を持つブラウザ。

    Returns:
        KeyRouter に渡す処理。
    """
    return KeyActions(
        current_screen=lambda: browser.current_screen,
        is_loading=lambda: browser.loading,
        close_settings=lambda: browser._show_screen("browser"),
        clear_program_search=lambda: browser._clear_program_search(),
        clear_episode_search=lambda: browser._clear_episode_search(),
        focus_program_search=browser._focus_program_search,
        focus_episode_search=browser._focus_episode_search,
        fetch_selected=lambda: browser._start_fetch_selected(),
        download_selected=lambda: browser._start_download_selected(),
        toggle_favorite=lambda: browser._toggle_favorite_selected(),
        select_unsaved=lambda: browser._select_unsaved_episodes(),
        sort_by_selected_cell=lambda tree: browser._sort_tree_by_selected_cell(tree),
    )
