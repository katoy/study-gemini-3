"""CellSelection (選択セルと選択セル欄) のテスト。"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from contextlib import suppress
from tkinter import ttk

import pytest

from nhk_radio.gui.cell_selection import COPIED_PREVIEW_LENGTH, CellSelection


@pytest.fixture
def root() -> Iterator[tk.Tk]:
    """表示しない Tk のルートを作る。Tk が使えない環境ではテストを飛ばす。"""
    try:
        tk_root = tk.Tk()
    except tk.TclError:
        pytest.skip("Tk を初期化できない環境")
    tk_root.withdraw()
    yield tk_root
    with suppress(tk.TclError):
        tk_root.destroy()


@pytest.fixture
def tree(root: tk.Tk) -> ttk.Treeview:
    """2 列 2 行の一覧を作る。"""
    widget = ttk.Treeview(root, columns=("date", "title"), show="headings")
    widget.heading("date", text="日付")
    widget.heading("title", text="")
    widget.insert("", "end", iid="row-0", values=("2024-04-15", "回1"))
    widget.insert("", "end", iid="row-1", values=("2024-04-16",))
    return widget


@pytest.fixture
def selection(root: tk.Tk) -> CellSelection:
    """選択セル欄を作った状態の CellSelection を作る。"""
    status = tk.StringVar(master=root)
    target = CellSelection(root, status, lambda _tree: "一覧")
    parent = ttk.Frame(root)
    target.build(parent)
    return target


def test_build(selection: CellSelection) -> None:
    """選択セル欄は隠した状態で作り、コピーボタンは押せない。"""
    assert not selection.area.grid_info()
    assert selection.copy_button.instate(["disabled"])
    assert "readonly" in selection.entry.state()


def test_select(selection: CellSelection, tree: ttk.Treeview) -> None:
    """セルを選ぶと見出しと値を出し、選択セル欄を表示する。見出しが空なら列名を使う。"""
    selection.select(tree, "#1", "2024-04-15")
    assert selection.current == (str(tree), 0)
    assert selection.meta_var.get() == "一覧 / 日付"
    assert selection.value_var.get() == "2024-04-15"
    assert selection.area.grid_info()
    assert selection.copy_button.instate(["!disabled"])

    selection.select(tree, "#2", "回1")
    assert selection.meta_var.get() == "一覧 / title"


def test_select_ignores_invalid_column(selection: CellSelection, tree: ttk.Treeview) -> None:
    """数字でない列 ID や範囲外の列では何もしない。"""
    for column_id in ("#x", "#0", "#3"):
        selection.select(tree, column_id, "値")
    assert selection.current is None
    assert selection.value_var.get() == ""


def test_move(selection: CellSelection, tree: ttk.Treeview) -> None:
    """未選択なら先頭列から始め、選択中なら左右へ動く。端では止まる。"""
    tree.focus("row-0")
    assert selection.move(tree, 1) == "break"
    assert selection.current == (str(tree), 0)
    selection.move(tree, 1)
    selection.move(tree, 1)
    assert selection.current == (str(tree), 1)
    assert selection.value_var.get() == "回1"
    selection.move(tree, -1)
    selection.move(tree, -1)
    assert selection.current == (str(tree), 0)


def test_move_without_focus_or_columns(selection: CellSelection, tree: ttk.Treeview, root: tk.Tk) -> None:
    """フォーカス行が無いか、列が無ければ何もしない。"""
    assert selection.move(tree, 1) == "break"
    assert selection.current is None
    empty = ttk.Treeview(root, show="tree")
    empty.insert("", "end", iid="item")
    empty.focus("item")
    assert selection.move(empty, 1) == "break"
    assert selection.current is None


def test_move_from_other_tree_starts_at_first_column(
    selection: CellSelection, tree: ttk.Treeview, root: tk.Tk
) -> None:
    """別の一覧のセルを選んでいれば、先頭列から始める。"""
    other = ttk.Treeview(root, columns=("a", "b"), show="headings")
    other.insert("", "end", iid="o", values=("A", "B"))
    other.focus("o")
    selection.move(other, 1)
    selection.move(other, 1)
    tree.focus("row-0")
    selection.move(tree, 1)
    assert selection.current == (str(tree), 0)


def test_sync(selection: CellSelection, tree: ttk.Treeview, root: tk.Tk) -> None:
    """選択中の一覧で行を移ったら同じ列の値に追従する。短い行の値は空にする。"""
    selection.sync(tree)
    assert selection.current is None

    tree.focus("row-0")
    selection.move(tree, 1)
    selection.move(tree, 1)
    tree.focus("row-1")
    selection.sync(tree)
    assert selection.current == (str(tree), 1)
    assert selection.value_var.get() == ""

    other = ttk.Treeview(root, columns=("a",), show="headings")
    selection.sync(other)
    assert selection.current == (str(tree), 1)

    tree.focus("")
    selection.sync(tree)
    assert selection.current == (str(tree), 1)


def test_column_index(selection: CellSelection, tree: ttk.Treeview, root: tk.Tk) -> None:
    """選択中の一覧なら選んだ列、そうでなければ 0 を返す。"""
    assert selection.column_index(tree) == 0
    selection.select(tree, "#2", "回1")
    assert selection.column_index(tree) == 1
    assert selection.column_index(ttk.Treeview(root)) == 0


def test_hide(selection: CellSelection, tree: ttk.Treeview) -> None:
    """選択セル欄を空にして隠し、行の移動に追従しなくなる。"""
    selection.select(tree, "#1", "2024-04-15")
    selection.hide()
    assert selection.current is None
    assert selection.meta_var.get() == ""
    assert selection.value_var.get() == ""
    assert selection.copy_button.instate(["disabled"])
    assert not selection.area.grid_info()


def test_copy_to_clipboard(selection: CellSelection, tree: ttk.Treeview, root: tk.Tk) -> None:
    """値があればクリップボードへコピーしてステータスに出す。値が無ければ何もしない。"""
    status = selection._status_var
    selection.copy_to_clipboard()
    assert status.get() == ""

    value = "あ" * (COPIED_PREVIEW_LENGTH + 5)
    selection.select(tree, "#2", value)
    selection.copy_to_clipboard()
    assert root.clipboard_get() == value
    assert status.get() == f"コピーしました: {value[:COPIED_PREVIEW_LENGTH]}..."
