"""SavedKeysTracker (保存状態の非同期判定) のテスト。Tk を使わない。"""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio.gui.saved_keys import SAVED_KEYS_POLL_INTERVAL_MS, SavedKeysTracker, start_daemon_thread
from nhk_radio.types import Episode, Program

PROGRAM_A = Program(title="A", display_title="A", display_date="D", site_id="S1", corner_id="01", url="U1")
PROGRAM_B = Program(title="B", display_title="B", display_date="D", site_id="S2", corner_id="02", url="U2")


def _episode(episode_id: str) -> Episode:
    return Episode(
        id=episode_id, title=episode_id, display_title=episode_id, date="20240401", display_date="D",
        broadcast_time="", duration_str="", url="U",
    )


EPISODES = [_episode("e1"), _episode("e2")]


class _Harness:
    """判定・スケジュール・ワーカーを差し替えた SavedKeysTracker と、その呼び出し記録。"""

    def __init__(self, check: Callable[[Program, list[Episode]], set[str]] | None = None) -> None:
        self.current: Program | None = PROGRAM_A
        self.scheduled: list[tuple[int, Callable[[], None]]] = []
        self.pending: list[Callable[[], None]] = []
        self.ready: list[Program] = []
        self.tracker = SavedKeysTracker(
            check or (lambda _program, _episodes: {"e1"}),
            self._schedule,
            lambda: self.current,
            self.ready.append,
            self.pending.append,
        )

    def _schedule(self, delay: int, callback: Callable[[], None]) -> str:
        self.scheduled.append((delay, callback))
        return f"after#{len(self.scheduled)}"

    def run_workers(self) -> None:
        """溜めたワーカーを順に動かす。"""
        while self.pending:
            self.pending.pop(0)()


def test_refresh_starts_worker_and_polling() -> None:
    """判定をワーカーで始め、結果のポーリングを 1 つだけ予約する。"""
    h = _Harness()
    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.tracker.refresh(PROGRAM_A, EPISODES)
    assert h.tracker.generation == 2
    assert len(h.pending) == 2
    assert h.scheduled == [(SAVED_KEYS_POLL_INTERVAL_MS, h.tracker.poll)]
    assert h.tracker.poll_id == "after#1"


def test_refresh_uses_snapshot_of_episodes() -> None:
    """判定には refresh を呼んだ時点のエピソードを使う。"""
    seen: list[list[Episode]] = []

    def _check(_program: Program, episodes: list[Episode]) -> set[str]:
        seen.append(episodes)
        return set()

    h = _Harness(_check)
    episodes = list(EPISODES)
    h.tracker.refresh(PROGRAM_A, episodes)
    episodes.clear()
    h.run_workers()
    assert seen == [EPISODES]


def test_poll_applies_latest_result() -> None:
    """最新の判定の結果を取り込み、on_ready を呼ぶ。ポーリングは止める。"""
    h = _Harness()
    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.run_workers()
    h.tracker.poll()
    assert h.tracker.keys == {"e1"}
    assert h.tracker.program_key == "S1_01"
    assert h.ready == [PROGRAM_A]
    assert h.tracker.poll_id is None
    assert len(h.scheduled) == 1


def test_poll_ignores_stale_generation() -> None:
    """古い判定の結果は捨て、最新の結果が届くまでポーリングを続ける。"""
    h = _Harness()
    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.pending.pop(0)()
    h.tracker.poll()
    assert h.tracker.keys == set()
    assert h.ready == []
    assert h.tracker.poll_id == "after#2"

    h.run_workers()
    h.tracker.poll()
    assert h.ready == [PROGRAM_A]


def test_poll_waits_when_nothing_arrived() -> None:
    """結果がまだ無ければ、もう一度ポーリングを予約する。"""
    h = _Harness()
    h.tracker.poll()
    assert h.scheduled == [(SAVED_KEYS_POLL_INTERVAL_MS, h.tracker.poll)]


def test_poll_ignores_result_for_other_program() -> None:
    """表示が別の番組に変わった後に届いた結果や、番組を表示していないときの結果は取り込まない。"""
    h = _Harness()
    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.run_workers()
    h.current = PROGRAM_B
    h.tracker.poll()
    assert h.tracker.keys == set()
    assert h.tracker.program_key is None

    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.run_workers()
    h.current = None
    h.tracker.poll()
    assert h.ready == []
    # 最新の結果は受け取ったので、ポーリングは止める
    assert h.tracker.poll_id is None


def test_work_reports_failure_as_none(caplog: pytest.LogCaptureFixture) -> None:
    """判定に失敗したら警告を出し、結果は取り込まない。"""

    def _fail(_program: Program, _episodes: list[Episode]) -> set[str]:
        raise OSError("nas down")

    h = _Harness(_fail)
    h.tracker.refresh(PROGRAM_A, EPISODES)
    h.run_workers()
    assert h.tracker.queue.queue[0] == (PROGRAM_A, 1, None)
    h.tracker.poll()
    assert h.tracker.program_key is None
    assert h.ready == []
    assert "保存状態の判定に失敗しました: nas down" in caplog.text


def test_apply_contains_count_discard() -> None:
    """取り込んだキーで、保存済みかどうかと件数を答える。削除したエピソードは外す。"""
    h = _Harness()
    h.tracker.apply(PROGRAM_A, {"e1", "e2"})
    assert h.tracker.contains(EPISODES[0])
    assert h.tracker.count(EPISODES) == 2
    h.tracker.discard(EPISODES[0])
    assert not h.tracker.contains(EPISODES[0])
    assert h.tracker.count(EPISODES) == 1
    h.tracker.discard(EPISODES[0])
    assert h.tracker.count(EPISODES) == 1


def test_is_ready_for_and_reset() -> None:
    """取り込んだ番組についてだけ判定済みとし、reset で判定前に戻す。"""
    h = _Harness()
    assert not h.tracker.is_ready_for(PROGRAM_A)
    h.tracker.apply(PROGRAM_A, {"e1"})
    assert h.tracker.is_ready_for(PROGRAM_A)
    assert not h.tracker.is_ready_for(PROGRAM_B)
    h.tracker.reset()
    assert h.tracker.keys == set()
    assert not h.tracker.is_ready_for(PROGRAM_A)


def test_start_daemon_thread() -> None:
    """関数をデーモンスレッドで動かす。"""
    done = threading.Event()
    with patch("nhk_radio.gui.saved_keys.threading.Thread", wraps=threading.Thread) as thread_cls:
        start_daemon_thread(done.set)
    assert done.wait(timeout=5)
    assert thread_cls.call_args.kwargs["daemon"] is True


def test_default_worker_runs_in_thread() -> None:
    """ワーカーを指定しなければ、別スレッドで判定する。"""
    finished = threading.Event()
    calls: list[Any] = []

    def _check(program: Program, episodes: list[Episode]) -> set[str]:
        calls.append(threading.current_thread())
        finished.set()
        return set()

    tracker = SavedKeysTracker(_check, MagicMock(), lambda: PROGRAM_A, MagicMock())
    tracker.refresh(PROGRAM_A, EPISODES)
    assert finished.wait(timeout=5)
    assert calls[0] is not threading.current_thread()
