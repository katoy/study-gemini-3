"""Episode detail widgets and local interactions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..downloads import episode_key as _episode_key
from ..types import Episode
from .accessibility import (
    announce_table_update,
    column_width_scale,
    set_accessible_description,
    set_accessible_name,
)
from .toolkit import tk, ttk

# タイトル列の初期幅 (px)。残り幅は stretch で埋まる
EPISODE_TITLE_COLUMN_WIDTH = 160
# 固定幅の列と、既定の文字サイズでの幅 (px)。文字サイズに比例して広げる
EPISODE_FIXED_COLUMN_WIDTHS = {"saved": 60, "date": 190, "duration": 100}
# 保存済みの回の「保存」列に出す文字。記号 (☑) だけでは読み上げで意味が伝わらないため文字にする (アクセシビリティレビュー C3)
SAVED_CELL_TEXT = "保存済"


def context_menu_buttons(windowing_system: str) -> tuple[str, ...]:
    """右クリックメニューを開くマウスボタンのイベント名を返す。

    macOS (aqua) では右ボタンが Button-2 になる場合があるため両方を使う。
    Linux (x11) と Windows (win32) では Button-2 は中ボタンなので使わない (G12)。

    Args:
        windowing_system: `tk windowingsystem` の値 (aqua / x11 / win32)。

    Returns:
        bind に渡すイベント名のタプル。
    """
    if windowing_system == "aqua":
        return ("<Button-2>", "<Button-3>")
    return ("<Button-3>",)


def keyboard_menu_sequences(windowing_system: str) -> tuple[str, ...]:
    """キーボードで右クリックメニューを開くキーのイベント名を返す (アクセシビリティレビュー A1)。

    Shift+F10 はどの OS でも使う。メニューキーの名前は Windows (win32) では App、Linux (x11) では Menu。
    x11 の Tk は App を知らず bind が失敗するので、OS ごとに選ぶ。macOS (aqua) のキーボードにメニューキーは無い。

    Args:
        windowing_system: `tk windowingsystem` の値 (aqua / x11 / win32)。

    Returns:
        bind に渡すイベント名のタプル。
    """
    if windowing_system == "win32":
        return ("<Shift-F10>", "<Key-App>")
    if windowing_system == "x11":
        return ("<Shift-F10>", "<Key-Menu>")
    return ("<Shift-F10>",)


@dataclass(frozen=True)
class EpisodeCallbacks:
    """エピソード一覧のビューから呼ぶ処理。ボタンからは引数なし、キーやマウスからはイベントを渡して呼ぶ。"""

    start_fetch: Callable[..., Any]
    start_download: Callable[..., Any]
    toggle_favorite: Callable[..., Any]
    open_program_folder: Callable[..., Any]
    select_unsaved: Callable[..., Any]
    clear_search: Callable[..., Any]
    hide_error_banner: Callable[[], Any]
    toggle_sort: Callable[[str], Any]
    on_tree_click: Callable[[Any], Any]
    on_tree_motion: Callable[[Any], Any]
    on_tree_leave: Callable[[Any], Any]
    on_selection_change: Callable[..., Any]
    copy_selected_cell: Callable[..., Any]
    on_right_click: Callable[[Any], Any]
    on_menu_key: Callable[..., Any]
    move_selected_cell: Callable[[Any, int], Any]


class EpisodeDetailView:
    def __init__(
        self,
        parent: ttk.Panedwindow,
        callbacks: EpisodeCallbacks,
        *,
        title_var: tk.StringVar,
        meta_var: tk.StringVar,
        stats_var: tk.StringVar,
        fetch_var: tk.StringVar,
        message_var: tk.StringVar,
        search_var: tk.StringVar,
        saved_only_var: tk.BooleanVar,
        filter_summary_var: tk.StringVar,
        selection_summary_var: tk.StringVar,
        favorite_var: tk.StringVar | None = None,
    ) -> None:
        self.filter_summary_var = filter_summary_var
        self.selection_summary_var = selection_summary_var
        detail = ttk.Frame(
            parent, style="Card.TFrame", padding=18, width=860, height=300
        )
        detail.columnconfigure(0, weight=1)
        detail.rowconfigure(3, weight=1)

        resolved_favorite_var = favorite_var or tk.StringVar(
            master=detail, value="☆ お気に入り"
        )

        hero = ttk.Frame(detail, style="Hero.TFrame", padding=16)
        hero.grid(row=0, column=0, sticky="ew")
        hero.columnconfigure(0, weight=1)
        ttk.Label(hero, textvariable=title_var, style="HeroTitle.TLabel").grid(
            row=0, column=0, sticky="w"
        )
        ttk.Label(hero, textvariable=meta_var, style="HeroMeta.TLabel").grid(
            row=1, column=0, sticky="w", pady=(8, 0)
        )
        ttk.Label(hero, textvariable=stats_var, style="HeroStats.TLabel").grid(
            row=2, column=0, sticky="w", pady=(10, 0)
        )
        hero_actions = ttk.Frame(hero, style="HeroInner.TFrame")
        hero_actions.grid(row=0, column=1, rowspan=3, sticky="ne", padx=(18, 0))
        self.favorite_button = ttk.Button(
            hero_actions,
            textvariable=resolved_favorite_var,
            command=callbacks.toggle_favorite,
            style="Quiet.TButton",
        )
        self.favorite_button.grid(row=0, column=0, sticky="e", padx=(0, 6))
        self.open_folder_button = ttk.Button(
            hero_actions,
            text="保存先を開く",
            command=callbacks.open_program_folder,
            style="Quiet.TButton",
        )
        self.open_folder_button.grid(row=0, column=1, sticky="e", padx=(0, 6))
        self.fetch_button = ttk.Button(
            hero_actions,
            textvariable=fetch_var,
            command=callbacks.start_fetch,
            style="Quiet.TButton",
        )
        self.fetch_button.grid(row=0, column=2, sticky="e")
        self.download_button = ttk.Button(
            hero_actions,
            text="選択エピソードをダウンロード",
            command=callbacks.start_download,
            style="Accent.TButton",
        )
        self.download_button.grid(
            row=1, column=0, columnspan=3, sticky="e", pady=(8, 0)
        )

        self.episode_title_var = tk.StringVar(value="エピソード一覧")
        section = ttk.Frame(detail, style="CardInner.TFrame")
        section.grid(row=1, column=0, sticky="ew", pady=(16, 10))
        section.columnconfigure(0, weight=1)
        ttk.Label(
            section, textvariable=self.episode_title_var, style="CardTitle.TLabel"
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(section, textvariable=message_var, style="CardMeta.TLabel").grid(
            row=0, column=1, sticky="e"
        )
        tools = ttk.Frame(section, style="CardInner.TFrame")
        tools.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        tools.columnconfigure(1, weight=1)
        ttk.Label(tools, text="絞り込み", style="CardMeta.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8)
        )
        self.search_entry = ttk.Entry(tools, textvariable=search_var)
        self.search_entry.grid(row=0, column=1, sticky="ew")
        set_accessible_name(self.search_entry, "エピソードを絞り込み")
        self.search_entry.bind("<Escape>", callbacks.clear_search)
        ttk.Button(
            tools, text="クリア", command=callbacks.clear_search, style="Quiet.TButton"
        ).grid(row=0, column=2, padx=(8, 0))
        self.saved_only_check = ttk.Checkbutton(
            tools,
            text="保存済みのみ",
            variable=saved_only_var,
            style="Filter.TCheckbutton",
        )
        self.saved_only_check.grid(row=0, column=3, padx=(12, 0))
        self.select_unsaved_button = ttk.Button(
            tools,
            text="未保存を選択",
            command=callbacks.select_unsaved,
            style="Quiet.TButton",
        )
        self.select_unsaved_button.grid(row=0, column=4, padx=(8, 0))
        filter_summary = ttk.Frame(section, style="CardInner.TFrame")
        filter_summary.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        filter_summary.columnconfigure(0, weight=1)
        ttk.Label(
            filter_summary, textvariable=filter_summary_var, style="CardMeta.TLabel"
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            filter_summary, textvariable=selection_summary_var, style="CardMeta.TLabel"
        ).grid(row=0, column=1, sticky="e")

        self.error_banner_frame = ttk.Frame(detail, style="ErrorBanner.TFrame")
        self.error_banner_frame.grid(row=2, column=0, sticky="ew", pady=(16, 8))
        self.error_banner_frame.columnconfigure(0, weight=1)
        self.error_banner_label = ttk.Label(
            self.error_banner_frame, text="", style="ErrorBanner.TLabel"
        )
        self.error_banner_label.grid(row=0, column=0, sticky="w", padx=(10, 8), pady=6)
        self.error_retry_button = ttk.Button(
            self.error_banner_frame,
            text="↺ 再試行",
            style="Quiet.TButton",
            command=callbacks.start_fetch,
        )
        self.error_retry_button.grid(row=0, column=1, padx=(0, 4), pady=4)
        set_accessible_name(self.error_retry_button, "一覧の取得を再試行")
        close_error_button = ttk.Button(
            self.error_banner_frame,
            text="✕",
            style="Quiet.TButton",
            command=callbacks.hide_error_banner,
        )
        close_error_button.grid(row=0, column=2, padx=(0, 8), pady=4)
        set_accessible_name(close_error_button, "エラー表示を閉じる")
        self.error_banner_frame.grid_remove()

        self.tree = ttk.Treeview(
            detail,
            columns=("saved", "date", "duration", "title"),
            show="headings",
            selectmode="extended",
        )
        for column, text, anchor in (
            ("saved", "保存", "center"),
            ("date", "放送日時", "w"),
            ("duration", "長さ", "e"),
            ("title", "タイトル", "w"),
        ):
            self.tree.heading(
                column,
                text=text,
                anchor=anchor,
                command=lambda col=column: callbacks.toggle_sort(col),
            )
        self.tree.column(
            "saved",
            width=EPISODE_FIXED_COLUMN_WIDTHS["saved"],
            anchor="center",
            stretch=False,
        )
        self.tree.column(
            "date", width=EPISODE_FIXED_COLUMN_WIDTHS["date"], anchor="w", stretch=False
        )
        self.tree.column(
            "duration",
            width=EPISODE_FIXED_COLUMN_WIDTHS["duration"],
            anchor="e",
            stretch=False,
        )
        # 最小ウィンドウ幅でも列合計が一覧幅に収まるよう、伸縮するタイトル列の初期幅は小さくする (L4)
        self.tree.column("title", width=EPISODE_TITLE_COLUMN_WIDTH, anchor="w")
        self.scrollbar = ttk.Scrollbar(
            detail, orient="vertical", command=self._on_scroll
        )
        self.tree.configure(yscrollcommand=self._on_yscroll)
        self.tree.grid(row=3, column=0, sticky="nsew", pady=(8, 0))
        set_accessible_name(self.tree, "エピソード一覧")
        self.scrollbar.grid(row=3, column=1, sticky="ns", pady=(8, 0))
        parent.add(detail, weight=1)
        self.frame = detail
        self.episodes_by_item: dict[str, Episode] = {}

        for sequence, callback in (
            ("<ButtonRelease-1>", callbacks.on_tree_click),
            ("<Motion>", callbacks.on_tree_motion),
            ("<Leave>", callbacks.on_tree_leave),
            ("<Double-1>", callbacks.start_download),
            ("<Return>", callbacks.start_download),
            ("<<TreeviewSelect>>", callbacks.on_selection_change),
            ("<Control-c>", callbacks.copy_selected_cell),
            ("<Command-c>", callbacks.copy_selected_cell),
        ):
            self.tree.bind(sequence, callback)
        windowing_system = str(self.tree.tk.call("tk", "windowingsystem"))
        for sequence in context_menu_buttons(windowing_system):
            self.tree.bind(sequence, callbacks.on_right_click)
        for sequence in keyboard_menu_sequences(windowing_system):
            self.tree.bind(sequence, callbacks.on_menu_key)
        # ←→ で選択セルの列を動かす。セル単位のコピーをキーボードでもできるようにする (アクセシビリティレビュー C1)
        self.tree.bind(
            "<Left>", lambda _event: callbacks.move_selected_cell(self.tree, -1)
        )
        self.tree.bind(
            "<Right>", lambda _event: callbacks.move_selected_cell(self.tree, 1)
        )

    def clear(self) -> None:
        """一覧を空にして、番組未表示の状態に戻す。"""
        self.episodes_by_item.clear()
        self.tree.delete(*self.tree.get_children())
        self.episode_title_var.set("エピソード一覧")
        self.download_button.state(["disabled"])
        self.update_filter_summary(0, 0)
        self.update_selection_summary()

    def show_error(self, message: str) -> None:
        self.error_banner_label.config(text=message)
        self.error_banner_frame.grid()
        # 表示が変わるだけでは読み上げられないため、再試行ボタンへフォーカスを移してエラー文を説明として読ませる (B5)
        set_accessible_description(self.error_retry_button, message)
        self.error_retry_button.focus_set()

    def hide_error(self) -> None:
        self.error_banner_frame.grid_remove()

    def _on_scroll(self, *args) -> None:
        self.tree.yview(*args)

    def _on_yscroll(self, *args) -> None:
        self.scrollbar.set(*args)

    def render_rows(
        self,
        episodes: list[Episode],
        *,
        total_count: int,
        clear_selection: bool,
        preserved_keys: tuple[str, ...],
    ) -> tuple[list[tuple[str, Episode]], tuple[str, ...]]:
        self.episodes_by_item.clear()
        for item_id in self.tree.get_children():
            self.tree.delete(item_id)

        to_check: list[tuple[str, Episode]] = []
        for index, episode in enumerate(episodes):
            item_id = f"episode-{index}"
            self.episodes_by_item[item_id] = episode
            date_time = episode.display_date or "----"
            if episode.broadcast_time:
                date_time = f"{date_time} {episode.broadcast_time}"
            self.tree.insert(
                "",
                "end",
                iid=item_id,
                values=(
                    "",
                    date_time,
                    episode.duration_str or "----",
                    # 全行同じ値になるジャンル表記は付けない (L1)
                    episode.display_title or episode.title,
                ),
            )
            to_check.append((item_id, episode))

        selected_keys: tuple[str, ...] = ()
        if episodes:
            if clear_selection:
                self.tree.selection_remove(self.tree.selection())
                self.tree.focus("")
            else:
                selected_ids = [
                    item_id
                    for item_id, episode in self.episodes_by_item.items()
                    if _episode_key(episode) in preserved_keys
                ]
                if selected_ids:
                    self.tree.selection_set(selected_ids)
                    self.tree.focus(selected_ids[0])
                    self.tree.see(selected_ids[0])
                    selected_keys = tuple(
                        _episode_key(self.episodes_by_item[item_id])
                        for item_id in selected_ids
                    )
                else:
                    # 選択行が絞り込みで隠れた場合や初回表示では先頭行を自動選択せず、選択なしにする (H3, H4)
                    self.tree.selection_remove(self.tree.selection())
                    self.tree.focus("")
            self.download_button.state(["!disabled"])
        else:
            self.tree.selection_remove(self.tree.selection())
            self.tree.focus("")
            self.download_button.state(["disabled"])
        self.update_filter_summary(len(episodes), total_count)
        self.update_selection_summary()
        return to_check, selected_keys

    def set_saved(self, item_id: str, saved: bool) -> None:
        if not self.tree.exists(item_id):
            return
        values = self.tree.item(item_id, "values")
        if not values:
            return
        updated = list(values)
        updated[0] = SAVED_CELL_TEXT if saved else ""
        self.tree.item(item_id, values=tuple(updated))

    def scale_columns(self, font_size_pt: int) -> None:
        """文字サイズに合わせて固定幅の列を広げ、大きな文字でも切れないようにする (アクセシビリティレビュー B4)。"""
        scale = column_width_scale(font_size_pt)
        for column, width in EPISODE_FIXED_COLUMN_WIDTHS.items():
            self.tree.column(column, width=round(width * scale))

    def update_headings(self, sort_state: tuple[str, bool]) -> None:
        for column, base in (
            ("saved", "保存"),
            ("date", "放送日時"),
            ("duration", "長さ"),
            ("title", "タイトル"),
        ):
            label = base
            if sort_state[0] == column:
                label += " ▲" if sort_state[1] else " ▼"
            self.tree.heading(column, text=label)

    def update_filter_summary(self, count: int, total: int) -> None:
        self.filter_summary_var.set(f"表示 {count} / 全 {total} 件")
        # スクリーンリーダーに表更新を通知 (優先度 2 の改修)
        announce_table_update(
            self.tree.winfo_toplevel(), total, count, len(self.tree.selection())
        )

    def update_selection_summary(self) -> None:
        self.selection_summary_var.set(f"選択 {len(self.tree.selection())} 件")
