"""メインウィンドウのキー操作 (全体のショートカット、Esc、1 文字のショートカット) の振り分け。"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .cell_selection import CellSelection
from .episode_view import EpisodeDetailView
from .help_dialog import HelpDialog
from .program_view import ProgramListView
from .toolkit import tk
from .tooltip import Tooltip

logger = logging.getLogger(__name__)

# キーイベントの state のうち、1 文字ショートカットを無効にする修飾キーのビット
# 0x4: Control, 0x8: Mod1/Alt, 0x100000: Command (macOS)
CONTROL_MASK = 0x4
MOD1_MASK = 0x8
MAC_COMMAND_MASK = 0x100000
SHORTCUT_BLOCKING_MODIFIERS = CONTROL_MASK | MOD1_MASK | MAC_COMMAND_MASK
# Shift のビット。「?」の入力判定に使う
SHIFT_MASK = 0x1


@dataclass(frozen=True)
class KeyActions:
    """キー操作から呼ぶ処理と、振り分けに使う画面の状態。"""

    current_screen: Callable[[], str]
    is_loading: Callable[[], bool]
    close_settings: Callable[[], object]
    clear_program_search: Callable[[], str | None]
    clear_episode_search: Callable[[], str | None]
    focus_program_search: Callable[..., str | None]
    focus_episode_search: Callable[..., str | None]
    fetch_selected: Callable[[], str | None]
    download_selected: Callable[[], str | None]
    toggle_favorite: Callable[[], str | None]
    select_unsaved: Callable[[], str | None]
    sort_by_selected_cell: Callable[[Any], str | None]


class KeyRouter:
    """キー操作を、そのときの画面とフォーカスに合わせて処理へ振り分ける。"""

    def __init__(
        self,
        root: tk.Tk,
        actions: KeyActions,
        help_dialog: HelpDialog,
        tooltip: Tooltip,
        program_view: ProgramListView,
        episode_view: EpisodeDetailView,
        cell_selection: CellSelection,
    ) -> None:
        """振り分けに使う部品を受け取る。割り当ては install で行う。

        Args:
            root: メインウィンドウ。
            actions: キー操作から呼ぶ処理。
            help_dialog: ヘルプダイアログ。
            tooltip: ツールチップ。
            program_view: 番組一覧のビュー。
            episode_view: エピソード一覧のビュー。
            cell_selection: 選択セル欄。
        """
        self.root = root
        self.actions = actions
        self._help_dialog = help_dialog
        self._tooltip = tooltip
        self._program_view = program_view
        self._episode_view = episode_view
        self._cell_selection = cell_selection

    def install(self) -> None:
        """アプリ全体のキー割り当てをする。"""
        actions = self.actions
        for sequence, callback in (
            ("<Control-f>", actions.focus_program_search),
            ("<Command-f>", actions.focus_program_search),
            ("<Control-l>", actions.focus_episode_search),
            ("<Command-l>", actions.focus_episode_search),
            ("<F1>", self._help_dialog.show),
            ("<Escape>", self.handle_escape),
            ("<KeyPress>", self.handle_shortcut),
        ):
            self.root.bind_all(sequence, callback, add="+")

    def is_text_input_focus(self) -> bool:
        """文字を入力する欄にフォーカスがあれば True を返す。"""
        widget = self.root.focus_get()
        if widget is None:
            return False
        return widget in {
            self._program_view.search_entry,
            self._episode_view.search_entry,
            self._cell_selection.entry,
            # ジャンル選択中の文字入力で F / D が発火しないようにする (F5)
            self._program_view.genre_combo,
        }

    def handle_escape(self, _event: Any = None) -> str | None:
        """Esc の処理。ツールチップ、ヘルプ、表示設定、検索欄の順に 1 つだけ閉じる・消す。

        Returns:
            処理したら "break"。何もしなければ None。
        """
        # ツールチップは Esc で消せるようにする (アクセシビリティレビュー C2)
        if self._tooltip.is_visible():
            self._tooltip.hide()
            return "break"
        help_result = self._help_dialog.handle_escape()
        if help_result is not None:
            return help_result
        if self.actions.current_screen() == "settings":
            self.actions.close_settings()
            return "break"
        if self.is_text_input_focus():
            widget = self.root.focus_get()
            if widget is self._program_view.search_entry:
                return self.actions.clear_program_search()
            if widget is self._episode_view.search_entry:
                return self.actions.clear_episode_search()
        return None

    def handle_shortcut(self, event: Any) -> str | None:
        """1 文字のショートカットを処理する。

        誤操作や音声入力での誤動作を防ぐため、対象の一覧にフォーカスがあるときだけ効かせる
        (アクセシビリティレビュー B1)。F / B / S は番組一覧、D / U / S はエピソード一覧、? はどちらでも効く。

        Returns:
            処理したら処理の戻り値 ("break")。対象外のキーなら None。
        """
        if (
            self.actions.current_screen() != "browser"
            or self.actions.is_loading()
            or self.is_text_input_focus()
        ):
            return None
        # ヘルプダイアログなどの別ウィンドウが開いている時はショートカットを無効化 (G10)
        if self._help_dialog.is_open():
            return None
        widget = getattr(event, "widget", None)
        if widget and hasattr(widget, "winfo_toplevel"):
            try:
                if widget.winfo_toplevel() != self.root:
                    return None
            except Exception as e:
                # 破棄済みのウィジェットなどで判定できなくても、ショートカットの処理は続ける
                logger.debug(
                    f"ショートカットの対象ウィンドウを判定できませんでした: {e}"
                )
        # 修飾キー (Control, Alt/Option, Command など) が押されている場合は無視 (G10)
        if getattr(event, "state", 0) & SHORTCUT_BLOCKING_MODIFIERS:
            return None
        key = (event.keysym or "").lower()
        in_program_tree = widget is self._program_view.tree
        in_episode_tree = widget is self._episode_view.tree
        if in_program_tree and key == "f":
            return self.actions.fetch_selected()
        if in_episode_tree and key == "d":
            return self.actions.download_selected()
        if in_program_tree and key == "b":
            return self.actions.toggle_favorite()
        if in_episode_tree and key == "u":
            return self.actions.select_unsaved()
        if (in_program_tree or in_episode_tree) and key == "s":
            return self.actions.sort_by_selected_cell(widget)
        if (
            (in_program_tree or in_episode_tree)
            and key in {"question", "slash"}
            and bool(event.state & SHIFT_MASK)
        ):
            return self._help_dialog.show()
        return None
