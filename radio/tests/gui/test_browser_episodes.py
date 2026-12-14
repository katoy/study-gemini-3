"""エピソード一覧 (選択、選択セル、並べ替え、削除、保存先フォルダ) のブラウザでのテスト。"""

import tempfile
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.gui.episode_view import SAVED_CELL_TEXT
from nhk_radio.types import Episode, Program
from tests.factories import SAMPLE_PROGRAMS, make_episode
from tests.gui.helpers import BrowserTestCase


class BrowserEpisodesTest(BrowserTestCase):
    """エピソード一覧の表示と操作。"""

    # --- H3 / H4: 自動選択と即 DL の抑止 ---

    def test_render_episode_rows_does_not_auto_select_first(self):
        """一覧表示直後は先頭行を自動選択しない。"""
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        self.assertEqual(self.browser.episode_tree.selection(), ())

    def test_filter_hiding_selection_does_not_move_to_first_row(self):
        """選択行が絞り込みで隠れても、先頭行へ選択を移さない。"""
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        second_id = self.browser.episode_tree.get_children()[1]
        self.browser.episode_tree.selection_set(second_id)
        self.browser._on_episode_selection_change()
        self.browser.episode_search_var.set("E1")
        self.browser._apply_episode_filter()
        self.assertEqual(len(self.browser.episode_tree.get_children()), 1)
        self.assertEqual(self.browser.episode_tree.selection(), ())

    # --- F3: 保存済みのみ表示中の削除 ---

    def test_delete_with_saved_only_filter_reapplies_filter(self):
        """「保存済みのみ」表示中に削除すると、一覧を絞り込み直す。"""
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        target = Path(self.tmp.name) / "ep.m4a"
        target.write_bytes(b"x")
        self.browser.episode_saved_only_var.set(True)
        self.browser._apply_episode_filter = MagicMock()
        self.browser._refresh_downloaded_column = MagicMock()
        with (
            patch("nhk_radio.downloads.find_episode_downloaded_path", return_value=target),
            patch("nhk_radio.downloads.remove_episode_from_manifest"),
            patch("nhk_radio.gui.listing.operations.messagebox.askyesno", return_value=True),
        ):
            self.browser._delete_episode_file("episode-0")
        self.assertFalse(target.exists())
        self.browser._apply_episode_filter.assert_called_once()

    # --- L2: 選択セル欄 ---

    def test_selected_cell_area_hidden_until_cell_click(self):
        """選択セル欄は普段は隠れ、セルをクリックしたときだけ表示される (L2)。"""
        area = self.browser.cell_selection.area
        self.assertFalse(area.grid_info())
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        self.browser.cell_selection.select(self.browser.episode_tree, "#4", "E1")
        self.assertTrue(area.grid_info())
        self.assertEqual(self.browser.cell_selection.value_var.get(), "E1")
        self.assertTrue(self.browser.cell_selection.copy_button.instate(["!disabled"]))

    def test_hide_selected_cell_area_clears_value(self):
        """✕ で閉じると値を消して欄を隠し、コピーも無効になる。"""
        self.browser.cell_selection._show("エピソード一覧 / タイトル", "E1")
        self.browser.cell_selection.hide()
        self.assertFalse(self.browser.cell_selection.area.grid_info())
        self.assertEqual(self.browser.cell_selection.value_var.get(), "")
        self.assertTrue(self.browser.cell_selection.copy_button.instate(["disabled"]))

    # --- L1: タイトル列 ---

    def test_episode_title_column_has_no_genre_suffix(self):
        """エピソードのタイトル列にジャンル表記を付けない。"""
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        first = self.browser.episode_tree.get_children()[0]
        self.assertEqual(self.browser.episode_tree.item(first, "values")[3], "E1")

    # --- B1: 「保存済みのみ」表示中の削除 ---

    def test_delete_episode_in_saved_only_removes_row_immediately_without_mock(self):
        """「保存済みのみ」表示中に削除すると、非同期判定完了前でも行の「保存済」が即座に更新される (B1)。"""
        from nhk_radio.downloads import program_output_dir

        prog = self.programs[0]
        p_dir = program_output_dir(Path(self.tmp.name), prog)
        p_dir.mkdir(parents=True, exist_ok=True)
        file1 = p_dir / "20240415_番組A_E1.mp3"
        file2 = p_dir / "20240415_番組A_E2.mp3"
        file1.write_text("x", encoding="utf-8")
        file2.write_text("x", encoding="utf-8")

        self.browser._show_episodes(prog, self.episodes, "loaded")
        self.browser.saved_episodes.apply(prog, {"ep1", "ep2"})
        self.browser.episode_saved_only_var.set(True)
        self.browser._apply_episode_filter()
        self.assertEqual(len(self.browser.episode_tree.get_children()), 2)

        with (
            patch("nhk_radio.gui.listing.operations.messagebox.askyesno", return_value=True),
            patch.object(self.browser, "_start_saved_keys_refresh"),
        ):
            # 2 件のうち 1 件を削除 → フィルタ中のツリーから即座に消える
            self.browser._delete_episode_file("episode-0")
            self.assertEqual(len(self.browser.episode_tree.get_children()), 1)
            self.assertEqual(self.browser.saved_episodes.keys, {"ep2"})
            self.assertTrue(self.browser.episode_saved_only_var.get())

            # 最後の 1 件を削除 → saved_only フィルタが解除され、「保存済」無しで全行表示に戻る
            self.browser._delete_episode_file("episode-0")
            self.assertFalse(self.browser.episode_saved_only_var.get())
            self.assertEqual(self.browser.saved_episodes.keys, set())
            self.assertEqual(len(self.browser.episode_tree.get_children()), 2)
            for iid in self.browser.episode_tree.get_children():
                self.assertNotIn(SAVED_CELL_TEXT, self.browser.episode_tree.item(iid, "values")[0])

        # 後続の非同期判定で空セットが返っても正しく整合する
        self.browser.episode_saved_only_var.set(True)
        self.browser.saved_episodes.apply(prog, set())
        self.assertFalse(self.browser.episode_saved_only_var.get())

    # --- B2: 放送日時ソート ---

    def test_sorted_episodes_by_date_uses_jst_display_date_and_broadcast_time(self):
        """エピソードと番組の日付ソートが JST 表示日付と放送時刻で並ぶ (B2)。"""
        ep_prev = Episode(
            id="p", title="前日", display_title="前日", date="20240414",
            display_date="2024-04-14(日)", broadcast_time="22:00", duration_str="", url="",
        )
        ep_morning = Episode(
            id="m", title="早朝", display_title="早朝", date="20240414",
            display_date="2024-04-15(月)", broadcast_time="06:45", duration_str="", url="",
        )
        ep_evening = Episode(
            id="e", title="夜", display_title="夜", date="20240415",
            display_date="2024-04-15(月)", broadcast_time="20:00", duration_str="", url="",
        )
        self.browser.episode_sort_state = ("date", False)
        self.assertEqual(
            self.browser._sorted_episodes([ep_evening, ep_morning, ep_prev]),
            [ep_prev, ep_morning, ep_evening],
        )
        self.browser.episode_sort_state = ("date", True)
        self.assertEqual(
            self.browser._sorted_episodes([ep_prev, ep_morning, ep_evening]),
            [ep_evening, ep_morning, ep_prev],
        )

        p1 = Program(title="P1", display_title="P1", display_date="2024-04-15(月)", site_id="S1", corner_id="01", url="U1")
        p2 = Program(title="P2", display_title="P2", display_date="2024年4月9日", site_id="S2", corner_id="02", url="U2")
        p3 = Program(title="P3", display_title="P3", display_date="----------(-)", site_id="S3", corner_id="03", url="U3")
        self.browser.program_sort_state = ("date", False)
        self.assertEqual(self.browser._sorted_programs([p1, p2, p3]), [p3, p2, p1])

    # --- B4 / S7: 旧フォルダ対応と外部シンボリックリンク拒否 ---

    def test_open_downloaded_episode_folder_supports_legacy_dir_and_rejects_outside_symlink(self):
        """旧保存先ディレクトリのフォルダを開き、保存先外を指すシンボリックリンクは拒否する (B4, S7)。"""
        import os
        import sys

        legacy_dir = Path(self.tmp.name) / "音楽" / "番組A"
        legacy_dir.mkdir(parents=True)
        (legacy_dir / "20240415_番組A_E1.mp3").write_text("x", encoding="utf-8")

        self.browser._show_episodes(self.programs[0], [self.episodes[0]], "loaded")
        with patch("nhk_radio.downloads.open_downloaded_folder", return_value=True) as open_mock:
            self.browser._open_downloaded_episode_folder("episode-0")
        open_mock.assert_called_once_with(legacy_dir)

        if sys.platform != "win32":
            from nhk_radio.downloads import program_output_dir

            with tempfile.TemporaryDirectory() as outside_tmp:
                outside_dir = Path(outside_tmp)
                symlink_dir = program_output_dir(Path(self.tmp.name), self.programs[1])
                os.symlink(outside_dir, symlink_dir)
                self.browser._show_episodes(self.programs[1], [self.episodes[0]], "loaded")
                with patch("nhk_radio.downloads.open_downloaded_folder") as open_mock:
                    self.browser._open_downloaded_episode_folder("episode-0")
                open_mock.assert_not_called()
                self.assertIn("保存先の外", self.browser.status_var.get())

    # --- Task 5 & 6: 未保存を選択 & 保存先を開く ---

    def test_select_unsaved_episodes_and_open_selected_program_folder(self):
        """未保存エピソードの一括選択（U キー）と保存先フォルダを開く機能が動作する。"""
        import os
        import sys

        from nhk_radio.downloads import program_output_dir

        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        self.browser.saved_episodes.apply(self.programs[0], {"ep1"})

        self.browser.key_router.handle_shortcut(MagicMock(keysym="u", state=0, widget=self.browser.episode_tree))
        self.assertEqual(self.browser._selected_episode_keys(), ("ep2",))
        self.assertIn("1 件を選択", self.browser.status_var.get())

        self.browser.saved_episodes.apply(self.programs[0], {"ep1", "ep2"})
        self.browser._select_unsaved_episodes()
        self.assertEqual(self.browser.episode_tree.selection(), ())
        self.assertIn("すべて保存済み", self.browser.status_var.get())

        with patch("nhk_radio.downloads.open_downloaded_folder", return_value=True) as open_mock:
            self.browser._open_selected_program_folder()
        open_mock.assert_called_once_with(Path(self.tmp.name))

        prog_dir = program_output_dir(Path(self.tmp.name), self.programs[0])
        prog_dir.mkdir(parents=True)
        with patch("nhk_radio.downloads.open_downloaded_folder", return_value=True) as open_mock:
            self.browser._open_selected_program_folder()
        open_mock.assert_called_once_with(prog_dir)

        if sys.platform != "win32":
            with tempfile.TemporaryDirectory() as outside_tmp:
                symlink_dir = program_output_dir(Path(self.tmp.name), self.programs[1])
                os.symlink(Path(outside_tmp), symlink_dir)
                self.browser._show_episodes(self.programs[1], self.episodes, "loaded")
                with patch("nhk_radio.downloads.open_downloaded_folder") as open_mock:
                    self.browser._open_selected_program_folder()
                open_mock.assert_not_called()
                self.assertIn("保存先の外", self.browser.status_var.get())


# ── エピソード一覧の再描画と並べ替え ─────────────────


def test_render_episode_rows_preserves_selected_episode(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """エピソード一覧の再描画後も、選択中のエピソードを保つ。"""
    browser = make_browser()
    program = SAMPLE_PROGRAMS[0]
    episodes = [
        make_episode("ep1", title="E1"),
        make_episode("ep2", title="E2", date="20240416", display_date="2024-04-16"),
    ]
    browser._show_episodes(program, episodes, "loaded")
    second_id = browser.episode_tree.get_children()[1]
    browser.episode_tree.selection_set(second_id)
    browser._on_episode_selection_change()
    browser.episode_tree.selection_remove(browser.episode_tree.selection())

    browser._render_episode_rows(program, episodes, clear_selection=False)

    assert browser.episode_tree.selection() == (second_id,)


def test_refresh_saved_only_state_does_not_reset_false_var(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """保存済みが無いときの更新で、不要な set(False) をしない。"""
    browser = make_browser()
    browser.episode_saved_only_var.set(False)
    browser.displayed_program = SAMPLE_PROGRAMS[0]
    browser.displayed_episodes = []

    # 保存状態はメモリ上のキャッシュだけで判断し、保存履歴は読み直さない (G13)
    with (
        patch("nhk_radio.gui.listing.episodes.get_downloaded_episode_keys") as keys_mock,
        patch.object(browser.episode_saved_only_var, "set") as set_mock,
    ):
        browser._refresh_saved_only_button_state()

    set_mock.assert_not_called()
    keys_mock.assert_not_called()


@pytest.mark.parametrize(("message", "count"), [("loading", 1), ("loaded", 1), ("cached", 1), ("error", 0)])
def test_show_episodes_sets_displayed_state_and_message(make_browser: Callable[..., EpisodeGuiBrowser], message: str, count: int) -> None:
    """表示した番組と回を覚えて一覧に描き、渡した文言を一覧の上に出す。"""
    browser = make_browser()
    episodes = [make_episode(f"e{index}") for index in range(count)]

    browser._show_episodes(SAMPLE_PROGRAMS[0], episodes, message)

    assert browser.displayed_program == SAMPLE_PROGRAMS[0]
    assert browser.displayed_episodes == episodes
    assert browser.episode_message_var.get() == message
    assert len(browser.episode_tree.get_children()) == count


def test_sorted_episodes_follow_sort_state(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """エピソードの並べ替えは episode_sort_state に従い、知らない列なら渡した順のまま、空なら空を返す。"""
    browser = make_browser()
    older = make_episode("e1")
    newer = make_episode("e2", date="20240416", display_date="2024-04-16")

    browser.episode_sort_state = ("date", True)
    assert browser._sorted_episodes([older, newer]) == [newer, older]

    browser.episode_sort_state = ("unknown", False)
    assert browser._sorted_episodes([older, newer]) == [older, newer]
    assert browser._sorted_episodes([]) == []
