"""Tooltip (ツールチップ) のテスト。"""

from __future__ import annotations

import tkinter as tk
from collections.abc import Iterator
from contextlib import suppress
from tkinter import ttk
from types import SimpleNamespace

import pytest

from nhk_radio.gui.theme_manager import ThemeManager
from nhk_radio.gui.tooltip import TOOLTIP_OFFSET_X, TOOLTIP_OFFSET_Y, Tooltip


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
def tooltip(root: tk.Tk) -> Iterator[Tooltip]:
    """出していない状態のツールチップを作り、テストの後で消す。"""
    target = Tooltip(root, ThemeManager(root))
    yield target
    target.hide()


def _position(x: int, y: int) -> SimpleNamespace:
    return SimpleNamespace(x_root=x, y_root=y)


def test_show(tooltip: Tooltip) -> None:
    """配色と文字の設定を使って、文言を出す。"""
    tooltip.show(_position(10, 20), "ヒント")
    assert tooltip.is_visible()
    assert tooltip.label is not None
    assert tooltip.label.cget("text") == "ヒント"
    assert tooltip.label.cget("background") == ThemeManager(tooltip.root).palette["accent_soft"]


def test_show_same_text_reuses_window(tooltip: Tooltip) -> None:
    """同じ文言なら作り直さず、違う文言なら作り直す。"""
    tooltip.show(_position(10, 20), "ヒント")
    first = tooltip.window
    tooltip.show(_position(30, 40), "ヒント")
    assert tooltip.window is first
    tooltip.show(_position(30, 40), "別のヒント")
    assert tooltip.window is not first
    assert first is not None and not first.winfo_exists()


def test_show_below(tooltip: Tooltip, root: tk.Tk) -> None:
    """フォーカスを受けたウィジェットの下に出す。"""
    button = ttk.Button(root, text="ボタン")
    tooltip.show_below(button, "説明")
    assert tooltip.is_visible()


def test_move(tooltip: Tooltip) -> None:
    """出していなければ動かさない。出していればイベント位置の右下へ動かす。"""
    tooltip.move(_position(1, 2))
    assert tooltip.window is None
    tooltip.show(_position(10, 20), "ヒント")
    window = tooltip.window
    assert window is not None
    tooltip.move(_position(100, 200))
    window.update_idletasks()
    assert window.wm_geometry().endswith(f"+{100 + TOOLTIP_OFFSET_X}+{200 + TOOLTIP_OFFSET_Y}")


def test_move_after_window_destroyed(tooltip: Tooltip) -> None:
    """ウィンドウが破棄済みなら動かさない。"""
    tooltip.show(_position(10, 20), "ヒント")
    assert tooltip.window is not None
    tooltip.window.destroy()
    tooltip.move(_position(100, 200))
    assert not tooltip.is_visible()


def test_hide(tooltip: Tooltip) -> None:
    """出していても出していなくても、消した後は何も持たない。"""
    tooltip.hide()
    tooltip.show(_position(10, 20), "ヒント")
    tooltip.hide()
    assert tooltip.window is None
    assert tooltip.label is None
    assert not tooltip.is_visible()


def test_bind(tooltip: Tooltip, root: tk.Tk) -> None:
    """マウスとフォーカスのイベントで出し入れし、読み上げ用の説明を付ける。"""
    button = ttk.Button(root, text="ボタン")
    tooltip.bind(button, "説明")
    for sequence in ("<Enter>", "<Motion>", "<Leave>", "<ButtonPress>", "<FocusIn>", "<FocusOut>"):
        assert button.bind(sequence)

    button.event_generate("<Enter>", x=1, y=1)
    assert tooltip.is_visible()
    button.event_generate("<Motion>", x=2, y=2)
    assert tooltip.is_visible()
    button.event_generate("<Leave>")
    assert not tooltip.is_visible()
    button.event_generate("<FocusIn>")
    assert tooltip.is_visible()
    button.event_generate("<FocusOut>")
    assert not tooltip.is_visible()
    button.event_generate("<Enter>", x=1, y=1)
    button.event_generate("<ButtonPress>", button=1)
    assert not tooltip.is_visible()
