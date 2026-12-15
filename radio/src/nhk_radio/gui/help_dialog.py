"""使い方説明書 (ヘルプ) のダイアログ。目次と本文の検索を扱う。"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from ..types import Program
from .accessibility import set_accessible_name
from .help_markdown import (
    HelpSection,
    apply_help_search_highlights,
    build_help_markdown,
    find_help_matches,
    render_help_markdown,
)
from .theme_manager import ThemeManager
from .toolkit import tk, ttk

# ヘルプダイアログの初期サイズと最小サイズ
HELP_DIALOG_SIZE = "980x680"
HELP_DIALOG_MIN_SIZE = (760, 520)


class HelpDialog:
    """ヘルプダイアログを開き、目次と検索の状態を持つ。

    ウィジェットと検索の状態は開いている間だけ持ち、閉じると初期状態に戻す。
    """

    popup: tk.Toplevel | None
    text: tk.Text | None
    markdown_content: str | None
    sections: list[HelpSection]
    toc_tree: ttk.Treeview | None
    toc_section_map: dict[str, str]
    search_var: tk.StringVar | None
    search_count_var: tk.StringVar | None
    search_entry: ttk.Entry | None
    search_matches: list[tuple[str, str]]
    search_index: int

    def __init__(
        self,
        root: tk.Tk,
        theme_manager: ThemeManager,
        programs: Callable[[], list[Program]],
        on_escape: Callable[[Any], str | None],
    ) -> None:
        """ダイアログを閉じた状態で作る。

        Args:
            root: メインウィンドウ。
            theme_manager: 配色と文字の設定を持つ ThemeManager。開くときの値を使う。
            programs: 説明書の例に使う番組一覧を返す関数。
            on_escape: ダイアログで Esc を押したときに呼ぶ関数。
        """
        self.root = root
        self._theme_manager = theme_manager
        self._programs = programs
        self._on_escape = on_escape
        self._reset_state()

    def _reset_state(self) -> None:
        """閉じた状態に戻す。"""
        self.popup = None
        self.text = None
        self.markdown_content = None
        self.sections = []
        self.toc_tree = None
        self.toc_section_map = {}
        self.search_var = None
        self.search_count_var = None
        self.search_entry = None
        self.search_matches = []
        self.search_index = -1

    def is_open(self) -> bool:
        """ダイアログが開いていれば True を返す。"""
        return self.popup is not None and bool(self.popup.winfo_exists())

    def close(self) -> None:
        """開いていれば閉じる。"""
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.destroy()

    def focus_search(self) -> bool:
        """開いていれば検索欄へフォーカスし、入力済みの語を選択する。

        Returns:
            検索欄へフォーカスしたら True。ダイアログが開いていなければ False。
        """
        popup = self.popup
        entry = self.search_entry
        if popup is None or entry is None:
            return False
        with contextlib.suppress(tk.TclError):
            if popup.winfo_exists():
                entry.focus_set()
                with contextlib.suppress(tk.TclError):
                    entry.selection_range(0, "end")
                return True
        return False

    def handle_escape(self) -> str | None:
        """Esc の処理。検索語があれば消し、なければダイアログを閉じる。

        Returns:
            処理したら "break"。ダイアログが開いていなければ None。
        """
        popup = self.popup
        if popup is None or not popup.winfo_exists():
            return None
        if self.search_var is not None and self.search_var.get().strip():
            return self.clear_search()
        popup.destroy()
        return "break"

    def show(self, _event: Any = None) -> str:
        """ダイアログを開く。開いていれば前面に出して検索欄へフォーカスする。

        Returns:
            既定の処理を止めるための "break"。
        """
        if self.popup is not None and self.popup.winfo_exists():
            self.popup.lift()
            self.popup.focus_force()
            if self.search_entry is not None:
                with contextlib.suppress(tk.TclError):
                    self.search_entry.focus_set()
            return "break"

        palette = self._theme_manager.palette
        popup = tk.Toplevel(self.root)
        popup.title("使い方説明書 / ヘルプ")
        popup.geometry(HELP_DIALOG_SIZE)
        popup.minsize(*HELP_DIALOG_MIN_SIZE)
        popup.transient(self.root)
        popup.configure(background=palette["surface"])
        popup.bind("<Escape>", self._on_escape)
        popup.protocol("WM_DELETE_WINDOW", popup.destroy)

        main = ttk.Frame(popup, padding=16)
        main.pack(fill="both", expand=True)
        main.columnconfigure(0, weight=1)
        main.rowconfigure(0, weight=0)
        main.rowconfigure(1, weight=1)
        main.rowconfigure(2, weight=0)

        search_bar = ttk.Frame(main, style="Card.TFrame", padding=(12, 8))
        search_bar.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        search_bar.columnconfigure(1, weight=1)

        ttk.Label(search_bar, text="説明書を検索:", style="CardTitle.TLabel").grid(
            row=0, column=0, padx=(0, 10)
        )
        search_var = tk.StringVar(popup, value="")
        self.search_var = search_var
        self.search_count_var = tk.StringVar(popup, value="")
        search_entry = ttk.Entry(search_bar, textvariable=search_var)
        self.search_entry = search_entry
        search_entry.grid(row=0, column=1, sticky="ew", padx=(0, 8))
        set_accessible_name(search_entry, "説明書を検索")
        ttk.Label(
            search_bar,
            textvariable=self.search_count_var,
            style="Status.TLabel",
            width=12,
            anchor="e",
        ).grid(row=0, column=2, padx=(0, 8))
        ttk.Button(
            search_bar, text="▲ 前へ", command=self.search_prev, style="Quiet.TButton"
        ).grid(row=0, column=3, padx=(0, 4))
        ttk.Button(
            search_bar, text="▼ 次へ", command=self.search_next, style="Quiet.TButton"
        ).grid(row=0, column=4, padx=(0, 4))
        ttk.Button(
            search_bar, text="クリア", command=self.clear_search, style="Quiet.TButton"
        ).grid(row=0, column=5)

        body = ttk.Frame(main)
        body.grid(row=1, column=0, sticky="nsew")
        body.columnconfigure(0, weight=0)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)

        toc_card = ttk.Frame(body, style="Card.TFrame", padding=10)
        toc_card.grid(row=0, column=0, sticky="ns", padx=(0, 12))
        toc_card.columnconfigure(0, weight=1)
        toc_card.rowconfigure(1, weight=1)
        ttk.Label(toc_card, text="目次", style="CardTitle.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 6)
        )
        toc_tree = ttk.Treeview(toc_card, show="tree", selectmode="browse")
        self.toc_tree = toc_tree
        toc_tree.column("#0", width=230, minwidth=180, stretch=True)
        toc_tree.grid(row=1, column=0, sticky="ns")
        toc_scrollbar = ttk.Scrollbar(
            toc_card, orient="vertical", command=toc_tree.yview
        )
        toc_scrollbar.grid(row=1, column=1, sticky="ns")
        toc_tree.configure(yscrollcommand=toc_scrollbar.set)
        toc_tree.bind("<<TreeviewSelect>>", self.on_toc_select)
        set_accessible_name(toc_tree, "目次")

        text_frame = ttk.Frame(body)
        text_frame.grid(row=0, column=1, sticky="nsew")
        text_frame.columnconfigure(0, weight=1)
        text_frame.rowconfigure(0, weight=1)

        text = tk.Text(
            text_frame,
            wrap="word",
            relief="flat",
            bd=0,
            highlightthickness=1,
            cursor="arrow",
            # 本文は編集させないため disabled にしているが、Tab で移って矢印キーや PageDown で読めるようにする (A3)
            takefocus=1,
        )
        self.text = text
        set_accessible_name(text, "説明書の本文")
        text.grid(row=0, column=0, sticky="nsew")
        help_scrollbar = ttk.Scrollbar(
            text_frame, orient="vertical", command=text.yview
        )
        help_scrollbar.grid(row=0, column=1, sticky="ns")
        text.configure(yscrollcommand=help_scrollbar.set)
        self.markdown_content = build_help_markdown(self._programs())
        self.sections = render_help_markdown(
            text, self.markdown_content, palette, self._markdown_fonts()
        )
        self._populate_toc()
        self.search_matches = []
        self.search_index = -1

        search_var.trace_add("write", self._on_search_change)
        search_entry.bind("<Return>", self.search_next)
        search_entry.bind("<Shift-Return>", self.search_prev)

        actions = ttk.Frame(main)
        actions.grid(row=2, column=0, sticky="e", pady=(12, 0))
        ttk.Button(
            actions, text="閉じる", command=popup.destroy, style="Accent.TButton"
        ).grid(row=0, column=0)

        popup.update_idletasks()
        root_x = self.root.winfo_rootx()
        root_y = self.root.winfo_rooty()
        root_w = self.root.winfo_width()
        root_h = self.root.winfo_height()
        popup_w = popup.winfo_width()
        popup_h = popup.winfo_height()
        popup.geometry(
            f"+{root_x + max((root_w - popup_w) // 2, 0)}+{root_y + max((root_h - popup_h) // 2, 0)}"
        )
        popup.lift()
        popup.focus_force()
        self.popup = popup
        popup.bind(
            "<Destroy>",
            lambda event: self._reset_state() if event.widget is popup else None,
            add="+",
        )
        return "break"

    def _markdown_fonts(self) -> dict[str, Any]:
        """説明書の見出しや本文に使う文字の設定を返す。"""
        profile = self._theme_manager.font_profile
        return {
            "h1": profile["app_title"],
            "h2": profile["heading"],
            "h3": profile["card_title"],
            "body": profile["ui_base"],
            "strong": profile["ui_bold"],
            "mono": profile["mono"],
        }

    def _populate_toc(self) -> None:
        """見出しから目次を作る。"""
        if self.toc_tree is None:
            return
        self.toc_tree.delete(*self.toc_tree.get_children())
        self.toc_section_map = {}
        toc_sections = [s for s in self.sections if s.level >= 2] or list(self.sections)
        for section in toc_sections:
            label = f"  {section.title}" if section.level >= 3 else section.title
            item_id = self.toc_tree.insert("", "end", text=label)
            self.toc_section_map[item_id] = section.index

    def on_toc_select(self, _event: Any = None) -> None:
        """目次で選んだ見出しまで本文をスクロールする。"""
        if self.toc_tree is None or self.text is None:
            return
        selected = self.toc_tree.selection()
        if not selected:
            return
        index = self.toc_section_map.get(selected[0])
        if not index:
            return
        self.text.see(index)
        self.text.yview(index)

    def _on_search_change(self, *_args: Any) -> None:
        """検索語が変わったら一致箇所を探し直す。"""
        if self.text is None or self.search_var is None:
            return
        query = self.search_var.get()
        rendered_text = self.text.get("1.0", "end-1c")
        self.search_matches = find_help_matches(rendered_text, query)
        self.search_index = 0 if self.search_matches else -1
        self._refresh_search_ui()

    def _refresh_search_ui(self) -> None:
        """一致箇所の強調と件数の表示を更新する。"""
        if self.text is None:
            return
        query = self.search_var.get().strip() if self.search_var is not None else ""
        matches = self.search_matches
        apply_help_search_highlights(self.text, matches, max(self.search_index, 0))
        if self.search_count_var is None:
            return
        if not query:
            self.search_count_var.set("")
        elif not matches:
            self.search_count_var.set("0 件")
        else:
            pos = (self.search_index % len(matches)) + 1
            self.search_count_var.set(f"{pos} / {len(matches)} 件")

    def search_next(self, _event: Any = None) -> str:
        """次の一致箇所へ移る。"""
        if self.search_matches:
            self.search_index = (self.search_index + 1) % len(self.search_matches)
            self._refresh_search_ui()
        return "break"

    def search_prev(self, _event: Any = None) -> str:
        """前の一致箇所へ移る。"""
        if self.search_matches:
            self.search_index = (self.search_index - 1) % len(self.search_matches)
            self._refresh_search_ui()
        return "break"

    def clear_search(self, _event: Any = None) -> str:
        """検索語を消して検索欄へフォーカスする。"""
        if self.search_var is not None:
            self.search_var.set("")
        if self.search_entry is not None:
            with contextlib.suppress(tk.TclError):
                self.search_entry.focus_set()
        return "break"
