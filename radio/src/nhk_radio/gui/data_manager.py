"""Data management logic (fetching and caching) decoupled from UI."""

import threading
import time
from collections import OrderedDict
from collections.abc import Callable

from ..core import fetch_program_list, refresh_episode_list
from ..types import Episode, Program
from .list_queries import program_key

# エピソードキャッシュに保持する番組数の上限
EPISODE_CACHE_MAX_PROGRAMS = 100


class DataManager:
    """Manages program lists, episode caches, and their background fetching.

    番組リストは表示側 (EpisodeGuiBrowser) が持つ。ここではエピソードキャッシュだけを持ち、
    キャッシュへの書き込みは UI スレッドから store_episodes で行う (G16)。
    """

    def __init__(
        self,
        on_program_result: Callable[[list[Program], str | None], None],
        on_episode_result: Callable[[Program, list[Episode], str, str | None], None],
    ):
        self.on_program_result = on_program_result
        self.on_episode_result = on_episode_result

        # キーは番組キー (list_queries.program_key)
        self.episodes_cache: OrderedDict[str, tuple[float, list[Episode]]] = (
            OrderedDict()
        )

        self._fetching_programs = False
        self._fetching_episodes: set[str] = set()

    def start_fetch_programs(self, genre: str | None = None):
        """Fetches the full program list in the background."""
        if self._fetching_programs:
            return

        self._fetching_programs = True

        def _worker():
            progs = []
            err = None
            try:
                progs = fetch_program_list(genre)
            except Exception as e:
                err = str(e)
            finally:
                self._fetching_programs = False
            self.on_program_result(progs, err)

        threading.Thread(target=_worker, daemon=True).start()

    def start_fetch_episodes(self, program: Program):
        """Fetches episodes for a specific program in the background."""
        key = program_key(program)
        if key in self._fetching_episodes:
            return

        self._fetching_episodes.add(key)

        def _worker():
            episodes = []
            source = ""
            err = None
            try:
                episodes, source = refresh_episode_list(program)
            except Exception as e:
                err = str(e)
            finally:
                self._fetching_episodes.discard(key)
            self.on_episode_result(program, episodes, source, err)

        threading.Thread(target=_worker, daemon=True).start()

    def get_cached_episodes(
        self, program: Program, ttl_seconds: int
    ) -> list[Episode] | None:
        """Returns cached episodes if available and not expired."""
        key = program_key(program)
        cached = self.episodes_cache.get(key)
        if cached is not None:
            cached_at, episodes = cached
            if time.time() - cached_at <= ttl_seconds:
                self.episodes_cache.move_to_end(key)
                return episodes
        return None

    def store_episodes(self, program: Program, episodes: list[Episode]) -> None:
        """エピソード一覧をキャッシュに入れ、上限を超えたら最も古いものを捨てる。

        Args:
            program: 対象の番組。
            episodes: 取得したエピソード一覧。
        """
        key = program_key(program)
        self.episodes_cache[key] = (time.time(), episodes)
        self.episodes_cache.move_to_end(key)
        while len(self.episodes_cache) > EPISODE_CACHE_MAX_PROGRAMS:
            self.episodes_cache.popitem(last=False)
