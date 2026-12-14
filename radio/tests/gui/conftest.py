"""GUI のテストで共有するフィクスチャ。"""

import tkinter as tk
from collections.abc import Callable, Iterator, Sequence
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest

from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.types import Program
from tests.factories import SAMPLE_PROGRAMS
from tests.gui.helpers import build_browser, create_tk_root, destroy_tk_root, gui_patchers


@pytest.fixture
def tk_root() -> Iterator[tk.Tk]:
    """表示しない Tk のルートを作り、テストの後で壊す。Tk を使えない環境ではテストを飛ばす。"""
    root = create_tk_root()
    yield root
    destroy_tk_root(root)


@pytest.fixture
def gui_patches() -> Iterator[None]:
    """テーマの Style、スクロールバー、Canvas と、起動時の後片付けスレッドを差し替える。"""
    with ExitStack() as stack:
        for patcher in gui_patchers():
            stack.enter_context(patcher)
        yield


@pytest.fixture
def make_browser(tk_root: tk.Tk, gui_patches: None, tmp_path: Path) -> Callable[..., EpisodeGuiBrowser]:
    """一時フォルダを保存先にして EpisodeGuiBrowser を作る関数を返す。

    返す関数は programs (既定は SAMPLE_PROGRAMS) と、EpisodeGuiBrowser へ渡す引数を受け取る。
    """
    output_dir = tmp_path / "output"
    output_dir.mkdir()

    def _make(programs: Sequence[Program] = SAMPLE_PROGRAMS, **kwargs: Any) -> EpisodeGuiBrowser:
        return build_browser(tk_root, programs, output_dir, **kwargs)

    return _make
