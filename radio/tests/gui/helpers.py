"""GUI のテストで共有する準備と待ち合わせの道具。

pytest のフィクスチャ (conftest.py) と unittest.TestCase の基底クラス (BrowserTestCase) の両方から使う。
"""

import tempfile
import time
import tkinter as tk
import unittest
from collections.abc import Callable, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.types import Episode, Program
from tests.factories import SAMPLE_PROGRAMS, make_episode

# テーマの Style、スクロールバー、Canvas は代役にし、起動時の後片付けスレッドは止める
GUI_PATCH_TARGETS = (
    "nhk_radio.gui.toolkit.ttk.Style",
    "nhk_radio.gui.toolkit.ttk.Scrollbar",
    "nhk_radio.gui.toolkit.tk.Canvas",
    "nhk_radio.gui.browser.EpisodeGuiBrowser._start_residual_backup_cleanup",
)
# 条件が満たされるまで待つ上限 (秒)。通常はすぐに通り、異常時だけ待ちきる
WAIT_TIMEOUT_SECONDS = 5.0
# 条件を確かめ直す間隔 (秒)
WAIT_INTERVAL_SECONDS = 0.01


def create_tk_root() -> tk.Tk:
    """表示しない Tk のルートを作る。

    Tk を使えない環境では unittest.SkipTest を送出する。pytest も unittest も、これをテストの skip として扱う。

    Returns:
        withdraw 済みの Tk ルート。
    """
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        raise unittest.SkipTest("Tk を初期化できない環境") from exc
    root.withdraw()
    return root


def destroy_tk_root(root: tk.Misc) -> None:
    """Tk のルートを壊す。すでに壊れていても失敗にしない。"""
    with suppress(tk.TclError):
        root.destroy()


def gui_patchers() -> list[Any]:
    """GUI_PATCH_TARGETS を差し替える patcher を、まだ開始せずに返す。"""
    return [patch(target) for target in GUI_PATCH_TARGETS]


def build_browser(
    root: tk.Tk, programs: Sequence[Program], output_dir: Path, **kwargs: Any
) -> EpisodeGuiBrowser:
    """root をメインウィンドウにして EpisodeGuiBrowser を作る。

    Args:
        root: メインウィンドウにする Tk ルート。
        programs: 番組一覧。
        output_dir: 保存先フォルダ。
        **kwargs: EpisodeGuiBrowser へそのまま渡す引数 (audio_only など)。

    Returns:
        作ったブラウザ。
    """
    with patch("nhk_radio.gui.browser.tk.Tk", return_value=root):
        return EpisodeGuiBrowser(list(programs), output_dir, **kwargs)


class ImmediateThread:
    """start() で target をその場で実行する threading.Thread の代役。"""

    def __init__(self, target: Callable[[], Any], daemon: bool | None = None) -> None:
        self.target = target

    def start(self) -> None:
        self.target()


def wait_until(predicate: Callable[[], bool], timeout: float = WAIT_TIMEOUT_SECONDS) -> bool:
    """predicate が真を返すまで待つ。

    Args:
        predicate: 待つ条件。
        timeout: 待つ上限 (秒)。

    Returns:
        期限までに条件が満たされたら True、満たされなければ False。
    """
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            return False
        time.sleep(WAIT_INTERVAL_SECONDS)
    return True


class BrowserTestCase(unittest.TestCase):
    """実際の Tk ルートの上に EpisodeGuiBrowser を作る TestCase の基底クラス。

    後片付けはすべて addCleanup で登録するので、setUp の途中で失敗しても差し替えがほかのテストへ漏れない。
    Tk を使えない環境ではテストを飛ばす。ダウンロードは実際には始めないよう、download_manager は代役にする。
    episodes には、一覧に出すための 2 回分 (ep1「E1」と ep2「E2」) を用意する。
    """

    root: tk.Tk
    tmp: tempfile.TemporaryDirectory[str]
    output_dir: Path
    programs: list[Program]
    episodes: list[Episode]
    browser: EpisodeGuiBrowser

    def make_programs(self) -> list[Program]:
        """ブラウザに渡す番組を返す。既定は SAMPLE_PROGRAMS。サブクラスで上書きする。"""
        return list(SAMPLE_PROGRAMS)

    def setUp(self) -> None:
        self.root = create_tk_root()
        self.addCleanup(destroy_tk_root, self.root)
        for patcher in gui_patchers():
            patcher.start()
            self.addCleanup(patcher.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.output_dir = Path(self.tmp.name)
        self.programs = self.make_programs()
        self.episodes = [make_episode("ep1", title="E1"), make_episode("ep2", title="E2")]
        self.browser = build_browser(self.root, self.programs, self.output_dir)
        self.browser.download_manager = MagicMock()
        self.browser.download_manager.active_count.return_value = 0
