"""番組一覧 (選択、セル、検索欄の操作、お気に入り) のブラウザでのテスト。"""

import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.types import Episode
from tests.factories import SAMPLE_PROGRAMS, make_program
from tests.gui.helpers import BrowserTestCase


class BrowserProgramsTest(BrowserTestCase):
    """番組を選んだときのエピソード一覧との同期と、番組一覧の操作。"""

    def _select_program(self, index: int) -> None:
        self.browser._select_program_item(f"program-{index}")
        self.browser._on_program_select()

    # --- H1 / H2: 番組選択とエピソード一覧の同期 ---

    def test_on_program_select_shows_cached_episodes(self):
        """キャッシュがある番組を選ぶと、その番組の一覧が表示される。"""
        self.browser._cached_episodes_for = MagicMock(return_value=self.episodes)
        self._select_program(1)
        self.assertEqual(self.browser.displayed_program, self.programs[1])
        self.assertEqual(len(self.browser.episode_tree.get_children()), 2)
        self.assertIn("キャッシュから 2 件", self.browser.episode_message_var.get())

    def test_on_program_select_without_cache_clears_list(self):
        """キャッシュがない番組を選ぶと、前の番組の一覧を消して DL を無効化する。"""
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        self.browser._cached_episodes_for = MagicMock(return_value=None)
        self._select_program(1)
        self.assertEqual(self.browser.displayed_program, self.programs[1])
        self.assertEqual(self.browser.episode_tree.get_children(), ())
        self.assertTrue(self.browser.episode_view.download_button.instate(["disabled"]))
        self.assertIn("一覧を取得", self.browser.episode_message_var.get())
        self.assertNotIn("読み込み中", self.browser.selected_program_stats_var.get())

    def test_on_program_select_same_program_keeps_list(self):
        """表示中と同じ番組の再選択では一覧を描き直さない。"""
        self._select_program(0)
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        self.browser._cached_episodes_for = MagicMock(return_value=None)
        self._select_program(0)
        self.assertEqual(len(self.browser.episode_tree.get_children()), 2)
        self.browser._cached_episodes_for.assert_not_called()

    # --- F1: 番組一覧のセル選択 ---

    def test_program_tree_click_updates_selected_cell(self):
        """番組一覧のタイトルセルをクリックすると、選択セル欄が更新される。"""
        tree = self.browser.program_tree
        event = MagicMock(x=10, y=10)
        with (
            patch.object(tree, "identify", return_value="cell"),
            patch.object(tree, "identify_row", return_value="program-0"),
            patch.object(tree, "identify_column", return_value="#3"),
        ):
            self.browser._on_program_tree_click(event)
        self.assertEqual(self.browser.cell_selection.value_var.get(), "番組A")
        self.assertIn("番組一覧", self.browser.cell_selection.meta_var.get())

    def test_program_tree_click_other_column_is_ignored(self):
        """タイトル以外の列のクリックでは選択セル欄を変えない。"""
        tree = self.browser.program_tree
        event = MagicMock(x=10, y=10)
        with (
            patch.object(tree, "identify", return_value="cell"),
            patch.object(tree, "identify_row", return_value="program-0"),
            patch.object(tree, "identify_column", return_value="#2"),
        ):
            self.browser._on_program_tree_click(event)
        self.assertEqual(self.browser.cell_selection.value_var.get(), "")

    # --- Task 2: 番組検索クリア・更新ボタン & エピソード日時検索 ---

    def test_program_toolbar_clear_and_refresh_and_episode_date_search(self):
        """番組検索のクリア/更新と、エピソードの放送日・時刻・長さでの絞り込みが動く。"""
        self.browser.program_search_var.set("番組A")
        self.browser._apply_program_filters()
        self.assertEqual(len(self.browser.filtered_programs), 1)

        self.browser._clear_program_search()
        self.assertEqual(self.browser.program_search_var.get(), "")
        self.assertEqual(len(self.browser.filtered_programs), 2)

        with (
            patch("nhk_radio.cache.clear_program_cache") as clear_mock,
            patch.object(self.browser, "_start_fetch_programs") as fetch_mock,
        ):
            self.browser._refresh_program_list()
            clear_mock.assert_called_once_with()
            fetch_mock.assert_called_once_with(None)

            self.browser.loading = True
            self.browser._refresh_program_list()
            self.assertEqual(clear_mock.call_count, 1)

        ep1 = Episode(
            id="e1", title="朝の回", display_title="朝の回", date="20240415",
            display_date="2024-04-15(月)", broadcast_time="06:45", duration_str="15分0秒", url="",
        )
        ep2 = Episode(
            id="e2", title="夜の回", display_title="夜の回", date="20240416",
            display_date="2024-04-16(火)", broadcast_time="21:00", duration_str="30分0秒", url="",
        )
        for needle, expected_id in [("(月)", "e1"), ("06:45", "e1"), ("30分", "e2")]:
            self.browser.episode_search_var.set(needle)
            self.assertEqual([e.id for e in self.browser._sorted_episodes([ep1, ep2])], [expected_id])

    # --- Task 4: お気に入り番組 (★) ---

    def test_favorite_program_toggle_persists_prefixes_and_filters(self):
        """お気に入り登録/解除が保存・ツリー表示・★お気に入り絞り込みに反映される。"""
        import os

        from nhk_radio.gui.list_queries import FAVORITE_GENRE_LABEL

        with patch.dict(os.environ, {"NHK_RADIO_CONFIG_DIR": str(Path(self.tmp.name) / "cfg")}):
            self._select_program(0)
            self.assertEqual(self.browser.favorite_button_var.get(), "☆ お気に入り")
            self.browser._toggle_favorite_selected()

            self.assertEqual(self.browser.favorite_programs, ["S1_01"])
            self.assertEqual(self.browser.favorite_button_var.get(), "★ お気に入り済み")
            first_item = self.browser.program_tree.get_children()[0]
            self.assertTrue(str(self.browser.program_tree.item(first_item, "values")[2]).startswith("★ "))

            self.browser.program_genre_filter_var.set(FAVORITE_GENRE_LABEL)
            self.browser._apply_program_filters()
            self.assertEqual([p.site_id for p in self.browser.filtered_programs], ["S1"])

            self.browser.key_router.handle_shortcut(MagicMock(keysym="b", state=0, widget=self.browser.program_tree))
            self.assertEqual(self.browser.favorite_programs, [])
            self.assertEqual(self.browser.filtered_programs, [])
            self.assertEqual(self.browser.favorite_button_var.get(), "☆ お気に入り")


# ── 番組一覧の絞り込み、並べ替え、再描画 ─────────────────


def test_genre_filter_values_list_every_genre_between_fixed_entries(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """ジャンルの候補は「すべて」「★ お気に入り」、番組のジャンル、「未分類」の順に重複なく並ぶ。"""
    browser = make_browser()
    assert browser._program_genre_filter_values() == ["すべて", "★ お気に入り", "音楽", "語学", "未分類"]


def test_genre_filter_change_repopulates_programs(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """ジャンルを選び直すと、番組一覧を描き直す。"""
    browser = make_browser()
    with patch.object(browser, "_populate_programs") as populate:
        browser.program_genre_filter_var.set("音楽")
        browser._on_program_filter_change()
    populate.assert_called()


def test_program_with_multiple_genres_matches_each_genre(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """複数のジャンルを持つ番組は、どちらのジャンルでも絞り込める。"""
    program = make_program(
        1, title="ラジオ文芸館", genre="hobby", genre_label="新番組", genres=("hobby",), genre_labels=("新番組", "趣味/教養")
    )
    browser = make_browser([program, SAMPLE_PROGRAMS[1]])

    genres = browser._program_genre_filter_values()
    assert "新番組" in genres
    assert "趣味/教養" in genres
    assert genres[-1] == "未分類"

    browser.program_genre_filter_var.set("趣味/教養")
    browser._apply_program_filters()
    assert [p.title for p in browser.filtered_programs] == ["ラジオ文芸館"]


def test_genre_combobox_update_on_populate(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """番組を入れ替えて描き直すと、ジャンルの候補も入れ替わる。"""
    browser = make_browser()
    values = browser.program_view.genre_combo.cget("values")
    assert "音楽" in values
    assert values[-1] == "未分類"

    browser.programs = [SAMPLE_PROGRAMS[0]]
    browser._populate_programs()

    new_values = browser.program_view.genre_combo.cget("values")
    assert "音楽" in new_values
    assert "語学" not in new_values
    assert "すべて" in new_values
    assert new_values[-1] == "未分類"


def test_genre_combobox_not_reconfigured_when_values_unchanged(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """同じ候補を再設定しないことで、マウス選択中の状態を崩さない。"""
    browser = make_browser()
    with patch.object(browser.program_view.genre_combo, "configure") as configure:
        browser._update_program_genre_filter_values()
    configure.assert_not_called()


def test_populate_programs_preserves_last_selected_program(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """一時的に tree の選択が空でも、最後に選んだ番組へ戻る。"""
    browser = make_browser()
    second_id = browser.program_tree.get_children()[1]
    browser._select_program_item(second_id)
    browser.program_tree.selection_remove(browser.program_tree.selection())

    browser._populate_programs()

    assert browser.program_tree.selection() == (second_id,)


def test_populate_programs_chunk_cancels_stale(make_browser: Callable[..., EpisodeGuiBrowser], tk_root: tk.Tk) -> None:
    """チャンク挿入中に _populate_programs() が再度呼ばれると、古いチャンクは放棄される。"""
    browser = make_browser()
    browser.filtered_programs = list(SAMPLE_PROGRAMS) + [
        make_program(i, title=f"P{i}", display_date="2024-05-16(金)", corner_id=f"C{i}", url=f"http://ex.com/{i}",
                     genre="language")
        for i in range(51, 55)
    ]
    first_gen = browser.program_view.generation

    browser._populate_programs()
    assert browser.program_view.generation == first_gen + 1
    assert len(browser.program_tree.get_children()) > 0, "最初のチャンクは同期的に挿入される"

    second_gen = browser.program_view.generation
    browser.filtered_programs = list(SAMPLE_PROGRAMS)
    browser._populate_programs()
    assert browser.program_view.generation == second_gen + 1, "世代カウンタが増加する"

    tk_root.update()
    assert len(browser.program_tree.get_children()) == len(SAMPLE_PROGRAMS), "2 番目の結果だけが反映される"


@pytest.mark.parametrize(
    ("genre", "search", "expected"),
    [
        ("すべて", "", ["番組A", "番組B"]),
        ("音楽", "", ["番組A"]),
        ("語学", "", ["番組B"]),
        ("すべて", "A", ["番組A"]),
        ("すべて", "  B  ", ["番組B"]),
        ("すべて", "番組", ["番組A", "番組B"]),
        ("音楽", "A", ["番組A"]),
        ("音楽", "NotExist", []),
    ],
)
def test_apply_program_filters(make_browser: Callable[..., EpisodeGuiBrowser], genre: str, search: str, expected: list[str]) -> None:
    """ジャンルと検索語の組み合わせで番組を絞り込み、元の番組リストは変えない。"""
    browser = make_browser()
    browser.program_genre_filter_var.set(genre)
    browser.program_search_var.set(search)

    browser._apply_program_filters()

    assert [p.title for p in browser.filtered_programs] == expected
    assert browser.programs == list(SAMPLE_PROGRAMS)


@pytest.mark.parametrize(
    ("sort_state", "expected"),
    [
        (("no", False), ["番組A", "番組B"]),
        (("no", True), ["番組B", "番組A"]),
        (("date", False), ["番組A", "番組B"]),
        (("title", True), ["番組B", "番組A"]),
        (("unknown", False), ["番組B", "番組A"]),
    ],
)
def test_sorted_programs_follow_sort_state(
    make_browser: Callable[..., EpisodeGuiBrowser], sort_state: tuple[str, bool], expected: list[str]
) -> None:
    """番組の並べ替えは program_sort_state (列名と降順かどうか) に従い、知らない列なら渡した順のまま返す。"""
    browser = make_browser()
    browser.program_sort_state = sort_state

    sorted_programs = browser._sorted_programs([SAMPLE_PROGRAMS[1], SAMPLE_PROGRAMS[0]])

    assert [p.title for p in sorted_programs] == expected


def test_program_key_joins_site_and_corner(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """番組のキーは site_id と corner_id を _ でつなぐ。"""
    browser = make_browser()
    assert [browser._program_key(p) for p in SAMPLE_PROGRAMS] == ["S1_01", "S2_02"]


def test_remember_program_search_persists_history(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """検索語を確定すると、検索履歴に足して保存する。"""
    browser = make_browser()
    with patch.object(browser, "_persist_search_history") as persist:
        browser._remember_program_search("テスト検索")
    persist.assert_called_once()
    assert "テスト検索" in browser.program_search_history


def test_program_list_shows_latest_broadcast_datetime(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """番組一覧の日時の列は「放送日時」で、最新回の放送日時 (JST) を回一覧と同じ形式で表示する。"""
    program = make_program(1, display_date="2026-12-14(月)", started_at="2026-12-15T04:00:03+09:00")
    browser = make_browser([program, make_program(2, display_date="", started_at=None)])
    tree = browser.program_tree

    assert tree.heading("date", "text") == "放送日時"
    assert [tree.item(item_id, "values")[1] for item_id in tree.get_children()] == ["2026-12-15(火) 04:00"]  # 時刻のない番組は出さない

    browser.program_sort_state = ("date", True)
    browser.program_view.update_headings(browser.program_sort_state)
    assert tree.heading("date", "text") == "放送日時 ▲"


def test_program_overview_shows_latest_broadcast_datetime(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """番組概要にも最新回の放送日時を表示する。"""
    program = make_program(1, genre="music", started_at="2026-12-15T06:00:03+09:00")
    browser = make_browser([program])

    browser._update_program_overview(program)

    assert browser.selected_program_meta_var.get() == "音楽 / 放送 2026-12-15(火) 06:00 / ID S101"
