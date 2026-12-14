"""HelpDialog (ヘルプダイアログ) のテスト。"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from contextlib import suppress
from tkinter import ttk
from typing import Any
from unittest.mock import MagicMock

import pytest

from nhk_radio.gui.help_dialog import HelpDialog
from nhk_radio.gui.help_markdown import HelpSection
from nhk_radio.gui.theme_manager import ThemeManager
from nhk_radio.types import Program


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
def dialog(root: tk.Tk) -> HelpDialog:
    """Esc の処理を MagicMock にした、閉じた状態のダイアログを作る。"""
    programs = [Program(title="番組A", display_title="番組A", display_date="2024-04-15", site_id="S1", corner_id="01", url="U1")]
    return HelpDialog(root, ThemeManager(root), lambda: programs, MagicMock(return_value="break"))


def test_show(dialog: HelpDialog) -> None:
    """開くと目次と本文ができ、Esc と閉じるボタンが割り当てられる。"""
    assert dialog.show() == "break"
    assert dialog.is_open()
    assert dialog.toc_tree is not None and dialog.toc_tree.get_children()
    assert dialog.text is not None
    assert dialog.markdown_content
    assert dialog.sections
    assert dialog.search_var is not None and dialog.search_var.get() == ""
    assert dialog.popup is not None and dialog.popup.bind("<Escape>")


def test_show_again_lifts_existing_popup(dialog: HelpDialog) -> None:
    """開いているときにもう一度開くと、作り直さず前面に出す。"""
    dialog.show()
    popup = dialog.popup
    assert popup is not None
    assert dialog.show() == "break"
    assert dialog.popup is popup


def test_show_again_without_search_entry() -> None:
    """検索欄が無くても前面に出すだけで終わる。検索欄のフォーカス失敗は無視する。"""
    target = HelpDialog(MagicMock(), MagicMock(), list, MagicMock())
    popup: Any = MagicMock()
    target.popup = popup
    assert target.show() == "break"
    popup.lift.assert_called_once()

    entry: Any = MagicMock()
    entry.focus_set.side_effect = tk.TclError("破棄済み")
    target.search_entry = entry
    assert target.show() == "break"
    entry.focus_set.assert_called_once()


def test_is_open(dialog: HelpDialog) -> None:
    """開く前と閉じた後は False、開いている間は True。"""
    assert not dialog.is_open()
    dialog.show()
    assert dialog.is_open()
    dialog.close()
    assert not dialog.is_open()


def test_close() -> None:
    """閉じるのは開いているときだけ。"""
    target = HelpDialog(MagicMock(), MagicMock(), list, MagicMock())
    target.close()
    popup: Any = MagicMock()
    popup.winfo_exists.return_value = False
    target.popup = popup
    target.close()
    popup.destroy.assert_not_called()
    popup.winfo_exists.return_value = True
    target.close()
    popup.destroy.assert_called_once()


def test_close_resets_state(dialog: HelpDialog) -> None:
    """ダイアログを閉じると状態を初期値に戻す。子のウィジェットの破棄では戻さない。"""
    dialog.show()
    assert dialog.popup is not None and dialog.toc_tree is not None
    dialog.toc_tree.destroy()
    assert dialog.popup is not None
    dialog.close()
    assert dialog.popup is None
    assert dialog.toc_tree is None
    assert dialog.sections == []
    assert dialog.search_index == -1


def test_focus_search(dialog: HelpDialog) -> None:
    """開いていれば検索欄へフォーカスし、閉じていれば何もしない。"""
    assert not dialog.focus_search()
    dialog.show()
    assert dialog.focus_search()


def test_focus_search_edge_cases() -> None:
    """閉じかけのダイアログや、選択できない検索欄を扱う。"""
    target = HelpDialog(MagicMock(), MagicMock(), list, MagicMock())
    popup: Any = MagicMock()
    target.popup = popup
    # 検索欄が無ければフォーカスしない
    assert not target.focus_search()

    entry: Any = MagicMock()
    target.search_entry = entry
    popup.winfo_exists.return_value = False
    assert not target.focus_search()

    popup.winfo_exists.return_value = True
    entry.selection_range.side_effect = tk.TclError("選択できない")
    assert target.focus_search()
    entry.focus_set.assert_called_once()

    popup.winfo_exists.side_effect = tk.TclError("破棄済み")
    assert not target.focus_search()


def test_handle_escape(dialog: HelpDialog) -> None:
    """検索語があれば消すだけ、なければ閉じる。閉じていれば何もしない。"""
    assert dialog.handle_escape() is None
    dialog.show()
    assert dialog.search_var is not None
    dialog.search_var.set("ダウンロード")
    assert dialog.handle_escape() == "break"
    assert dialog.is_open()
    assert dialog.search_var.get() == ""
    assert dialog.handle_escape() == "break"
    assert not dialog.is_open()


def test_handle_escape_without_search_var() -> None:
    """検索欄の変数が無くても閉じる。破棄済みのダイアログでは何もしない。"""
    target = HelpDialog(MagicMock(), MagicMock(), list, MagicMock())
    popup: Any = MagicMock()
    popup.winfo_exists.return_value = False
    target.popup = popup
    assert target.handle_escape() is None
    popup.winfo_exists.return_value = True
    assert target.handle_escape() == "break"
    popup.destroy.assert_called_once()


def test_populate_toc(dialog: HelpDialog, root: tk.Tk) -> None:
    """目次は 2 段目以下の見出しで作り、3 段目は字下げする。2 段目以下が無ければすべて使う。"""
    dialog._populate_toc()
    assert dialog.toc_section_map == {}

    tree = ttk.Treeview(root, show="tree")
    dialog.toc_tree = tree
    dialog.sections = [
        HelpSection(title="表紙", level=1, index="1.0"),
        HelpSection(title="使い方", level=2, index="2.0"),
        HelpSection(title="細目", level=3, index="3.0"),
    ]
    dialog._populate_toc()
    assert [tree.item(item, "text") for item in tree.get_children()] == ["使い方", "  細目"]

    dialog.sections = [HelpSection(title="表紙", level=1, index="1.0")]
    dialog._populate_toc()
    assert [tree.item(item, "text") for item in tree.get_children()] == ["表紙"]
    assert list(dialog.toc_section_map.values()) == ["1.0"]


def test_on_toc_select(dialog: HelpDialog) -> None:
    """目次で選んだ見出しまで本文を動かす。選択や対応する位置が無ければ何もしない。"""
    dialog.on_toc_select()
    dialog.show()
    tree = dialog.toc_tree
    text: Any = MagicMock()
    dialog.text = text
    assert tree is not None
    dialog.on_toc_select()
    text.see.assert_not_called()

    item = tree.get_children()[-1]
    tree.selection_set(item)
    index = dialog.toc_section_map.pop(item)
    dialog.on_toc_select()
    text.see.assert_not_called()

    dialog.toc_section_map[item] = index
    dialog.on_toc_select()
    text.see.assert_called_once_with(index)
    text.yview.assert_called_once_with(index)


def test_search_navigation(dialog: HelpDialog) -> None:
    """検索語の一致箇所を数え、前後へ移る。一致しなければ 0 件と出す。"""
    dialog.show()
    assert dialog.search_var is not None and dialog.search_count_var is not None
    dialog.search_var.set("ダウンロード")
    count = len(dialog.search_matches)
    assert count >= 2
    assert dialog.search_count_var.get() == f"1 / {count} 件"
    assert dialog.search_next() == "break"
    assert dialog.search_count_var.get() == f"2 / {count} 件"
    assert dialog.search_prev() == "break"
    assert dialog.search_prev() == "break"
    assert dialog.search_index == count - 1

    dialog.search_var.set("存在しないキーワードXYZ")
    assert dialog.search_count_var.get() == "0 件"
    assert dialog.search_next() == "break"
    assert dialog.search_prev() == "break"
    assert dialog.search_index == -1


def test_search_without_widgets() -> None:
    """閉じた後に検索の処理が呼ばれても何もしない。"""
    target = HelpDialog(MagicMock(), MagicMock(), list, MagicMock())
    target._on_search_change()
    target._refresh_search_ui()
    assert target.search_matches == []


def test_refresh_search_ui_without_variables(root: tk.Tk) -> None:
    """検索語や件数の変数が無くても、強調だけは更新する。"""
    target = HelpDialog(root, MagicMock(), list, MagicMock())
    target.text = tk.Text(root)
    target._refresh_search_ui()
    count_var = tk.StringVar(root, value="前の表示")
    target.search_count_var = count_var
    target._refresh_search_ui()
    assert count_var.get() == ""


def test_clear_search(dialog: HelpDialog) -> None:
    """検索語を消す。閉じていても、検索欄へフォーカスできなくても失敗しない。"""
    assert dialog.clear_search() == "break"
    dialog.show()
    assert dialog.search_var is not None
    dialog.search_var.set("テーマ")
    assert dialog.clear_search() == "break"
    assert dialog.search_var.get() == ""

    entry: Any = MagicMock()
    entry.focus_set.side_effect = tk.TclError("破棄済み")
    dialog.search_entry = entry
    assert dialog.clear_search() == "break"
