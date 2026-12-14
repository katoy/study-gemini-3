"""一覧の取得とキャッシュの削除のブラウザでのテスト。"""

from collections.abc import Callable
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from tests.factories import SAMPLE_PROGRAMS
from tests.gui.helpers import BrowserTestCase


class BrowserFetchingTest(BrowserTestCase):
    """取得結果の反映、キャッシュ削除の確認と削除後の表示。"""

    def _select_program(self, index: int) -> None:
        self.browser._select_program_item(f"program-{index}")
        self.browser._on_program_select()

    # --- H1 / H2: 番組選択とエピソード一覧の同期 ---

    def test_finish_fetch_ignores_result_for_unselected_program(self):
        """取得中に別番組へ切り替えた場合、古い取得結果で一覧を上書きしない。"""
        self.browser._cached_episodes_for = MagicMock(return_value=None)
        self._select_program(1)
        self.browser._finish_fetch(self.programs[0], self.episodes, "api", None)
        self.assertEqual(self.browser.displayed_program, self.programs[1])
        self.assertEqual(self.browser.episode_tree.get_children(), ())
        self.assertIn("S1_01", self.browser.episodes_cache)
        self.assertIn("番組A", self.browser.status_var.get())

    def test_finish_fetch_error_for_unselected_program_only_sets_status(self):
        """切り替え後に届いた古い取得エラーは、ステータス表示だけにする。"""
        self.browser._cached_episodes_for = MagicMock(return_value=None)
        self._select_program(1)
        self.browser._finish_fetch(self.programs[0], [], "api", "timeout")
        self.assertEqual(self.browser.status_var.get(), "「番組A」の取得失敗: timeout")
        self.assertNotIn("S1_01", self.browser.episodes_cache)

    # --- H5: キャッシュ全削除の確認 ---

    def test_clear_cache_cancelled_does_nothing(self):
        """確認で「いいえ」を選ぶとキャッシュを削除しない。"""
        with (
            patch("tkinter.messagebox.askyesno", return_value=False),
            patch("nhk_radio.gui.fetching.threading.Thread") as thread,
        ):
            self.browser._clear_cache()
        thread.assert_not_called()
        self.assertFalse(self.browser.loading)

    # --- M6: キャッシュ削除後の表示リセット ---

    def test_reset_after_cache_clear_clears_episode_list(self):
        """キャッシュ削除後は表示中のエピソード一覧と概要をリセットする。"""
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        with patch.object(self.browser, "_start_fetch_programs"):
            self.browser._reset_ui_state_after_cache_clear()
        self.assertIsNone(self.browser.displayed_program)
        self.assertEqual(self.browser.episode_tree.get_children(), ())
        self.assertTrue(self.browser.episode_view.download_button.instate(["disabled"]))
        self.assertEqual(self.browser.episode_view.episode_title_var.get(), "エピソード一覧")

    # --- M7 / L5: 取得完了時の表示 ---

    def test_finish_fetch_success_sets_status_and_refetch_label(self):
        """取得成功時はステータスに件数を出し、取得ボタンを「再取得」にする。"""
        self.browser._cached_episodes_for = MagicMock(return_value=None)
        self._select_program(0)
        self.assertEqual(self.browser.fetch_button_var.get(), "一覧を取得")
        self.browser._finish_fetch(self.programs[0], self.episodes, "api", None)
        self.assertEqual(self.browser.status_var.get(), "「番組A」のエピソード一覧を表示しました (2 件)。")
        self.assertEqual(self.browser.fetch_button_var.get(), "再取得")

    def test_fetch_button_label_while_loading_is_unchanged(self):
        """取得中はラベルを「取得中...」のまま変えない。"""
        self.browser._set_loading(True)
        self.browser._refresh_fetch_button_label()
        self.assertEqual(self.browser.fetch_button_var.get(), "取得中...")

    # --- F4: 完了分をクリア ---

    def test_reset_after_cache_clear_refetches_programs(self):
        """キャッシュ削除で空になった番組一覧を取り直す。"""
        with patch.object(self.browser, "_start_fetch_programs") as refetch:
            self.browser._reset_ui_state_after_cache_clear()
        refetch.assert_called_once_with()


def test_start_fetch_programs_can_run_multiple_times(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """番組一覧の再取得を繰り返しても、結果のキューが使えなくならない。"""
    browser = make_browser()
    browser.root.after = MagicMock()  # type: ignore[method-assign]
    browser.data_manager.start_fetch_programs = MagicMock()  # type: ignore[method-assign]

    browser._start_fetch_programs()
    first_poll = browser.root.after.call_args[0][1]
    browser.program_fetch_queue.put((list(SAMPLE_PROGRAMS), None))
    first_poll()
    assert browser.loading is False

    browser.root.after.reset_mock()
    browser._start_fetch_programs()
    second_poll = browser.root.after.call_args[0][1]
    browser.program_fetch_queue.put((list(SAMPLE_PROGRAMS), None))
    second_poll()

    assert browser.loading is False
    assert browser.data_manager.start_fetch_programs.call_count == 2
    assert browser.status_var.get() == "読み込み完了"
