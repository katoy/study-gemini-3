"""ブラウザの状態の持ち主 (番組一覧はブラウザ、エピソードのキャッシュは DataManager) のテスト (レビュー G16)。"""

from unittest.mock import MagicMock, patch

from nhk_radio.gui.data_manager import EPISODE_CACHE_MAX_PROGRAMS
from nhk_radio.types import Program
from tests.factories import make_episode, make_program
from tests.gui.helpers import BrowserTestCase, ImmediateThread


class BrowserStateOwnershipTest(BrowserTestCase):
    def make_programs(self) -> list[Program]:
        return [make_program(1), make_program(2)]

    def test_filtered_programs_is_separate_list(self):
        """filtered_programs は programs と別のリストにし、片方の変更がもう片方に及ばない。"""
        self.assertIsNot(self.browser.filtered_programs, self.browser.programs)
        self.assertEqual(self.browser.filtered_programs, self.programs)

    def test_finish_fetch_programs_replaces_program_list(self):
        """番組一覧の取得結果で、ブラウザの番組リストを差し替える。"""
        new_programs = [make_program(3)]
        self.browser._finish_fetch_programs(new_programs, None)

        self.assertEqual(self.browser.programs, new_programs)
        self.assertEqual(self.browser.filtered_programs, new_programs)

    def test_episodes_cache_is_owned_by_data_manager(self):
        """ブラウザの episodes_cache は DataManager のキャッシュそのもの。"""
        self.assertIs(self.browser.episodes_cache, self.browser.data_manager.episodes_cache)

    def test_finish_fetch_keeps_cache_within_limit(self):
        """取得結果をキャッシュに入れても、上限を超えない。"""
        for index in range(EPISODE_CACHE_MAX_PROGRAMS):
            self.browser.data_manager.store_episodes(make_program(100 + index), [])

        self.browser._finish_fetch(self.programs[0], [make_episode("e1")], "network", None)

        self.assertEqual(len(self.browser.episodes_cache), EPISODE_CACHE_MAX_PROGRAMS)
        self.assertIn("S1_01", self.browser.episodes_cache)
        self.assertNotIn("S100_01", self.browser.episodes_cache)

    def test_clear_cache_worker_does_not_touch_memory_state(self):
        """キャッシュ全削除のワーカーは、メモリ上の状態を書き換えない。"""
        self.browser.data_manager.store_episodes(self.programs[0], [make_episode("e1")])
        with (
            patch("nhk_radio.gui.fetching.clear_all_cache"),
            patch("nhk_radio.gui.fetching.threading.Thread", ImmediateThread),
            patch("tkinter.messagebox.askyesno", return_value=True),
            patch.object(self.browser.root, "after") as after_mock,
        ):
            self.browser._clear_cache()

        # UI スレッドへの引き渡し (root.after) の前は、キャッシュも番組リストもそのまま
        self.assertIn("S1_01", self.browser.episodes_cache)
        self.assertEqual(self.browser.programs, self.programs)
        after_mock.assert_called_once()

    def test_cache_cleared_success_keeps_programs_and_clears_episodes(self):
        """キャッシュ全削除の完了後、エピソードキャッシュは空にし、番組一覧は表示したまま取り直す。"""
        self.browser.data_manager.store_episodes(self.programs[0], [make_episode("e1")])
        self.browser._start_fetch_programs = MagicMock()

        self.browser._on_cache_cleared_success()

        self.assertEqual(len(self.browser.episodes_cache), 0)
        self.assertEqual(self.browser.programs, self.programs)
        self.browser._start_fetch_programs.assert_called_once()
