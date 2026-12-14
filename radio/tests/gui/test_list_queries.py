"""gui/list_queries.py (番組・エピソード一覧の絞り込みと並べ替え) のテスト。"""

from nhk_radio.gui.list_queries import (
    ALL_GENRES_LABEL,
    FAVORITE_GENRE_LABEL,
    UNCATEGORIZED_GENRE_LABEL,
    episode_search_target,
    filter_episodes,
    filter_programs,
    genre_filter_values,
    normalized_search_text,
    program_key,
    program_search_target,
    sort_episodes,
    sort_programs,
    toggle_sort_state,
)
from nhk_radio.types import Episode, Program


def _program(
    site_id: str,
    corner_id: str = "01",
    *,
    title: str = "",
    display_title: str = "",
    display_date: str = "",
    onair_date: str | None = None,
    started_at: str | None = None,
    genre: str | None = None,
    genre_labels: tuple[str, ...] = (),
    corner_name: str | None = None,
) -> Program:
    """テスト用の番組を作る。"""
    return Program(
        title=title or f"番組 {site_id}",
        display_title=display_title,
        display_date=display_date,
        site_id=site_id,
        corner_id=corner_id,
        url="",
        genre=genre,
        genre_labels=genre_labels,
        corner_name=corner_name,
        onair_date=onair_date,
        started_at=started_at,
    )


def _episode(
    episode_id: str,
    *,
    title: str = "",
    display_title: str = "",
    date: str = "",
    display_date: str = "",
    broadcast_time: str = "",
    duration_str: str = "",
) -> Episode:
    """テスト用のエピソードを作る。"""
    return Episode(
        id=episode_id,
        title=title or f"回 {episode_id}",
        display_title=display_title,
        date=date,
        display_date=display_date,
        broadcast_time=broadcast_time,
        duration_str=duration_str,
        url="",
    )


def _site_ids(programs: list[Program]) -> list[str]:
    return [program.site_id for program in programs]


def _episode_ids(episodes: list[Episode]) -> list[str]:
    return [episode.id for episode in episodes]


# --- normalized_search_text ---


def test_normalized_search_text_empty_returns_empty() -> None:
    assert normalized_search_text("") == ""


def test_normalized_search_text_strips_and_casefolds() -> None:
    assert normalized_search_text("  Test  ") == "test"


def test_normalized_search_text_applies_nfkc_to_fullwidth() -> None:
    # 全角英字と全角空白は NFKC で半角になり、前後の空白は除かれる
    assert normalized_search_text("　ＡＢＣ　テスト　") == "abc テスト"


# --- program_key ---


def test_program_key_joins_site_and_corner() -> None:
    assert program_key(_program("S1", "01")) == "S1_01"


# --- program_search_target ---


def test_program_search_target_contains_title_corner_and_genre() -> None:
    program = _program(
        "S1", title="Title", display_title="表示名", corner_name="コーナー", genre_labels=("語学",)
    )
    target = program_search_target(program)
    assert "title" in target
    assert "表示名" in target
    assert "コーナー" in target
    assert "語学" in target


def test_program_search_target_without_corner_name() -> None:
    target = program_search_target(_program("S1", title="Title"))
    assert target.startswith("title")
    assert UNCATEGORIZED_GENRE_LABEL in target


# --- filter_programs ---


def _dated_program(site_id: str, **kwargs) -> Program:
    return _program(
        site_id,
        display_date="2026-12-01(火)",
        onair_date="20261201",
        started_at="2026-12-01T05:00:00+09:00",
        **kwargs,
    )


def test_filter_programs_excludes_programs_without_broadcast_date() -> None:
    date_only = _program("S3", display_date="2026-12-01(火)", onair_date="20261201")
    programs = [_dated_program("S1"), _program("S2"), date_only]
    result = filter_programs(programs, search_text="", genre_label="", favorite_keys=())
    assert _site_ids(result) == ["S1"]


def test_filter_programs_without_conditions_returns_new_list() -> None:
    programs = [_dated_program("S1"), _dated_program("S2")]
    result = filter_programs(programs, search_text="", genre_label="", favorite_keys=())
    assert result == programs
    assert result is not programs


def test_filter_programs_all_genres_label_does_not_filter() -> None:
    programs = [_dated_program("S1", genre_labels=("語学",)), _dated_program("S2", genre_labels=("音楽",))]
    result = filter_programs(programs, search_text="", genre_label=ALL_GENRES_LABEL, favorite_keys=())
    assert _site_ids(result) == ["S1", "S2"]


def test_filter_programs_by_favorites() -> None:
    programs = [_dated_program("S1"), _dated_program("S2"), _dated_program("S3")]
    result = filter_programs(
        programs, search_text="", genre_label=FAVORITE_GENRE_LABEL, favorite_keys={"S3_01", "S1_01"}
    )
    assert _site_ids(result) == ["S1", "S3"]


def test_filter_programs_by_genre_label() -> None:
    programs = [
        _dated_program("S1", genre_labels=("語学",)),
        _dated_program("S2", genre_labels=("音楽", "語学")),
        _dated_program("S3", genre_labels=("音楽",)),
    ]
    result = filter_programs(programs, search_text="", genre_label="語学", favorite_keys=())
    assert _site_ids(result) == ["S1", "S2"]


def test_filter_programs_by_normalized_search_text() -> None:
    programs = [_dated_program("S1", title="English"), _dated_program("S2", corner_name="ＥＮＧＬＩＳＨ 講座"), _dated_program("S3")]
    result = filter_programs(programs, search_text="  english ", genre_label="", favorite_keys=())
    assert _site_ids(result) == ["S1", "S2"]


def test_filter_programs_combines_genre_and_search() -> None:
    programs = [
        _dated_program("S1", title="English", genre_labels=("語学",)),
        _dated_program("S2", title="English", genre_labels=("音楽",)),
        _dated_program("S3", title="French", genre_labels=("語学",)),
    ]
    result = filter_programs(programs, search_text="english", genre_label="語学", favorite_keys=())
    assert _site_ids(result) == ["S1"]


# --- genre_filter_values ---


def test_genre_filter_values_orders_nhk_genres_then_others() -> None:
    programs = [
        _program("S1", genre_labels=("語学", "独自ジャンル")),
        _program("S2", genre="music"),
        _program("S3"),
    ]
    assert genre_filter_values(programs) == [
        ALL_GENRES_LABEL,
        FAVORITE_GENRE_LABEL,
        "音楽",
        "語学",
        "独自ジャンル",
        UNCATEGORIZED_GENRE_LABEL,
    ]


def test_genre_filter_values_without_programs() -> None:
    assert genre_filter_values([]) == [ALL_GENRES_LABEL, FAVORITE_GENRE_LABEL, UNCATEGORIZED_GENRE_LABEL]


# --- sort_programs ---


def test_sort_programs_by_number_uses_order_map() -> None:
    programs = [_program("S1"), _program("S2"), _program("S3")]
    order_map: dict[str | None, int] = {"S1_01": 2, "S2_01": 1}
    # 取得順に無い番組は 0 として先頭に来る
    assert _site_ids(sort_programs(programs, ("no", False), order_map)) == ["S3", "S2", "S1"]
    assert _site_ids(sort_programs(programs, ("no", True), order_map)) == ["S1", "S2", "S3"]


def test_sort_programs_by_date_falls_back_to_onair_date() -> None:
    programs = [
        _program("S1", display_date="2024年5月3日"),
        _program("S2", onair_date="2024年5月1日"),
        _program("S3", display_date="日付不明"),
    ]
    assert _site_ids(sort_programs(programs, ("date", False), {})) == ["S3", "S2", "S1"]
    assert _site_ids(sort_programs(programs, ("date", True), {})) == ["S1", "S2", "S3"]


def test_sort_programs_by_date_orders_same_day_by_time() -> None:
    """同じ日の番組は放送時刻順に並ぶ。日付だけの番組はその日の 0:00 として扱う。"""
    programs = [
        _program("S1", display_date="2026-12-15(火)", started_at="2026-12-15T06:00:03+09:00"),
        _program("S2", display_date="2026-12-14(月)", started_at="2026-12-15T04:00:03+09:00"),
        _program("S3", display_date="2026-12-15(火)"),
        _program("S4", display_date="2026-12-14(月)", started_at="2026-12-14T23:00:00+09:00"),
    ]
    assert _site_ids(sort_programs(programs, ("date", False), {})) == ["S4", "S3", "S2", "S1"]
    assert _site_ids(sort_programs(programs, ("date", True), {})) == ["S1", "S2", "S3", "S4"]


def test_sort_programs_by_title_prefers_display_title() -> None:
    programs = [
        _program("S1", title="c"),
        _program("S2", title="z", display_title="a"),
        _program("S3", title="b"),
    ]
    assert _site_ids(sort_programs(programs, ("title", False), {})) == ["S2", "S3", "S1"]


def test_sort_programs_unknown_column_returns_input() -> None:
    programs = [_program("S2"), _program("S1")]
    assert sort_programs(programs, ("unknown", False), {}) is programs


# --- toggle_sort_state ---


def test_toggle_sort_state_same_column_flips_order() -> None:
    assert toggle_sort_state(("date", False), "date") == ("date", True)
    assert toggle_sort_state(("date", True), "date") == ("date", False)


def test_toggle_sort_state_other_column_starts_ascending() -> None:
    assert toggle_sort_state(("date", True), "title") == ("title", False)


# --- episode_search_target ---


def test_episode_search_target_contains_date_time_and_duration() -> None:
    episode = _episode(
        "E1",
        title="Title",
        display_title="表示名",
        date="20240501",
        display_date="2024年5月1日",
        broadcast_time="午前6:00",
        duration_str="15分",
    )
    target = episode_search_target(episode)
    for part in ("title", "表示名", "20240501", "2024年5月1日", "午前6:00", "15分"):
        assert part in target


# --- filter_episodes ---


def test_filter_episodes_without_conditions_returns_input() -> None:
    episodes = [_episode("E1"), _episode("E2")]
    assert filter_episodes(episodes, search_text="", saved_only=False, saved_keys=set()) is episodes


def test_filter_episodes_by_search_text() -> None:
    episodes = [_episode("E1", title="Morning"), _episode("E2", title="Evening")]
    result = filter_episodes(episodes, search_text="ＭＯＲＮＩＮＧ", saved_only=False, saved_keys=set())
    assert _episode_ids(result) == ["E1"]


def test_filter_episodes_saved_only() -> None:
    episodes = [_episode("E1"), _episode("E2"), _episode("E3")]
    result = filter_episodes(episodes, search_text="", saved_only=True, saved_keys={"E3", "E1"})
    assert _episode_ids(result) == ["E1", "E3"]


def test_filter_episodes_combines_search_and_saved_only() -> None:
    episodes = [_episode("E1", title="Morning"), _episode("E2", title="Morning"), _episode("E3", title="Evening")]
    result = filter_episodes(episodes, search_text="morning", saved_only=True, saved_keys={"E2", "E3"})
    assert _episode_ids(result) == ["E2"]


# --- sort_episodes ---


def test_sort_episodes_by_saved_state() -> None:
    episodes = [_episode("E1"), _episode("E2"), _episode("E3")]
    assert _episode_ids(sort_episodes(episodes, ("saved", True), {"E2"})) == ["E2", "E1", "E3"]
    assert _episode_ids(sort_episodes(episodes, ("saved", False), {"E2"})) == ["E1", "E3", "E2"]


def test_sort_episodes_by_date_and_broadcast_time() -> None:
    episodes = [
        _episode("E1", display_date="2024年5月2日", broadcast_time="午前6:00"),
        _episode("E2", display_date="2024年5月1日", broadcast_time="午後1:00"),
        _episode("E3", display_date="2024年5月1日", broadcast_time="午前6:00"),
    ]
    assert _episode_ids(sort_episodes(episodes, ("date", False), set())) == ["E3", "E2", "E1"]


def test_sort_episodes_by_date_falls_back_to_timestamp() -> None:
    # 日付として読めない回は日時の文字列で並べ、どちらも読めない回より後に来る
    episodes = [
        _episode("E1", date="2024-05-02T06:00:00+09:00", display_date="不明"),
        _episode("E2", date="不明", display_date="不明"),
        _episode("E3", date="2024-05-01T06:00:00+09:00", display_date="不明"),
    ]
    assert _episode_ids(sort_episodes(episodes, ("date", False), set())) == ["E2", "E3", "E1"]


def test_sort_episodes_by_duration() -> None:
    episodes = [_episode("E1", duration_str="1時間"), _episode("E2", duration_str="15分"), _episode("E3")]
    assert _episode_ids(sort_episodes(episodes, ("duration", False), set())) == ["E3", "E2", "E1"]


def test_sort_episodes_by_title_prefers_display_title() -> None:
    episodes = [_episode("E1", title="c"), _episode("E2", title="z", display_title="a"), _episode("E3", title="b")]
    assert _episode_ids(sort_episodes(episodes, ("title", True), set())) == ["E1", "E3", "E2"]


def test_sort_episodes_unknown_column_returns_input() -> None:
    episodes = [_episode("E2"), _episode("E1")]
    assert sort_episodes(episodes, ("unknown", False), set()) is episodes
