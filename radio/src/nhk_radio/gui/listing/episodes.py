"""GUI episodes Mixin — エピソードツリーの表示・検索・フィルタ。"""

import contextlib
import logging
import queue
import tkinter as tk
from tkinter import ttk
from types import SimpleNamespace

from ...constants import CACHE_TTL_INFINITE
from ...downloads import episode_key as _episode_key
from ...downloads import get_downloaded_episode_keys
from ...types import Episode, Program
from ..accessibility import set_accessible_description
from ..episode_view import SAVED_CELL_TEXT
from ..list_queries import filter_episodes, sort_episodes, toggle_sort_state
from ..protocols import MixinBase

logger = logging.getLogger(__name__)

# 保存状態の判定結果を待つポーリング間隔 (ms)
SAVED_KEYS_POLL_INTERVAL_MS = 50
# 「保存済みのみ」の切り替え可否を更新するまでの遅延 (ms)。描画が続くときにまとめて 1 回にする
SAVED_BUTTON_REFRESH_DELAY_MS = 200
# エピソード検索の入力が止まってから絞り込むまでの遅延 (ms)
EPISODE_FILTER_DEBOUNCE_MS = 150
# ツールチップをマウスポインタから右下にずらす量 (px)
TOOLTIP_OFFSET_X = 14
TOOLTIP_OFFSET_Y = 18


class GuiEpisodeMixin(MixinBase):
    """Logic for episode listing, filtering, and selection."""

    def _render_episode_rows(self, program: Program, episodes: list[Episode], clear_selection: bool = True):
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
        saved_keys = self.displayed_saved_keys
        for iid, episode in to_check:
            self.episode_view.set_saved(iid, _episode_key(episode) in saved_keys)
        self._schedule_saved_button_refresh()

    def _reset_saved_keys(self) -> None:
        """表示中の番組の保存状態のキャッシュを空にする (番組が変わったときなど)。"""
        self.displayed_saved_keys = set[str]()
        self.saved_keys_program_key = None

    def _start_saved_keys_refresh(self) -> None:
        """表示中の番組の全エピソードの保存状態を、バックグラウンドで判定し直す (G13)。

        結果はキュー経由で UI スレッドの _poll_saved_keys が受け取り、_apply_saved_keys で反映する。
        世代番号で、古い番組や古い判定の結果を捨てる。
        """
        program = self.displayed_program
        if program is None:
            return
        self.saved_keys_generation += 1
        generation = self.saved_keys_generation
        episodes = list(self.displayed_episodes)

        import threading

        threading.Thread(
            target=self._saved_keys_worker, args=(program, episodes, generation), daemon=True
        ).start()
        if self.saved_keys_poll_id is None:
            self.saved_keys_poll_id = self.root.after(SAVED_KEYS_POLL_INTERVAL_MS, self._poll_saved_keys)

    def _saved_keys_worker(self, program: Program, episodes: list[Episode], generation: int) -> None:
        """バックグラウンドで保存状態を判定し、結果をキューに入れる。"""
        try:
            keys: set[str] | None = get_downloaded_episode_keys(
                self.output_dir, program, episodes, audio_only=self.audio_only
            )
        except Exception as e:
            logger.warning(f"保存状態の判定に失敗しました: {e}")
            keys = None
        self.saved_keys_queue.put((program, generation, keys))

    def _poll_saved_keys(self) -> None:
        """保存状態の判定結果を受け取り、最新の判定の結果だけを反映する。"""
        self.saved_keys_poll_id = None
        latest_received = False
        while True:
            try:
                program, generation, keys = self.saved_keys_queue.get_nowait()
            except queue.Empty:
                break
            if generation != self.saved_keys_generation:
                continue
            latest_received = True
            if keys is not None and self._program_key(program) == self._program_key(self.displayed_program):
                self._apply_saved_keys(program, keys)
        if not latest_received:
            self.saved_keys_poll_id = self.root.after(SAVED_KEYS_POLL_INTERVAL_MS, self._poll_saved_keys)

    def _apply_saved_keys(self, program: Program, keys: set[str]) -> None:
        """判定した保存状態をキャッシュに入れ、保存列・ボタン・概要・一覧に反映する。"""
        self.displayed_saved_keys = set(keys)
        self.saved_keys_program_key = self._program_key(program)
        for iid, episode in self.displayed_episode_map.items():
            self.episode_view.set_saved(iid, _episode_key(episode) in self.displayed_saved_keys)
        was_saved_only = self.episode_saved_only_var.get()
        self._refresh_saved_only_button_state()
        self._refresh_program_overview_stats()
        # 保存状態で絞り込み・並べ替えをしているときは、一覧を描き直す
        if was_saved_only or self.episode_saved_only_var.get() or self.episode_sort_state[0] == "saved":
            self._render_episode_rows(program, self.displayed_episodes, clear_selection=False)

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
        self.root.after(SAVED_BUTTON_REFRESH_DELAY_MS, self._refresh_saved_only_button_state)

    def _refresh_saved_only_button_state(self):
        self.saved_button_refresh_pending = False
        if not hasattr(self, "episode_saved_only_check"):
            return

        # 保存状態はメモリ上のキャッシュから判断する (G13)
        has_saved = bool(self.displayed_program and self.displayed_episodes and self.displayed_saved_keys)

        if has_saved:
            self.episode_saved_only_check.state(["!disabled"])
        else:
            self.episode_saved_only_check.state(["disabled"])
            if self.episode_saved_only_var.get():
                self.episode_saved_only_var.set(False)

    def _on_episode_filter_change(self, *_args):
        if getattr(self, "_episode_search_timer", None):
            with contextlib.suppress(tk.TclError, ValueError):
                self.root.after_cancel(self._episode_search_timer)
        self._episode_search_timer = self.root.after(EPISODE_FILTER_DEBOUNCE_MS, self._apply_episode_filter)

    def _apply_episode_filter(self):
        if self.displayed_program:
            self._render_episode_rows(self.displayed_program, self.displayed_episodes, clear_selection=False)

    def _clear_episode_search(self, _event=None):
        self.episode_search_var.set("")
        # set("") の trace でスケジュールされたタイマーを確実にキャンセルして二重描画を防止 (2-3)
        if getattr(self, "_episode_search_timer", None):
            with contextlib.suppress(tk.TclError, ValueError):
                self.root.after_cancel(self._episode_search_timer)
            self._episode_search_timer = None
        self._apply_episode_filter()
        if hasattr(self, "episode_search_entry"):
            self.episode_search_entry.focus_set()
        return "break"

    def _select_unsaved_episodes(self, _event=None):
        """表示中のエピソードのうち未保存の回だけをすべて選択する。"""
        if self.displayed_program is None:
            return "break"
        if not self.displayed_episode_map:
            self.status_var.set("選択できるエピソードがありません。")
            return "break"
        unsaved_ids = [
            item_id
            for item_id, episode in self.displayed_episode_map.items()
            if _episode_key(episode) not in self.displayed_saved_keys
        ]
        if unsaved_ids:
            self.episode_tree.selection_set(unsaved_ids)
            self.episode_tree.focus(unsaved_ids[0])
            self.episode_tree.see(unsaved_ids[0])
            self.status_var.set(f"未保存のエピソード {len(unsaved_ids)} 件を選択しました。")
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
        saved_keys = self.displayed_saved_keys
        filtered = filter_episodes(
            episodes,
            search_text=self.episode_search_var.get(),
            saved_only=self.episode_saved_only_var.get() and self.displayed_program is not None,
            saved_keys=saved_keys,
        )
        return sort_episodes(filtered, self.episode_sort_state, saved_keys)

    def _toggle_episode_sort(self, col: str):
        self.episode_sort_state = toggle_sort_state(self.episode_sort_state, col)
        self._update_episode_tree_headings()
        if self.displayed_program:
            self._render_episode_rows(self.displayed_program, self.displayed_episodes, clear_selection=False)

    def _update_episode_tree_headings(self):
        self.episode_view.update_headings(self.episode_sort_state)

    def _update_episode_selection_summary(self):
        self.episode_view.update_selection_summary()

    def _on_episode_selection_change(self, _event=None):
        self.selected_episode_keys = self._selected_episode_keys()
        self._update_episode_selection_summary()
        self._sync_selected_tree_cell(self.episode_tree)

    def _selected_episode_keys(self) -> tuple[str, ...]:
        keys: list[str] = []
        for item_id in self.episode_tree.selection():
            episode = self.displayed_episode_map.get(item_id)
            if episode is not None:
                keys.append(_episode_key(episode))
        return tuple(keys)

    def _set_selected_tree_cell(self, tree: ttk.Treeview, column_id: str, value: str):
        try:
            column_index = int(column_id[1:]) - 1
        except ValueError:
            return

        columns = tree["columns"]
        if column_index < 0 or column_index >= len(columns):
            return

        # ←→ キーで列を動かすときの起点にする (アクセシビリティレビュー C1)
        self.selected_tree_cell = (str(tree), column_index)
        heading = tree.heading(columns[column_index], "text") or columns[column_index]
        meta = f"{self._tree_label(tree)} / {heading}"
        self._update_selected_cell_ui(meta, value)
        if hasattr(self, "selected_cell_entry"):
            self.selected_cell_entry.xview_moveto(0)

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

        self._set_selected_tree_cell(self.episode_tree, column_id, value)
        return None

    def _show_episodes(self, program: Program, episodes: list[Episode], message: str):
        if self._program_key(self.displayed_program) != self._program_key(program):
            self.selected_episode_keys = ()
            # 前の番組の保存状態を使わない
            self._reset_saved_keys()
        self.displayed_program = program
        self.displayed_episodes = list(episodes)
        self.episode_title_var.set(f"エピソード一覧: {program.display_title or program.title}")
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
            self._show_tooltip(event, "クリック: 再生 | 右クリック / Shift+F10: メニュー")
        else:
            self.episode_tree.config(cursor="")
            self._hide_tooltip()

    def _on_episode_tree_leave(self, _event):
        """マウスが tree を離れたら cursor と tooltip をリセット。"""
        self.episode_tree.config(cursor="")
        self._hide_tooltip()

    def _bind_tooltip(self, widget, text: str):
        widget.bind("<Enter>", lambda event: self._show_tooltip(event, text), add="+")
        widget.bind("<Motion>", self._move_tooltip, add="+")
        widget.bind("<Leave>", lambda _event: self._hide_tooltip(), add="+")
        widget.bind("<ButtonPress>", lambda _event: self._hide_tooltip(), add="+")
        # キーボードでも見られるよう、フォーカス時にも出す。読み上げでは説明として読ませる (アクセシビリティレビュー C2)
        widget.bind("<FocusIn>", lambda _event: self._show_tooltip_below(widget, text), add="+")
        widget.bind("<FocusOut>", lambda _event: self._hide_tooltip(), add="+")
        set_accessible_description(widget, text)

    def _show_tooltip_below(self, widget, text: str):
        """フォーカスを受けたウィジェットの左下にツールチップを出す。"""
        position = SimpleNamespace(x_root=widget.winfo_rootx(), y_root=widget.winfo_rooty() + widget.winfo_height())
        self._show_tooltip(position, text)

    def _show_tooltip(self, event, text: str):
        # マウスが動くたびに作り直さないよう、同じ文言なら位置だけ動かす (G12)
        if (
            self.tooltip_window is not None
            and self.tooltip_window.winfo_exists()
            and self.tooltip_label is not None
            and self.tooltip_label.cget("text") == text
        ):
            self._move_tooltip(event)
            return
        self._hide_tooltip()
        tooltip = tk.Toplevel(self.root)
        tooltip.wm_overrideredirect(True)

        # 背景色をパレットから取得
        p = self._palette
        label = tk.Label(
            tooltip,
            text=text,
            background=p.get("accent_soft", "#FFF4E6"),
            foreground=p.get("text", "#000000"),
            relief="solid",
            borderwidth=1,
            padx=8,
            pady=4,
            font=getattr(self, "_ui_small", ("sans-serif", 10))
        )
        label.pack()
        self.tooltip_window = tooltip
        self.tooltip_label = label
        self._move_tooltip(event)

    def _move_tooltip(self, event):
        if not hasattr(self, "tooltip_window") or self.tooltip_window is None or not self.tooltip_window.winfo_exists():
            return
        x = event.x_root + TOOLTIP_OFFSET_X
        y = event.y_root + TOOLTIP_OFFSET_Y
        self.tooltip_window.geometry(f"+{x}+{y}")

    def _hide_tooltip(self):
        if hasattr(self, "tooltip_window") and self.tooltip_window is not None and self.tooltip_window.winfo_exists():
            self.tooltip_window.destroy()
        self.tooltip_window = None
        self.tooltip_label = None

    def _focus_episode_search(self, _event=None):
        if hasattr(self, "episode_search_entry"):
            self.episode_search_entry.focus_set()
        return "break"

    def _copy_selected_cell_to_clipboard(self, _event=None):
        val = self.selected_cell_value_var.get()
        if val:
            self.root.clipboard_clear()
            self.root.clipboard_append(val)
            self.status_var.set(f"コピーしました: {val[:20]}...")

    def _update_selected_cell_ui(self, meta: str, value: str):
        self.selected_cell_meta_var.set(meta)
        self.selected_cell_value_var.set(value)
        if hasattr(self, "copy_cell_button"):
            self.copy_cell_button.state(["!disabled"])
        if hasattr(self, "selected_cell_area"):
            # セルをクリックしたときだけ選択セル欄を表示する (L2)
            self.selected_cell_area.grid()

    def _hide_selected_cell_area(self):
        """選択セル欄を空にして隠す (L2)。"""
        self.selected_tree_cell = None
        self.selected_cell_meta_var.set("")
        self.selected_cell_value_var.set("")
        self.copy_cell_button.state(["disabled"])
        self.selected_cell_area.grid_remove()

    def _cached_episodes_for(self, program: Program) -> list[Episode] | None:
        """指定した番組のキャッシュされたエピソードを返す。"""
        return self.data_manager.get_cached_episodes(program, ttl_seconds=CACHE_TTL_INFINITE)
