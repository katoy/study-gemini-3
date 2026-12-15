"""番組一覧・エピソード一覧の絞り込みと並べ替え。

Tk に依存しない純粋関数だけを置く。mixin はこれらを呼ぶ薄いラッパーになる。
"""

import unicodedata
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from ..constants import GENRE_LABELS, NHK_GENRES
from ..downloads import episode_key
from ..text import (
    _parse_started_at,
    _program_broadcast_sort_value,
    _program_genre_labels,
    _sortable_day_value,
    _sortable_duration_value,
    _sortable_timestamp_value,
)
from ..types import Episode, Program

# ジャンル絞り込みの選択肢のうち、ジャンル名ではないもの
ALL_GENRES_LABEL = "すべて"
FAVORITE_GENRE_LABEL = "★ お気に入り"
UNCATEGORIZED_GENRE_LABEL = "未分類"

# 並べ替えの状態 (列名, 降順なら True)
SortState = tuple[str, bool]


def normalized_search_text(text: str) -> str:
    """検索用に文字列を正規化する (NFKC 正規化・casefold・前後の空白の除去)。

    Args:
        text: 正規化する文字列。

    Returns:
        正規化した文字列。空なら空文字。
    """
    if not text:
        return ""
    return unicodedata.normalize("NFKC", text).casefold().strip()


def program_key(program: Program) -> str:
    """番組を見分けるキー「site_id_corner_id」を返す。

    お気に入りの保存形式、エピソードのキャッシュのキー、表示中の番組の判定で共通に使う。

    Args:
        program: 対象の番組。

    Returns:
        番組のキー。
    """
    return f"{program.site_id}_{program.corner_id}"


def program_search_target(program: Program) -> str:
    """番組の検索対象 (タイトル・表示名・コーナー名・ジャンル名) を正規化して返す。

    Args:
        program: 対象の番組。

    Returns:
        正規化した検索対象の文字列。
    """
    text = (
        f"{program.title} {program.display_title} {program.corner_name or ''} "
        f"{' '.join(_program_genre_labels(program))}"
    )
    return normalized_search_text(text)


def filter_programs(
    programs: Iterable[Program],
    *,
    search_text: str,
    genre_label: str,
    favorite_keys: Collection[str],
) -> list[Program]:
    """ジャンルと検索語で番組を絞り込む。

    Args:
        programs: 絞り込む番組。
        search_text: 検索欄の入力 (正規化前)。
        genre_label: ジャンル絞り込みの選択値。空または「すべて」なら絞り込まない。
        favorite_keys: お気に入りの番組キー。

    Returns:
        条件に合う番組の新しいリスト。元の順序を保つ。
    """
    # 放送日時 (時刻まで) が読めない番組は一覧に出さない
    filtered = [
        program
        for program in programs
        if _parse_started_at(program.started_at) is not None
    ]
    if genre_label == FAVORITE_GENRE_LABEL:
        filtered = [
            program for program in filtered if program_key(program) in favorite_keys
        ]
    elif genre_label and genre_label != ALL_GENRES_LABEL:
        filtered = [
            program
            for program in filtered
            if genre_label in _program_genre_labels(program)
        ]
    needle = normalized_search_text(search_text)
    if needle:
        filtered = [
            program for program in filtered if needle in program_search_target(program)
        ]
    return filtered


def genre_filter_values(programs: Iterable[Program]) -> list[str]:
    """ジャンル絞り込みの選択肢を返す。

    「すべて」「お気に入り」の後に、番組にあるジャンルを NHK のジャンル順、その他のジャンル、
    「未分類」の順に並べる。

    Args:
        programs: 一覧の全番組。

    Returns:
        選択肢のリスト。
    """
    seen_labels = list(
        dict.fromkeys(
            label
            for program in programs
            for label in _program_genre_labels(program)
            if label != UNCATEGORIZED_GENRE_LABEL
        )
    )
    ordered = [
        GENRE_LABELS[genre]
        for genre in NHK_GENRES
        if GENRE_LABELS[genre] in seen_labels
    ]
    remaining = [label for label in seen_labels if label not in ordered]
    return [
        ALL_GENRES_LABEL,
        FAVORITE_GENRE_LABEL,
        *ordered,
        *remaining,
        UNCATEGORIZED_GENRE_LABEL,
    ]


def sort_programs(
    programs: list[Program], sort_state: SortState, order_map: Mapping[str | None, int]
) -> list[Program]:
    """番組を並べ替える。

    Args:
        programs: 並べ替える番組。
        sort_state: (列名, 降順なら True)。列名は "no"・"date"・"title"。
        order_map: 番組キーから取得順 (No.) への対応。

    Returns:
        並べ替えた新しいリスト。知らない列名なら programs をそのまま返す。
    """
    column, reverse = sort_state
    if column == "no":
        return sorted(
            programs,
            key=lambda program: order_map.get(program_key(program), 0),
            reverse=reverse,
        )
    if column == "date":
        return sorted(
            programs,
            key=lambda program: (
                _program_broadcast_sort_value(program),
                program.display_date or "",
            ),
            reverse=reverse,
        )
    if column == "title":
        return sorted(
            programs,
            key=lambda program: program.display_title or program.title,
            reverse=reverse,
        )
    return programs


def toggle_sort_state(sort_state: SortState, column: str) -> SortState:
    """見出しを押したときの次の並べ替えの状態を返す。

    同じ列なら昇順と降順を入れ替え、別の列なら昇順にする。

    Args:
        sort_state: いまの (列名, 降順なら True)。
        column: 押した列の名前。

    Returns:
        次の (列名, 降順なら True)。
    """
    current_column, current_reverse = sort_state
    if current_column == column:
        return (column, not current_reverse)
    return (column, False)


def episode_search_target(episode: Episode) -> str:
    """エピソードの検索対象 (タイトル・放送日・放送時刻・長さ) を正規化して返す。

    Args:
        episode: 対象のエピソード。

    Returns:
        正規化した検索対象の文字列。
    """
    return normalized_search_text(
        f"{episode.title} {episode.display_title} {episode.display_date} "
        f"{episode.date} {episode.broadcast_time} {episode.duration_str}"
    )


def filter_episodes(
    episodes: list[Episode],
    *,
    search_text: str,
    saved_only: bool,
    saved_keys: Collection[str],
) -> list[Episode]:
    """検索語と保存状態でエピソードを絞り込む。

    Args:
        episodes: 絞り込むエピソード。
        search_text: 検索欄の入力 (正規化前)。
        saved_only: True なら保存済みの回だけにする。
        saved_keys: 保存済みのエピソードのキー。

    Returns:
        条件に合うエピソード。絞り込まないときは episodes をそのまま返す。
    """
    filtered = episodes
    needle = normalized_search_text(search_text)
    if needle:
        filtered = [
            episode for episode in filtered if needle in episode_search_target(episode)
        ]
    if saved_only:
        filtered = [
            episode for episode in filtered if episode_key(episode) in saved_keys
        ]
    return filtered


def _episode_date_sort_key(episode: Episode) -> tuple[int, float, str]:
    """放送日 (読めなければ日時の文字列) と放送時刻で並べるためのキーを返す。"""
    day_key = _sortable_day_value(episode.display_date or episode.date)
    if day_key[0] == 0:
        timestamp_key = _sortable_timestamp_value(episode.date)
        return (timestamp_key[0], timestamp_key[1], episode.broadcast_time or "")
    return (day_key[0], float(day_key[1]), episode.broadcast_time or "")


def sort_episodes(
    episodes: list[Episode], sort_state: SortState, saved_keys: Collection[str]
) -> list[Episode]:
    """エピソードを並べ替える。

    Args:
        episodes: 並べ替えるエピソード。
        sort_state: (列名, 降順なら True)。列名は "saved"・"date"・"duration"・"title"。
        saved_keys: 保存済みのエピソードのキー。"saved" 列で使う。

    Returns:
        並べ替えた新しいリスト。知らない列名なら episodes をそのまま返す。
    """
    sort_keys: dict[str, Callable[[Episode], Any]] = {
        "saved": lambda episode: episode_key(episode) in saved_keys,
        "date": _episode_date_sort_key,
        "duration": lambda episode: _sortable_duration_value(episode.duration_str),
        "title": lambda episode: episode.display_title or episode.title,
    }
    column, reverse = sort_state
    sort_key = sort_keys.get(column)
    if sort_key is None:
        return episodes
    return sorted(episodes, key=sort_key, reverse=reverse)
