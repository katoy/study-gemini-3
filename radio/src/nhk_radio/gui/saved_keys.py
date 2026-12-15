"""表示中の番組の保存状態 (保存済みのエピソードのキー) を、バックグラウンドで判定して持つ。"""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable
from typing import Any

from ..downloads import episode_key
from ..types import Episode, Program
from .list_queries import program_key

logger = logging.getLogger(__name__)

# 保存状態の判定結果を待つポーリング間隔 (ms)
SAVED_KEYS_POLL_INTERVAL_MS = 50

# 判定結果のキューに入れる値 (番組, 世代番号, 保存済みのキー)。判定に失敗したらキーは None
SavedKeysResult = tuple[Program, int, set[str] | None]


def start_daemon_thread(work: Callable[[], None]) -> None:
    """work をデーモンスレッドで動かす。"""
    threading.Thread(target=work, daemon=True).start()


class SavedKeysTracker:
    """保存状態をバックグラウンドで判定し、UI スレッドではメモリ上の結果だけを使う (G13)。

    判定のたびに世代番号を進め、古い判定や、表示が別の番組に変わった後に届いた結果は捨てる。
    """

    def __init__(
        self,
        check: Callable[[Program, list[Episode]], set[str]],
        schedule: Callable[[int, Callable[[], None]], Any],
        current_program: Callable[[], Program | None],
        on_ready: Callable[[Program], None],
        start_worker: Callable[[Callable[[], None]], None] = start_daemon_thread,
    ) -> None:
        """判定結果を持たない状態で作る。

        Args:
            check: 番組とエピソードから保存済みのキーを判定する関数。ワーカーで呼ぶ。
            schedule: 遅延 (ms) と関数を受け取り、UI スレッドで後から呼ぶ関数 (root.after)。
            current_program: 表示中の番組を返す関数。
            on_ready: 最新の判定結果を取り込んだ後に、UI スレッドで呼ぶ関数。
            start_worker: 判定を別スレッドで始める関数。
        """
        self._check = check
        self._schedule = schedule
        self._current_program = current_program
        self._on_ready = on_ready
        self._start_worker = start_worker
        self.keys: set[str] = set()
        # keys がどの番組の判定結果か。判定が終わるまでは None
        self.program_key: str | None = None
        self.generation = 0
        self.queue: queue.Queue[SavedKeysResult] = queue.Queue()
        self.poll_id: Any = None

    def reset(self) -> None:
        """判定結果を空にする (表示する番組が変わったときなど)。"""
        self.keys = set()
        self.program_key = None

    def refresh(self, program: Program, episodes: list[Episode]) -> None:
        """番組の全エピソードの保存状態を、バックグラウンドで判定し直す。

        結果はキュー経由で UI スレッドの poll が受け取る。

        Args:
            program: 表示中の番組。
            episodes: 表示中の番組の全エピソード。
        """
        self.generation += 1
        generation = self.generation
        snapshot = list(episodes)
        self._start_worker(lambda: self._work(program, snapshot, generation))
        if self.poll_id is None:
            self.poll_id = self._schedule(SAVED_KEYS_POLL_INTERVAL_MS, self.poll)

    def _work(self, program: Program, episodes: list[Episode], generation: int) -> None:
        """保存状態を判定し、結果をキューに入れる。失敗したら警告を出してキーを None にする。"""
        try:
            keys: set[str] | None = self._check(program, episodes)
        except Exception as e:
            logger.warning(f"保存状態の判定に失敗しました: {e}")
            keys = None
        self.queue.put((program, generation, keys))

    def poll(self) -> None:
        """判定結果を受け取り、最新の判定の結果だけを取り込む。届いていなければ待ち続ける。"""
        self.poll_id = None
        latest_received = False
        while True:
            try:
                program, generation, keys = self.queue.get_nowait()
            except queue.Empty:
                break
            if generation != self.generation:
                continue
            latest_received = True
            current = self._current_program()
            if (
                keys is not None
                and current is not None
                and program_key(program) == program_key(current)
            ):
                self.apply(program, keys)
        if not latest_received:
            self.poll_id = self._schedule(SAVED_KEYS_POLL_INTERVAL_MS, self.poll)

    def apply(self, program: Program, keys: set[str]) -> None:
        """判定結果を取り込み、on_ready を呼ぶ。

        Args:
            program: 判定した番組。
            keys: 保存済みのエピソードのキー。
        """
        self.keys = set(keys)
        self.program_key = program_key(program)
        self._on_ready(program)

    def contains(self, episode: Episode) -> bool:
        """エピソードが保存済みと判定されていれば True を返す。"""
        return episode_key(episode) in self.keys

    def discard(self, episode: Episode) -> None:
        """エピソードを保存済みから外す (ファイルを削除したときなど)。"""
        self.keys.discard(episode_key(episode))

    def count(self, episodes: list[Episode]) -> int:
        """エピソードのうち、保存済みと判定された件数を返す。"""
        return sum(self.contains(episode) for episode in episodes)

    def is_ready_for(self, program: Program) -> bool:
        """番組の判定結果を持っていれば True を返す。判定中や別の番組の結果なら False。"""
        return self.program_key == program_key(program)
