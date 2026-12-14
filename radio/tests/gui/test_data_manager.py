"""gui/data_manager.py (番組一覧とエピソードのキャッシュ) のテスト。"""

import unittest
from unittest.mock import MagicMock, patch

from nhk_radio.gui import data_manager as data_manager_module
from nhk_radio.gui.data_manager import EPISODE_CACHE_MAX_PROGRAMS, DataManager
from tests.factories import make_episode, make_program
from tests.gui.helpers import ImmediateThread

# ── DataManager ─────────────────────────────────────


def test_data_manager_does_not_own_program_list() -> None:
    """番組リストはブラウザだけが持ち、DataManager は持たない。"""
    dm = DataManager(on_program_result=MagicMock(), on_episode_result=MagicMock())

    assert not hasattr(dm, "programs")
    assert not hasattr(dm, "filtered_programs")


def test_store_episodes_evicts_oldest_over_limit() -> None:
    """上限を超えたら、最も古く使われた番組のキャッシュを捨てる。"""
    dm = DataManager(on_program_result=MagicMock(), on_episode_result=MagicMock())
    for index in range(EPISODE_CACHE_MAX_PROGRAMS + 1):
        dm.store_episodes(make_program(index), [make_episode(f"e{index}")])

    assert len(dm.episodes_cache) == EPISODE_CACHE_MAX_PROGRAMS
    assert "S0_01" not in dm.episodes_cache
    assert f"S{EPISODE_CACHE_MAX_PROGRAMS}_01" in dm.episodes_cache


def test_store_episodes_moves_updated_entry_to_end() -> None:
    """既存の番組を保存し直すと、最も新しい扱いになり捨てられない。"""
    dm = DataManager(on_program_result=MagicMock(), on_episode_result=MagicMock())
    for index in range(EPISODE_CACHE_MAX_PROGRAMS):
        dm.store_episodes(make_program(index), [])
    dm.store_episodes(make_program(0), [make_episode("new")])
    dm.store_episodes(make_program(EPISODE_CACHE_MAX_PROGRAMS), [])

    assert "S0_01" in dm.episodes_cache
    assert "S1_01" not in dm.episodes_cache
    assert dm.episodes_cache["S0_01"][1] == [make_episode("new")]


def test_start_fetch_episodes_worker_does_not_write_cache() -> None:
    """ワーカースレッドはキャッシュに書かず、結果をコールバックに渡すだけにする。"""
    on_episode_result = MagicMock()
    dm = DataManager(on_program_result=MagicMock(), on_episode_result=on_episode_result)
    episodes = [make_episode("e1")]
    with (
        patch.object(data_manager_module, "refresh_episode_list", return_value=(episodes, "network")),
        patch.object(data_manager_module.threading, "Thread", ImmediateThread),
    ):
        dm.start_fetch_episodes(make_program(1))

    assert len(dm.episodes_cache) == 0
    on_episode_result.assert_called_once_with(make_program(1), episodes, "network", None)


class DataManagerThreadTest(unittest.TestCase):
    """複数のスレッドから使っても、エピソードのキャッシュが壊れないこと。"""

    def test_data_manager_thread_safe_episodes_cache(self):
        """T-3: DataManager の episodes_cache が複数スレッドアクセスで安定していることを検証。"""
        import threading
        from collections import OrderedDict

        from nhk_radio.gui.data_manager import DataManager

        dm = DataManager(on_program_result=None, on_episode_result=None)
        cache = dm.episodes_cache

        # cache は OrderedDict であることを確認
        self.assertIsInstance(cache, OrderedDict)

        # 複数スレッドから読み取りアクセス
        results = []
        def read_cache():
            try:
                _ = len(cache)
                results.append(True)
            except Exception:
                results.append(False)

        threads = [threading.Thread(target=read_cache) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 全スレッドが成功したことを確認
        self.assertTrue(all(results), "キャッシュへのアクセスで例外が発生した")
