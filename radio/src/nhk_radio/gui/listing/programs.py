"""GUI programs Mixin — 番組ツリーの検索・フィルタ・ソート。"""

import logging
import tkinter as tk
import webbrowser  # noqa: F401
from contextlib import suppress
from typing import TYPE_CHECKING
from urllib.parse import urlparse

from ...config import SEARCH_HISTORY_LIMIT
from ...constants import GENRE_LABELS, NHK_GENRES
from ...text import (
    _program_genre_labels,
    _program_genre_text,
    _sortable_day_value,
)
from ...types import Program

if TYPE_CHECKING:
    from ..protocols import GuiBrowserProtocol

logger = logging.getLogger(__name__)

FAVORITE_GENRE_LABEL = "★ お気に入り"


class GuiProgramsMixin:
    """Logic for program listing, filtering, and selection."""

    if TYPE_CHECKING:
        # 型チェック時に self の型をアノテート
        self: "GuiBrowserProtocol"

    def _is_favorite_program(self, program: Program | None) -> bool:
        """指定番組がお気に入り登録されているか返す。"""
        key = self._program_key(program)
        return key is not None and key in getattr(self, "favorite_programs", ())

    def _refresh_favorite_button_label(self) -> None:
        """選択中/表示中番組に合わせてお気に入りボタンの表示を更新する。"""
        if not hasattr(self, "favorite_button_var"):
            return
        program = self._selected_program() or self.displayed_program
        is_fav = self._is_favorite_program(program)
        self.favorite_button_var.set("★ お気に入り済み" if is_fav else "☆ お気に入り")
        if hasattr(self, "favorite_button"):
            if program is None:
                self.favorite_button.state(["disabled"])
            else:
                self.favorite_button.state(["!disabled"])

    def _toggle_favorite_selected(self, _event=None):
        """選択中または表示中の番組のお気に入り登録を切り替える。"""
        program = self._selected_program() or self.displayed_program
        key = self._program_key(program)
        if program is None or key is None:
            return "break"
        title = program.display_title or program.title
        favorites = list(getattr(self, "favorite_programs", []))
        if key in favorites:
            favorites = [item for item in favorites if item != key]
            self.status_var.set(f"「{title}」をお気に入りから外しました。")
        else:
            favorites.append(key)
            self.status_var.set(f"「{title}」をお気に入りに登録しました。")
        self.favorite_programs = favorites
        self._persist_favorite_programs()
        self._refresh_favorite_button_label()
        self._apply_program_filters()
        return "break"

    def _refresh_program_list(self, _event=None):
        """番組一覧キャッシュを破棄して最新の番組一覧を取得し直す。"""
        if self.loading:
            return "break"
        from ...cache import clear_program_cache

        clear_program_cache()
        self._start_fetch_programs(getattr(self, "genre", None))
        return "break"

    def _on_program_filter_change(self, *_args):
        if not hasattr(self, "program_tree"):
            return
        self._apply_program_filters()

    def _update_program_genre_filter_values(self):
        if hasattr(self, "program_view"):
            self.program_view.set_genres(self._program_genre_filter_values())

    def _apply_program_filters(self):
        needle = self._normalized_search_text(self.program_search_var.get())
        genre_filter = self.program_genre_filter_var.get()
        filtered = list(self.programs)
        if genre_filter == FAVORITE_GENRE_LABEL:
            filtered = [program for program in filtered if self._is_favorite_program(program)]
        elif genre_filter and genre_filter != "すべて":
            filtered = [
                program
                for program in filtered
                if genre_filter in _program_genre_labels(program)
            ]
        if needle:
            filtered = [program for program in filtered if needle in self._program_search_target(program)]
        self.filtered_programs = filtered
        self._update_program_search_history_values()
        self._update_program_genre_filter_values()
        self._populate_programs()

    def _populate_programs(self, preserve_selection: bool = True):
        self._update_program_genre_filter_values()
        current_key = None
        if preserve_selection:
            current_program = self._selected_program()
            current_key = self._program_key(current_program) if current_program is not None else self.selected_program_key
        programs = self._sorted_programs(self.filtered_programs)

        def _on_rendered(key: str | None) -> None:
            self.selected_program_key = key
            self._refresh_favorite_button_label()

        self.program_view.render(
            programs,
            len(self.programs),
            current_key,
            self.program_order_map,
            self._program_key,
            _on_rendered,
            is_favorite=self._is_favorite_program,
        )
        self._populate_generation = self.program_view.generation
        self._refresh_favorite_button_label()

    def _program_genre_filter_values(self) -> list[str]:
        seen_labels = list(
            dict.fromkeys(
                label
                for program in self.programs
                for label in _program_genre_labels(program)
                if label != "未分類"
            )
        )
        ordered = [GENRE_LABELS[g] for g in NHK_GENRES if GENRE_LABELS[g] in seen_labels]
        remaining = [label for label in seen_labels if label not in ordered]
        return ["すべて", FAVORITE_GENRE_LABEL, *ordered, *remaining, "未分類"]

    def _program_search_target(self, program: Program) -> str:
        text = (
            f"{program.title} {program.display_title} {program.corner_name or ''} "
            f"{' '.join(_program_genre_labels(program))}"
        )
        return self._normalized_search_text(text)

    def _update_program_search_history_values(self):
        if hasattr(self, "program_view"):
            self.program_view.set_search_history(self.program_search_history)

    def _remember_program_search(self, term: str):
        term = (term or "").strip()
        if not term:
            return

        history = list(self.program_search_history)
        normalized_term = self._normalized_search_text(term)

        # 重複除去 (大文字小文字無視)
        new_history = [term]
        seen = {normalized_term}
        for item in history:
            normalized = self._normalized_search_text(item)
            if normalized not in seen:
                new_history.append(item)
                seen.add(normalized)

        self.program_search_history = new_history[:SEARCH_HISTORY_LIMIT]
        self._update_program_search_history_values()
        self._persist_search_history()

    def _program_key(self, program: Program | None) -> str | None:
        if program is None:
            return None
        return f"{program.site_id}_{program.corner_id}"

    def _selected_program(self) -> Program | None:
        selection = self.program_tree.selection()
        if not selection:
            return None
        return self.program_tree_programs.get(selection[0])

    def _on_program_select(self, _event=None):
        program = self._selected_program()
        self._refresh_favorite_button_label()
        self._sync_selected_tree_cell(self.program_tree)
        if program:
            self.selected_program_key = self._program_key(program)
            self._refresh_fetch_button_label()
            # 表示中のエピソード一覧と同じ番組なら何もしない (再描画時の選択イベント対策)
            if self._program_key(self.displayed_program) == self.selected_program_key:
                return
            # 一覧を選択中の番組に揃え、別番組のエピソードを誤って DL しないようにする (H1)
            cached = self._cached_episodes_for(program)
            if cached:
                self._update_program_overview(program, cached, "キャッシュ表示")
                self._show_episodes(program, cached, message=f"キャッシュから {len(cached)} 件を表示中")
            else:
                self._update_program_overview(program, None, "一覧は未取得です")
                self._show_episodes(program, [], message="「一覧を取得」(F) でエピソードを取得してください")

    def _update_program_overview(
        self,
        program: Program | None,
        episodes = None,
        message: str = "",
    ):
        if program is None:
            self.program_overview_state = None
            self.selected_program_title_var.set("")
            self.selected_program_meta_var.set("左の番組一覧から選択すると、ここに番組の概要が表示されます。")
            self.selected_program_stats_var.set("")
            return

        self.selected_program_title_var.set(program.display_title or program.title)
        meta = f"{_program_genre_text(program)} / 更新 {program.display_date}"
        if program.corner_id:
            meta += f" / ID {program.site_id}{program.corner_id}"
        self.selected_program_meta_var.set(meta)

        self.program_overview_state = (program, episodes, message)
        self._refresh_program_overview_stats()

    def _refresh_program_overview_stats(self) -> None:
        """概要の件数表示を更新する。保存済みの件数はメモリ上のキャッシュから数える (G13)。"""
        state = self.program_overview_state
        if state is None:
            return
        program, episodes, message = state
        if episodes is None:
            self.selected_program_stats_var.set(message)
            return
        from ...downloads import episode_key as _episode_key

        if self.saved_keys_program_key == self._program_key(program):
            saved = str(sum(_episode_key(e) in self.displayed_saved_keys for e in episodes))
        else:
            # 判定が終わるまでは件数を出さない (結果が届いたら _apply_saved_keys が描き直す)
            saved = "確認中"
        stats = f"{len(episodes)} エピソード (保存済み {saved})"
        if message:
            stats += f" | {message}"
        self.selected_program_stats_var.set(stats)

    def _on_program_search_change(self, *_args):
        if getattr(self, "_search_timer", None):
            with suppress(tk.TclError, ValueError):
                self.root.after_cancel(self._search_timer)
        self._search_timer = self.root.after(250, self._apply_program_filters)

    def _clear_program_search(self, _event=None):
        self.program_search_var.set("")
        if getattr(self, "_search_timer", None):
            with suppress(tk.TclError, ValueError):
                self.root.after_cancel(self._search_timer)
            self._search_timer = None
        self._apply_program_filters()
        if hasattr(self, "program_search_entry"):
            self.program_search_entry.focus_set()
        return "break"

    def _focus_program_tree_from_search(self, _event=None):
        self.program_tree.focus_set()
        selection = self.program_tree.selection()
        if not selection:
            children = self.program_tree.get_children()
            if children:
                self.program_tree.selection_set(children[0])

    def _commit_program_search(self, _event=None):
        self._remember_program_search(self.program_search_var.get())
        self._apply_program_filters()

    def _on_program_search_history_selected(self, _event=None):
        self._remember_program_search(self.program_search_var.get())
        self._apply_program_filters()

    def _on_program_search_focus_in(self, _event=None):
        self._update_program_search_history_values()

    def _on_program_search_focus_out(self, _event=None):
        # 入力が空でない場合は履歴に追加を試みる
        val = self.program_search_var.get()
        if val:
            self._remember_program_search(val)

    def _sorted_programs(self, programs: list[Program]) -> list[Program]:
        col, reverse = self.program_sort_state
        if col == "no":
            return sorted(programs, key=lambda p: self.program_order_map.get(self._program_key(p), 0), reverse=reverse)
        if col == "date":
            return sorted(
                programs,
                key=lambda p: (_sortable_day_value(p.display_date or p.onair_date or ""), p.display_date or ""),
                reverse=reverse,
            )
        if col == "title":
            return sorted(programs, key=lambda p: p.display_title or p.title, reverse=reverse)
        return programs

    def _toggle_program_sort(self, col: str):
        current_col, current_reverse = self.program_sort_state
        if current_col == col:
            self.program_sort_state = (col, not current_reverse)
        else:
            self.program_sort_state = (col, False)
        self._update_program_tree_headings()
        self._populate_programs()

    def _update_program_tree_headings(self):
        self.program_view.update_headings(self.program_sort_state)

    def _on_program_tree_click(self, event):
        cell = self._tree_cell_from_event(self.program_tree, event)
        if cell:
            item_id, col, _value = cell
            # col は "#3" 形式の列 ID で返る (F1)
            if col == "#3":
                self._set_selected_tree_cell(self.program_tree, col, _value)

    def _on_program_double_click(self, event):
        if self.loading:
            return "break"

        item_id = self.program_tree.identify_row(event.y)
        if not item_id:
            return "break"

        self._select_program_item(item_id)
        self._on_program_select()
        self.root.after_idle(self._start_fetch_selected)
        return "break"

    def _select_program_item(self, item_id: str):
        self.program_tree.selection_set(item_id)
        self.program_tree.see(item_id)
        self.selected_program_key = self._program_key(self.program_tree_programs.get(item_id))

    def _focus_program_search(self, _event=None):
        help_popup = getattr(self, "help_popup", None)
        help_search_entry = getattr(self, "help_search_entry", None)
        if help_popup is not None and help_search_entry is not None:
            with suppress(tk.TclError):
                if help_popup.winfo_exists():
                    help_search_entry.focus_set()
                    with suppress(AttributeError, tk.TclError):
                        help_search_entry.selection_range(0, "end")
                    return "break"
        if hasattr(self, "program_search_entry"):
            self.program_search_entry.focus_set()
        return "break"

    def _open_nhk_program_page(self):
        """NHK 番組ページをブラウザで開く。"""
        if self.displayed_program is None:
            self.status_var.set("番組が選択されていません。")
            return

        from ...constants import NHK_DETAIL_TMPL

        program = self.displayed_program
        url = program.url or NHK_DETAIL_TMPL.format(
            site_id=program.site_id, corner_id=program.corner_id
        )
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or parsed.hostname != "www.nhk.or.jp":
            self.status_var.set("無効な番組 URL です。")
            return

        try:
            webbrowser.open(url)
            self.status_var.set(f"番組ページを開きました: {program.display_title or program.title}")
        except Exception as e:
            self.status_var.set(f"ブラウザを開く際にエラーが発生しました: {e}")
