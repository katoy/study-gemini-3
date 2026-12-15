"""GUI episodes Mixin — エピソードツリーの表示・検索・フィルタ。"""

import contextlib
import logging
import tkinter as tk

from ...constants import CACHE_TTL_INFINITE
from ...downloads import episode_key as _episode_key
from ...downloads import get_downloaded_episode_keys
from ...types import Episode, Program
from ..episode_view import SAVED_CELL_TEXT
from ..list_queries import filter_episodes, sort_episodes, toggle_sort_state
from ..protocols import MixinBase

logger = logging.getLogger(__name__)

# 「保存済みのみ」の切り替え可否を更新するまでの遅延 (ms)。描画が続くときにまとめて 1 回にする
SAVED_BUTTON_REFRESH_DELAY_MS = 200
# エピソード検索の入力が止まってから絞り込むまでの遅延 (ms)
EPISODE_FILTER_DEBOUNCE_MS = 150


class GuiEpisodeMixin(MixinBase):
    """Logic for episode listing, filtering, and selection."""

    def _render_episode_rows(
        self, program: Program, episodes: list[Episode], clear_selection: bool = True
    ):
        preserved_keys: tuple[str, ...] = ()
        if not clear_selection:
            preserved_keys = self._selected_episode_keys() or self.selected_episode_keys
        rendered = self._sorted_episodes(episodes)
        to_check, self.selected_episode_keys = self.episode_view.render_rows(
            rendered,
            total_count=len(episodes),
            clear_selection=clear_selection,
            preserved_keys=preserved_keys,
        )
        # 保存状態はメモリ上のキャッシュから付ける。UI スレッドではファイル I/O をしない (G13)
        for iid, episode in to_check:
            self.episode_view.set_saved(iid, self.saved_episodes.contains(episode))
        self._schedule_saved_button_refresh()

    def _find_saved_keys(self, program: Program, episodes: list[Episode]) -> set[str]:
        """番組のエピソードのうち、保存済みのもののキーを返す。ワーカースレッドで呼ばれる (G13)。"""
        return get_downloaded_episode_keys(
            self.output_dir, program, episodes, audio_only=self.audio_only
        )

    def _start_saved_keys_refresh(self) -> None:
        """表示中の番組の全エピソードの保存状態を、バックグラウンドで判定し直す (G13)。"""
        program = self.displayed_program
        if program is None:
            return
        self.saved_episodes.refresh(program, self.displayed_episodes)

    def _on_saved_keys_ready(self, program: Program) -> None:
        """判定した保存状態を、保存列・ボタン・概要・一覧に反映する。"""
        for iid, episode in self.episode_view.episodes_by_item.items():
            self.episode_view.set_saved(iid, self.saved_episodes.contains(episode))
        was_saved_only = self.episode_saved_only_var.get()
        self._refresh_saved_only_button_state()
        self._refresh_program_overview_stats()
        # 保存状態で絞り込み・並べ替えをしているときは、一覧を描き直す
        if (
            was_saved_only
            or self.episode_saved_only_var.get()
            or self.episode_sort_state[0] == "saved"
        ):
            self._render_episode_rows(
                program, self.displayed_episodes, clear_selection=False
            )

    def _refresh_downloaded_column(self) -> None:
        """ダウンロード完了や削除の後に、保存状態をバックグラウンドで判定し直す (G13)。"""
        if self.displayed_program is None:
            return
        self._start_saved_keys_refresh()

    def _is_saved_item(self, item_id: str) -> bool:
        values = self.episode_tree.item(item_id, "values")
        return bool(values and SAVED_CELL_TEXT in str(values[0]))

    def _schedule_saved_button_refresh(self):
        if self.saved_button_refresh_pending:
            return
        self.saved_button_refresh_pending = True
        self.root.after(
            SAVED_BUTTON_REFRESH_DELAY_MS, self._refresh_saved_only_button_state
        )

    def _refresh_saved_only_button_state(self):
        self.saved_button_refresh_pending = False

        # 保存状態はメモリ上のキャッシュから判断する (G13)
        has_saved = bool(
            self.displayed_program
            and self.displayed_episodes
            and self.saved_episodes.keys
        )

        if has_saved:
            self.episode_view.saved_only_check.state(["!disabled"])
        else:
            self.episode_view.saved_only_check.state(["disabled"])
            if self.episode_saved_only_var.get():
                self.episode_saved_only_var.set(False)

    def _on_episode_filter_change(self, *_args):
        if self._episode_search_timer:
            with contextlib.suppress(tk.TclError, ValueError):
                self.root.after_cancel(self._episode_search_timer)
        self._episode_search_timer = self.root.after(
            EPISODE_FILTER_DEBOUNCE_MS, self._apply_episode_filter
        )

    def _apply_episode_filter(self):
        if self.displayed_program:
            self._render_episode_rows(
                self.displayed_program, self.displayed_episodes, clear_selection=False
            )

    def _clear_episode_search(self, _event=None):
        self.episode_search_var.set("")
        # set("") の trace でスケジュールされたタイマーを確実にキャンセルして二重描画を防止 (2-3)
        if self._episode_search_timer:
            with contextlib.suppress(tk.TclError, ValueError):
                self.root.after_cancel(self._episode_search_timer)
            self._episode_search_timer = None
        self._apply_episode_filter()
        self.episode_view.search_entry.focus_set()
        return "break"

    def _select_unsaved_episodes(self, _event=None):
        """表示中のエピソードのうち未保存の回だけをすべて選択する。"""
        if self.displayed_program is None:
            return "break"
        if not self.episode_view.episodes_by_item:
            self.status_var.set("選択できるエピソードがありません。")
            return "break"
        unsaved_ids = [
            item_id
            for item_id, episode in self.episode_view.episodes_by_item.items()
            if not self.saved_episodes.contains(episode)
        ]
        if unsaved_ids:
            self.episode_tree.selection_set(unsaved_ids)
            self.episode_tree.focus(unsaved_ids[0])
            self.episode_tree.see(unsaved_ids[0])
            self.status_var.set(
                f"未保存のエピソード {len(unsaved_ids)} 件を選択しました。"
            )
        else:
            self.episode_tree.selection_remove(self.episode_tree.selection())
            self.episode_tree.focus("")
            self.status_var.set("表示中のエピソードはすべて保存済みです。")
        self._on_episode_selection_change()
        return "break"

    def _sorted_episodes(self, episodes: list[Episode]) -> list[Episode]:
        """検索語と「保存済みのみ」で絞り込み、選んだ列で並べ替える。

        保存状態はメモリ上のキャッシュを使う。入力のたびにファイル I/O をしない (G13)。
        """
        saved_keys = self.saved_episodes.keys
        filtered = filter_episodes(
            episodes,
            search_text=self.episode_search_var.get(),
            saved_only=self.episode_saved_only_var.get()
            and self.displayed_program is not None,
            saved_keys=saved_keys,
        )
        return sort_episodes(filtered, self.episode_sort_state, saved_keys)

    def _toggle_episode_sort(self, col: str):
        self.episode_sort_state = toggle_sort_state(self.episode_sort_state, col)
        self._update_episode_tree_headings()
        if self.displayed_program:
            self._render_episode_rows(
                self.displayed_program, self.displayed_episodes, clear_selection=False
            )

    def _update_episode_tree_headings(self):
        self.episode_view.update_headings(self.episode_sort_state)

    def _update_episode_selection_summary(self):
        self.episode_view.update_selection_summary()

    def _on_episode_selection_change(self, _event=None):
        self.selected_episode_keys = self._selected_episode_keys()
        self._update_episode_selection_summary()
        self.cell_selection.sync(self.episode_tree)

    def _selected_episode_keys(self) -> tuple[str, ...]:
        keys: list[str] = []
        for item_id in self.episode_tree.selection():
            episode = self.episode_view.episodes_by_item.get(item_id)
            if episode is not None:
                keys.append(_episode_key(episode))
        return tuple(keys)

    def _on_episode_tree_click(self, event):
        cell = self._tree_cell_from_event(self.episode_tree, event)
        if cell is None:
            return None
        item_id, column_id, value = cell

        # 「保存済」セルのクリックでデフォルトプレイヤーで再生
        # column_id は "#1"（saved カラムのインデックス）
        if column_id == "#1" and SAVED_CELL_TEXT in str(value):
            self._play_episode_file(item_id)
            return "break"

        self.cell_selection.select(self.episode_tree, column_id, value)
        return None

    def _show_episodes(self, program: Program, episodes: list[Episode], message: str):
        if self._program_key(self.displayed_program) != self._program_key(program):
            self.selected_episode_keys = ()
            # 前の番組の保存状態を使わない
            self.saved_episodes.reset()
        self.displayed_program = program
        self.displayed_episodes = list(episodes)
        self.episode_view.episode_title_var.set(
            f"エピソード一覧: {program.display_title or program.title}"
        )
        self.episode_message_var.set(message)
        self._render_episode_rows(program, episodes, clear_selection=False)
        if episodes:
            self._start_saved_keys_refresh()

    def _on_episode_tree_motion(self, event):
        """マウスホバーで saved カラムの「保存済」に hand cursor と tooltip を表示。"""
        cell = self._tree_cell_from_event(self.episode_tree, event)
        # column_id は "#1"（saved カラムのインデックス）
        if cell and cell[1] == "#1" and SAVED_CELL_TEXT in str(cell[2]):
            self.episode_tree.config(cursor="hand2")
            self.tooltip.show(
                event, "クリック: 再生 | 右クリック / Shift+F10: メニュー"
            )
        else:
            self.episode_tree.config(cursor="")
            self.tooltip.hide()

    def _on_episode_tree_leave(self, _event):
        """マウスが tree を離れたら cursor と tooltip をリセット。"""
        self.episode_tree.config(cursor="")
        self.tooltip.hide()

    def _focus_episode_search(self, _event=None):
        self.episode_view.search_entry.focus_set()
        return "break"

    def _cached_episodes_for(self, program: Program) -> list[Episode] | None:
        """指定した番組のキャッシュされたエピソードを返す。"""
        return self.data_manager.get_cached_episodes(
            program, ttl_seconds=CACHE_TTL_INFINITE
        )
