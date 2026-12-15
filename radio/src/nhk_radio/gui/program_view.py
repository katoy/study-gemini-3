"""Program list widgets and their local event bindings."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..text import _format_program_broadcast
from ..types import Program
from .accessibility import column_width_scale, set_accessible_name
from .toolkit import tk, ttk

# タイトル列の初期幅 (px)。残り幅は stretch で埋まる。最小幅でも列の合計が一覧幅 (約 370px) に収まる値にする (L4)
PROGRAM_TITLE_COLUMN_WIDTH = 130
# 固定幅の列と、既定の文字サイズでの幅 (px)。文字サイズに比例して広げる
# date は「2026-12-15(火) 06:00」(既定の文字で約 165px) が収まる幅
PROGRAM_FIXED_COLUMN_WIDTHS = {"no": 60, "date": 180}
# 日時の列の見出し。値は最新回の放送日時 (回一覧の「放送日時」と同じ形式)
PROGRAM_DATE_HEADING = "放送日時"

_INSERT_CHUNK = 50


@dataclass(frozen=True)
class ProgramListCallbacks:
    """番組一覧のビューから呼ぶ処理。ボタンからは引数なし、キーやマウスからはイベントを渡して呼ぶ。"""

    open_ondemand_site: Callable[..., Any]
    refresh_program_list: Callable[..., Any]
    bind_tooltip: Callable[[Any, str], None]
    on_genre_change: Callable[..., Any]
    clear_search: Callable[..., Any]
    focus_tree_from_search: Callable[..., Any]
    commit_search: Callable[..., Any]
    on_search_focus_in: Callable[..., Any]
    on_search_focus_out: Callable[..., Any]
    toggle_sort: Callable[[str], Any]
    on_select: Callable[..., Any]
    on_tree_click: Callable[[Any], Any]
    on_double_click: Callable[[Any], Any]
    start_fetch: Callable[..., Any]
    copy_selected_cell: Callable[..., Any]
    move_selected_cell: Callable[[Any, int], Any]


class ProgramListView:
    def __init__(
        self,
        root: tk.Tk,
        parent: ttk.Panedwindow,
        callbacks: ProgramListCallbacks,
        search_var: tk.StringVar,
        genre_var: tk.StringVar,
        summary_var: tk.StringVar,
        search_history: list[str],
        genre_values: Callable[[], list[str]],
    ) -> None:
        self.root = root
        self.summary_var = summary_var
        self.programs_by_item: dict[str, Program] = {}
        self.generation = 0
        sidebar = ttk.Frame(parent, style="Sidebar.TFrame", padding=16, width=430)
        sidebar.columnconfigure(0, weight=1)
        sidebar.rowconfigure(2, weight=1)

        header = ttk.Frame(sidebar, style="SidebarInner.TFrame")
        header.grid(row=0, column=0, sticky="ew")
        header.columnconfigure(0, weight=1)
        ttk.Label(header, text="番組一覧", style="CardTitleAlt.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        self.refresh_programs_button = ttk.Button(
            header,
            text="↻ 更新",
            command=callbacks.refresh_program_list,
            style="Quiet.TButton",
        )
        self.refresh_programs_button.grid(row=0, column=1, sticky="e", padx=(0, 6))
        set_accessible_name(self.refresh_programs_button, "番組一覧を更新")
        callbacks.bind_tooltip(
            self.refresh_programs_button, "番組一覧キャッシュを破棄して再取得"
        )
        self.ondemand_link_button = ttk.Button(
            header,
            text="らじる★らじる",
            command=callbacks.open_ondemand_site,
            style="RajiruLink.TButton",
            cursor="hand2",
        )
        self.ondemand_link_button.grid(row=0, column=2, sticky="e")
        callbacks.bind_tooltip(self.ondemand_link_button, "聞き逃し検索の公式サイト")

        search = ttk.Frame(sidebar, style="SidebarInner.TFrame")
        search.grid(row=1, column=0, sticky="ew", pady=(4, 12))
        search.columnconfigure(0, weight=0)
        search.columnconfigure(1, weight=1)
        search.columnconfigure(2, weight=0)
        # 何を入れる欄か分かるよう、入力欄の左に見えるラベルを置く (アクセシビリティレビュー B3)
        ttk.Label(search, text="ジャンル", style="CardMetaAlt.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8), pady=(0, 10)
        )
        self.genre_combo = ttk.Combobox(
            search, textvariable=genre_var, values=genre_values(), state="readonly"
        )
        self.genre_combo.grid(row=0, column=1, columnspan=2, sticky="ew", pady=(0, 10))
        self.genre_combo.bind("<<ComboboxSelected>>", callbacks.on_genre_change)
        set_accessible_name(self.genre_combo, "ジャンル")
        ttk.Label(search, text="番組検索", style="CardMetaAlt.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8)
        )
        self.search_entry = ttk.Combobox(
            search, textvariable=search_var, values=search_history
        )
        self.search_entry.grid(row=1, column=1, sticky="ew")
        set_accessible_name(self.search_entry, "番組を検索")
        search_bindings: tuple[tuple[str, Callable[..., Any]], ...] = (
            ("<Escape>", callbacks.clear_search),
            ("<Down>", callbacks.focus_tree_from_search),
            ("<Return>", callbacks.commit_search),
            ("<<ComboboxSelected>>", callbacks.commit_search),
            ("<FocusIn>", callbacks.on_search_focus_in),
            ("<FocusOut>", callbacks.on_search_focus_out),
        )
        for sequence, callback in search_bindings:
            self.search_entry.bind(sequence, callback)
        self.clear_search_button = ttk.Button(
            search, text="クリア", command=callbacks.clear_search, style="Quiet.TButton"
        )
        self.clear_search_button.grid(row=1, column=2, padx=(6, 0))
        ttk.Label(search, textvariable=summary_var, style="CardMetaAlt.TLabel").grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(8, 0)
        )

        self.tree = ttk.Treeview(
            sidebar,
            columns=("no", "date", "title"),
            show="headings",
            selectmode="browse",
        )
        for column, text, anchor in (
            ("no", "No.", "e"),
            ("date", PROGRAM_DATE_HEADING, "w"),
            ("title", "番組", "w"),
        ):
            self.tree.heading(
                column,
                text=text,
                anchor=anchor,
                command=lambda col=column: callbacks.toggle_sort(col),
            )
        self.tree.column(
            "no", width=PROGRAM_FIXED_COLUMN_WIDTHS["no"], anchor="e", stretch=False
        )
        self.tree.column(
            "date", width=PROGRAM_FIXED_COLUMN_WIDTHS["date"], anchor="w", stretch=False
        )
        # 最小ウィンドウ幅でも列合計が一覧幅に収まるよう、伸縮するタイトル列の初期幅は小さくする (L4)
        self.tree.column("title", width=PROGRAM_TITLE_COLUMN_WIDTH, anchor="w")
        scrollbar = ttk.Scrollbar(sidebar, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        self.tree.grid(row=2, column=0, sticky="nsew")
        set_accessible_name(self.tree, "番組一覧")
        scrollbar.grid(row=2, column=1, sticky="ns")
        parent.add(sidebar, weight=11)

        tree_bindings: tuple[tuple[str, Callable[..., Any]], ...] = (
            ("<<TreeviewSelect>>", callbacks.on_select),
            ("<ButtonRelease-1>", callbacks.on_tree_click),
            ("<Double-1>", callbacks.on_double_click),
            ("<Return>", callbacks.start_fetch),
            ("<Control-c>", callbacks.copy_selected_cell),
            ("<Command-c>", callbacks.copy_selected_cell),
        )
        for sequence, callback in tree_bindings:
            self.tree.bind(sequence, callback)
        # ←→ で選択セルの列を動かす。セル単位のコピーをキーボードでもできるようにする (アクセシビリティレビュー C1)
        self.tree.bind(
            "<Left>", lambda _event: callbacks.move_selected_cell(self.tree, -1)
        )
        self.tree.bind(
            "<Right>", lambda _event: callbacks.move_selected_cell(self.tree, 1)
        )
        self.frame = sidebar

    def set_genres(self, values: list[str]) -> None:
        options = tuple(values)
        if tuple(self.genre_combo.cget("values")) != options:
            self.genre_combo.configure(values=options)

    def set_search_history(self, history: list[str]) -> None:
        self.search_entry.configure(values=list(history))

    def scale_columns(self, font_size_pt: int) -> None:
        """文字サイズに合わせて固定幅の列を広げ、大きな文字でも切れないようにする (アクセシビリティレビュー B4)。"""
        scale = column_width_scale(font_size_pt)
        for column, width in PROGRAM_FIXED_COLUMN_WIDTHS.items():
            self.tree.column(column, width=round(width * scale))

    def update_headings(self, sort_state: tuple[str, bool]) -> None:
        for column, base in (
            ("no", "No."),
            ("date", PROGRAM_DATE_HEADING),
            ("title", "番組"),
        ):
            label = base
            if sort_state[0] == column:
                label += " ▲" if sort_state[1] else " ▼"
            self.tree.heading(column, text=label)

    def render(
        self,
        programs: list[Program],
        total_count: int,
        current_key: str | None,
        order_map: dict[str | None, int],
        key_for: Callable[[Program | None], str | None],
        on_selected: Callable[[str | None], None],
        is_favorite: Callable[[Program], bool] | None = None,
    ) -> None:
        self.programs_by_item.clear()
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)
        self.generation += 1
        generation = self.generation

        def finalize(selected_item_id: str) -> None:
            if self.generation != generation:
                return
            if not selected_item_id and programs:
                selected_item_id = "program-0"
            if selected_item_id:
                self.tree.selection_set(selected_item_id)
                self.tree.see(selected_item_id)
            on_selected(key_for(self.programs_by_item.get(selected_item_id)))
            self.summary_var.set(
                f"{len(programs)} / {total_count} 番組"
                + (" (検索中)" if len(programs) < total_count else "")
            )

        def insert_chunk(start: int, selected_so_far: str) -> None:
            if self.generation != generation:
                return
            chunk = programs[start: start + _INSERT_CHUNK]
            selected = selected_so_far
            for index, program in enumerate(chunk, start):
                item_id = f"program-{index}"
                display_title = program.display_title or program.title
                if is_favorite is not None and is_favorite(program):
                    display_title = f"★ {display_title}"
                self.tree.insert(
                    "",
                    "end",
                    iid=item_id,
                    values=(
                        order_map.get(key_for(program), index + 1),
                        _format_program_broadcast(program),
                        display_title,
                    ),
                )
                self.programs_by_item[item_id] = program
                if current_key is not None and key_for(program) == current_key:
                    selected = item_id
            next_start = start + _INSERT_CHUNK
            if next_start < len(programs):
                self.root.after(0, lambda s=selected: insert_chunk(next_start, s))
            else:
                finalize(selected)

        if programs:
            insert_chunk(0, "")
        else:
            finalize("")
