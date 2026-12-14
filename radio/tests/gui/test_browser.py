import unittest
from collections import OrderedDict
from pathlib import Path
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from nhk_radio.gui.episode_view import SAVED_CELL_TEXT
from nhk_radio.gui.ui_settings import UiSettingsModel
from nhk_radio.types import Episode, Program


class TestGuiComprehensive(unittest.TestCase):
    def setUp(self):
        self.programs = [
            Program(
                title="番組A", display_title="番組A", site_id="SITE1", corner_id="01",
                url="http://example.com/1", genre="language", genre_label="語学講座",
                display_date="2024-04-15(月)"
            )
        ]
        self.output_dir = Path("/tmp/radio_test")

    def _create_mock_browser(self):
        with patch("nhk_radio.gui.browser.tk.Tk"), \
             patch("nhk_radio.gui.browser.tk.StringVar", return_value=MagicMock()), \
             patch("nhk_radio.gui.browser.tk.BooleanVar", return_value=MagicMock()), \
             patch("nhk_radio.gui.browser.tk.IntVar", return_value=MagicMock()), \
             patch("nhk_radio.gui.browser.ttk.Style"), \
             patch("nhk_radio.gui.theme_manager.config.load_ui_settings", return_value={}), \
             patch("nhk_radio.gui.browser.EpisodeGuiBrowser._apply_current_theme"), \
             patch("nhk_radio.gui.browser.EpisodeGuiBrowser._build_widgets"), \
             patch("nhk_radio.gui.browser.EpisodeGuiBrowser._populate_programs"), \
             patch("nhk_radio.gui.browser.EpisodeGuiBrowser._start_fetch_programs"):

            # 生成後に差し替える ThemeManager の代役
            tm_instance = MagicMock()
            tm_instance.ui_settings = UiSettingsModel(theme="light", font_size=11)
            tm_instance.settings = {}
            tm_instance.palette = {
                "bg": "white", "text": "black", "surface": "white",
                "row_odd": "gray", "dl_even": "blue", "dl_odd": "lightblue",
                "accent": "orange", "accent_soft": "lightorange", "border": "gray"
            }
            tm_instance.font_profile = {"ui_base": ("sans-serif", 12), "rowheight": 30}

            browser = EpisodeGuiBrowser(self.programs, self.output_dir)
            # _build_widgets を差し替えているため、ビューも代役にする
            browser.program_view = MagicMock()
            browser.episode_view = MagicMock()
            browser.settings_view = MagicMock()
            browser.root = MagicMock()
            browser.theme_manager = tm_instance
            return browser

    def test_styling_logic(self):
        browser = self._create_mock_browser()
        browser._save_ui_settings_from_screen()
        browser.theme_manager.save_settings.assert_called()

    def test_listing_logic(self):
        browser = self._create_mock_browser()
        browser.program_view = MagicMock()
        browser.program_view.generation = 1
        self.assertEqual(browser._program_key(self.programs[0]), "SITE1_01")
        browser.program_genre_filter_var.get.return_value = "すべて"
        browser.program_search_var.get.return_value = ""
        browser._apply_program_filters()
        self.assertIsNotNone(browser.filtered_programs)

    def test_downloads_ui_updates(self):
        browser = self._create_mock_browser()
        browser.activity_view = MagicMock()
        browser._update_download_row_progress("key1", percent=50.0, eta="10s")
        browser.activity_view.update_progress.assert_called_once_with(
            "key1", percent=50.0, eta="10s", status_text=None
        )

    def test_open_saved_folder_interaction(self):
        """「保存済」セルのクリックで再生する機能をテスト。"""
        browser = self._create_mock_browser()
        episode = Episode(id="ep1", title="E", display_title="E", date="2024", display_date="2024", broadcast_time="", duration_str="", url="")
        browser.episode_view.episodes_by_item = {"iid1": episode}
        browser.displayed_program = self.programs[0]

        with (
            patch.object(browser, "_tree_cell_from_event", return_value=("iid1", "#1", SAVED_CELL_TEXT)),
            patch.object(browser, "_play_episode_file") as play_file_mock,
        ):
            result = browser._on_episode_tree_click(MagicMock())
            self.assertEqual(result, "break")  # 再生で "break" を返す
            play_file_mock.assert_called_once_with("iid1")

    def test_build_widgets_full(self):
        # 非常に多くのパッチが必要なため、ネストを一段階に抑える
        patches = [
            patch("nhk_radio.gui.browser.tk.Tk"),
            patch("nhk_radio.gui.browser.tk.StringVar", return_value=MagicMock()),
            patch("nhk_radio.gui.browser.tk.BooleanVar", return_value=MagicMock()),
            patch("nhk_radio.gui.browser.tk.IntVar", return_value=MagicMock()),
            patch("nhk_radio.gui.browser.ttk.Style"),
            patch("nhk_radio.gui.build.ttk.Frame", return_value=MagicMock()),
            patch("nhk_radio.gui.build.ttk.Label"),
            patch("nhk_radio.gui.build.ttk.Button"),
            patch("nhk_radio.gui.build.ttk.Entry"),
            patch("nhk_radio.gui.build.ttk.Combobox"),
            patch("nhk_radio.gui.build.ttk.Treeview"),
            patch("nhk_radio.gui.build.ttk.Scrollbar"),
            patch("nhk_radio.gui.build.ttk.Checkbutton"),
            patch("nhk_radio.gui.build.ttk.Progressbar"),
            patch("nhk_radio.gui.build.ttk.Panedwindow"),
            patch("nhk_radio.gui.build.tk.Canvas"),
            # モックの root を親に本物の Toplevel を作ると停止するため、ダイアログもモックにする
            patch("nhk_radio.gui.build.tk.Toplevel"),
            patch("nhk_radio.gui.build.tk.Text"),
            patch("nhk_radio.gui.build.create_brand_logo"),
            patch("nhk_radio.gui.theme_manager.config.load_ui_settings", return_value={}),
            patch("nhk_radio.gui.browser.EpisodeGuiBrowser._apply_current_theme"),
            patch("nhk_radio.gui.browser.EpisodeGuiBrowser._refresh_treeview_theme"),
            patch("nhk_radio.gui.browser.EpisodeGuiBrowser._populate_programs"),
            patch("nhk_radio.gui.browser.EpisodeGuiBrowser._start_fetch_programs"),
        ]

        # 逐次的に適用してスタックオーバーフローを避ける
        from contextlib import ExitStack
        with ExitStack() as stack:
            for p in patches:
                stack.enter_context(p)

            browser = EpisodeGuiBrowser(self.programs, self.output_dir)
            self.assertIsNotNone(browser.root)

    def test_show_error_banner(self):
        """Test that _show_error_banner displays the banner with the given message."""
        browser = self._create_mock_browser()
        browser.episode_view = MagicMock()

        message = "テスト エラーメッセージ"
        browser._show_error_banner(message)

        browser.episode_view.show_error.assert_called_once_with(message)

    def test_hide_error_banner(self):
        """Test that _hide_error_banner hides the banner."""
        browser = self._create_mock_browser()
        browser.episode_view = MagicMock()

        browser._hide_error_banner()

        browser.episode_view.hide_error.assert_called_once()

    def test_finish_fetch_shows_error_banner_on_error(self):
        """Test that _finish_fetch displays error banner when error occurs."""
        browser = self._create_mock_browser()
        browser.episode_view = MagicMock()
        browser.status_var = MagicMock()
        browser._set_loading = MagicMock()
        browser._set_progress = MagicMock()
        browser._cached_episodes_for = MagicMock(return_value=[])
        browser._update_program_overview = MagicMock()
        browser._show_episodes = MagicMock()
        browser.episodes_cache = {}

        program = self.programs[0]
        # 取得対象の番組が選択中であること (通常フロー)
        browser.selected_program_key = browser._program_key(program)
        error = "API 接続エラー"

        browser._finish_fetch(program, [], "api", error)

        browser.episode_view.show_error.assert_called_once_with(f"取得に失敗しました: {error}")

    def test_finish_fetch_hides_error_banner_on_success(self):
        """Test that _finish_fetch hides error banner on success."""
        browser = self._create_mock_browser()
        browser.episode_view = MagicMock()
        browser.status_var = MagicMock()
        browser._set_loading = MagicMock()
        browser._set_progress = MagicMock()
        browser._update_program_overview = MagicMock()
        browser._show_episodes = MagicMock()
        browser.episodes_cache = OrderedDict()
        browser.episode_view.tree = MagicMock()

        program = self.programs[0]
        episodes = [
            Episode(
                id="EP001", title="エピソード1", display_title="エピソード1",
                date="2024-04-15", display_date="2024-04-15(月)",
                broadcast_time="10:00", duration_str="30:00", url="http://example.com/ep1"
            )
        ]

        browser.selected_program_key = browser._program_key(program)
        browser._finish_fetch(program, episodes, "api", None)

        browser.episode_view.hide_error.assert_called_once()


class BrowserMethodTest(unittest.TestCase):
    """Tk を使わず、代役の self で呼ぶブラウザのメソッド。"""

    def test_browser_start_residual_backup_cleanup(self):
        from nhk_radio.gui.browser import EpisodeGuiBrowser
        mock_self = MagicMock(spec=EpisodeGuiBrowser)
        mock_self.output_dir = Path("/tmp/dummy")
        mock_self.download_manager = MagicMock()
        mock_self.download_manager.get_active_program_dirs.return_value = {Path("/tmp/dummy/S_C")}

        with (
            patch("threading.Thread") as mock_thread,
            patch("nhk_radio.downloads.cleanup.cleanup_residual_backup_files") as mock_cleanup,
        ):
            EpisodeGuiBrowser._start_residual_backup_cleanup(mock_self)
            mock_thread.assert_called_once()
            target_fn = mock_thread.call_args[1]["target"]
            # ワーカーを実行して cleanup_residual_backup_files の呼び出しを確認
            target_fn()
            mock_cleanup.assert_called_once_with(
                Path("/tmp/dummy"),
                active_program_dirs={Path("/tmp/dummy/S_C")},
                min_age_seconds=10.0,
            )

    def test_episode_filter_change_debounce_and_clear(self):
        from nhk_radio.gui.listing.episodes import GuiEpisodeMixin
        mock_mixin = MagicMock(spec=GuiEpisodeMixin)
        mock_mixin.root = MagicMock()
        mock_mixin.root.after.return_value = 123
        mock_mixin.displayed_program = "PROG"
        mock_mixin.displayed_episodes = []
        mock_mixin._episode_search_timer = 999
        mock_mixin.episode_search_var = MagicMock()
        mock_mixin.episode_view = MagicMock()

        # _on_episode_filter_change: 前のタイマーがキャンセルされ新しいタイマーがセットされる
        GuiEpisodeMixin._on_episode_filter_change(mock_mixin)
        mock_mixin.root.after_cancel.assert_called_once_with(999)
        mock_mixin.root.after.assert_called_once_with(150, mock_mixin._apply_episode_filter)

        # _apply_episode_filter
        GuiEpisodeMixin._apply_episode_filter(mock_mixin)
        mock_mixin._render_episode_rows.assert_called_once_with("PROG", [], clear_selection=False)

        # _clear_episode_search
        mock_mixin.root.after_cancel.reset_mock()
        mock_mixin._episode_search_timer = 123
        res = GuiEpisodeMixin._clear_episode_search(mock_mixin)
        self.assertEqual(res, "break")
        mock_mixin.root.after_cancel.assert_called_once_with(123)
        mock_mixin.episode_search_var.set.assert_called_once_with("")
        mock_mixin.episode_view.search_entry.focus_set.assert_called_once()
