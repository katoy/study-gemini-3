"""一覧で選んだセルと、その値を出す選択セル欄。"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .accessibility import set_accessible_name
from .toolkit import tk, ttk

# ステータスに出す、コピーした値の先頭の文字数
COPIED_PREVIEW_LENGTH = 20


class CellSelection:
    """選んだセル (一覧と列) を覚え、選択セル欄に見出しと値を出す。

    ←→ キーで列を動かし、行を移ると同じ列の値に追従する (アクセシビリティレビュー C1)。
    選択セル欄はセルを選んだときだけ表示する (L2)。欄のウィジェットは build で作る。
    """

    area: ttk.Frame
    entry: ttk.Entry
    copy_button: ttk.Button

    def __init__(
        self,
        root: tk.Tk,
        status_var: tk.StringVar,
        tree_label: Callable[[ttk.Treeview], str],
    ) -> None:
        """セルを選んでいない状態で作る。

        Args:
            root: メインウィンドウ。クリップボードに使う。
            status_var: ステータスの文言の変数。
            tree_label: 一覧の名前 (「番組一覧」など) を返す関数。
        """
        self.root = root
        self._status_var = status_var
        self._tree_label = tree_label
        self.meta_var = tk.StringVar(master=root, value="")
        self.value_var = tk.StringVar(master=root, value="")
        # 選択セル欄に出している一覧と列 (一覧のパス名, 列番号)
        self.current: tuple[str, int] | None = None

    def build(self, parent: Any) -> None:
        """選択セル欄を parent の 2 行目に作り、隠しておく。

        Args:
            parent: ステータス欄のフレーム。
        """
        self.area = ttk.Frame(parent)
        self.area.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        self.area.columnconfigure(1, weight=1)
        ttk.Label(self.area, textvariable=self.meta_var, style="Status.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 12)
        )
        self.entry = ttk.Entry(self.area, textvariable=self.value_var)
        self.entry.grid(row=0, column=1, sticky="ew")
        self.entry.state(["readonly"])
        set_accessible_name(self.entry, "選択セルの値")
        self.copy_button = ttk.Button(
            self.area,
            text="セル値をコピー",
            command=self.copy_to_clipboard,
            style="Quiet.TButton",
        )
        self.copy_button.grid(row=0, column=2, sticky="e", padx=(8, 0))
        self.copy_button.state(["disabled"])
        close_button = ttk.Button(
            self.area,
            text="✕",
            command=self.hide,
            style="Quiet.TButton",
            width=3,
        )
        close_button.grid(row=0, column=3, sticky="e", padx=(8, 0))
        set_accessible_name(close_button, "選択セル欄を閉じる")
        # 普段は一覧の高さを優先して隠し、セルをクリックしたときだけ表示する (L2)
        self.area.grid_remove()

    def select(self, tree: ttk.Treeview, column_id: str, value: str) -> None:
        """一覧のセルを選び、選択セル欄に見出しと値を出す。

        Args:
            tree: セルのある一覧。
            column_id: "#1" 形式の列 ID。
            value: セルの値。
        """
        try:
            column_index = int(column_id[1:]) - 1
        except ValueError:
            return

        columns = tree["columns"]
        if column_index < 0 or column_index >= len(columns):
            return

        # ←→ キーで列を動かすときの起点にする (アクセシビリティレビュー C1)
        self.current = (str(tree), column_index)
        heading = tree.heading(columns[column_index], "text") or columns[column_index]
        self._show(f"{self._tree_label(tree)} / {heading}", value)
        self.entry.xview_moveto(0)

    def move(self, tree: ttk.Treeview, step: int) -> str:
        """←→ キーで選択セルの列を動かし、選択セル欄に出す (アクセシビリティレビュー C1)。

        Returns:
            既定の処理を止めるための "break"。
        """
        columns = tree["columns"]
        if not tree.focus() or not columns:
            return "break"
        current = self.current
        # まだこの一覧のセルを選んでいなければ先頭列から始める
        index = 0
        if current is not None and current[0] == str(tree):
            index = min(max(current[1] + step, 0), len(columns) - 1)
        self._show_cell(tree, index)
        return "break"

    def sync(self, tree: ttk.Treeview) -> None:
        """行を移ったら、選択セル欄を新しい行の同じ列の値にする (C1)。"""
        current = self.current
        if current is None or current[0] != str(tree) or not tree.focus():
            return
        self._show_cell(tree, current[1])

    def column_index(self, tree: ttk.Treeview) -> int:
        """この一覧で選んでいるセルの列番号を返す。選んでいなければ先頭列の 0。"""
        current = self.current
        return current[1] if current is not None and current[0] == str(tree) else 0

    def _show_cell(self, tree: ttk.Treeview, index: int) -> None:
        """フォーカス行の index 列の値を選択セル欄に出す。"""
        values = tree.item(tree.focus(), "values")
        value = str(values[index]) if index < len(values) else ""
        self.select(tree, f"#{index + 1}", value)

    def _show(self, meta: str, value: str) -> None:
        """選択セル欄に見出しと値を出し、コピーできるようにする。"""
        self.meta_var.set(meta)
        self.value_var.set(value)
        self.copy_button.state(["!disabled"])
        # セルをクリックしたときだけ選択セル欄を表示する (L2)
        self.area.grid()

    def hide(self) -> None:
        """選択セル欄を空にして隠す (L2)。"""
        self.current = None
        self.meta_var.set("")
        self.value_var.set("")
        self.copy_button.state(["disabled"])
        self.area.grid_remove()

    def copy_to_clipboard(self, _event: Any = None) -> None:
        """選択セル欄の値をクリップボードにコピーする。値が無ければ何もしない。"""
        val = self.value_var.get()
        if val:
            self.root.clipboard_clear()
            self.root.clipboard_append(val)
            self._status_var.set(f"コピーしました: {val[:COPIED_PREVIEW_LENGTH]}...")
