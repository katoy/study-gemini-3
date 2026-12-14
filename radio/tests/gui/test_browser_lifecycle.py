"""ブラウザの起動時の配置と、終了の流れのテスト。"""

import tkinter as tk
from collections.abc import Callable
from unittest.mock import MagicMock, patch

from nhk_radio.gui.browser import EpisodeGuiBrowser
from tests.factories import SAMPLE_PROGRAMS
from tests.gui.helpers import BrowserTestCase


class BrowserLifecycleTest(BrowserTestCase):
    """起動時の列幅と仕切りの位置、終了するときの確認。"""

    # --- M3 / M4: 終了フロー ---

    def test_cancel_with_help_open_closes_app(self):
        """ヘルプを開いたままでも 1 回の操作で終了する。"""
        popup = MagicMock()
        popup.winfo_exists.return_value = True
        self.browser.help_dialog.popup = popup
        with patch.object(self.browser, "_destroy_root") as destroy:
            self.browser._cancel()
        popup.destroy.assert_called_once()
        destroy.assert_called_once()

    def test_cancel_with_running_download_declined_keeps_app(self):
        """DL 中に「いいえ」を選ぶと終了しない。"""
        with (
            patch.object(self.browser.activity_view, "has_running", return_value=True),
            patch("nhk_radio.gui.browser.messagebox.askyesno", return_value=False),
            patch.object(self.browser, "_destroy_root") as destroy,
        ):
            self.browser._cancel()
        self.browser.download_manager.cancel_all.assert_not_called()
        destroy.assert_not_called()

    def test_cancel_with_running_download_cancels_all_and_quits(self):
        """DL 中に「はい」を選ぶと、すべて中止してから終了する。"""
        self.browser.download_manager.is_active.return_value = False
        with (
            patch.object(self.browser.activity_view, "has_running", return_value=True),
            patch("nhk_radio.gui.browser.messagebox.askyesno", return_value=True),
            patch.object(self.browser, "_destroy_root") as destroy,
        ):
            self.browser._cancel()
        self.browser.download_manager.cancel_all.assert_called_once()
        destroy.assert_called_once()

    def test_destroy_after_downloads_stop_waits_while_active(self):
        """ワーカーが動いている間は終了を待ち、期限を過ぎたら終了する。"""
        self.browser.download_manager.is_active.return_value = True
        with (
            patch.object(self.browser, "_destroy_root") as destroy,
            patch.object(self.browser.root, "after") as after,
            patch("nhk_radio.gui.browser.time.monotonic", return_value=0.0),
        ):
            self.browser._destroy_after_downloads_stop(deadline=1.0)
            after.assert_called_once()
            destroy.assert_not_called()
            self.browser._destroy_after_downloads_stop(deadline=0.0)
            destroy.assert_called_once()

    # --- L4: 最小幅と列幅 ---

    def test_initial_column_widths_fit_minimum_window(self):
        """伸縮するタイトル列の初期幅を抑え、最小幅でも列の合計が一覧幅を超えにくくする。"""
        from nhk_radio.gui.episode_view import EPISODE_TITLE_COLUMN_WIDTH
        from nhk_radio.gui.program_view import PROGRAM_TITLE_COLUMN_WIDTH

        ep_tree, prog_tree = self.browser.episode_tree, self.browser.program_tree
        self.assertEqual(ep_tree.column("title", "width"), EPISODE_TITLE_COLUMN_WIDTH)
        self.assertTrue(ep_tree.column("title", "stretch"))
        self.assertEqual(prog_tree.column("title", "width"), PROGRAM_TITLE_COLUMN_WIDTH)
        # 最小幅 1040px で計測した一覧幅 (エピソード約 530px / 番組約 374px) に収まること
        self.assertLessEqual(sum(ep_tree.column(c, "width") for c in ("saved", "date", "duration", "title")), 520)
        self.assertLessEqual(sum(prog_tree.column(c, "width") for c in ("no", "date", "title")), 370)

    # --- L7: アクティビティパネルの初期高さ ---

    def test_initial_sash_set_once_with_ratio_cap(self):
        """初回レイアウト時だけ仕切りを設定し、高さは右側ペインの割合で上限を設ける。"""
        from nhk_radio.gui.activity_view import ACTIVITY_MAX_INITIAL_RATIO

        view = self.browser.activity_view
        view._initial_sash_bind_id = "bind-id"
        with (
            patch.object(view.parent, "winfo_height", return_value=1000),
            patch.object(view.frame, "winfo_reqheight", return_value=500),
            patch.object(view.parent, "sashpos") as sashpos,
            patch.object(view.parent, "unbind") as unbind,
        ):
            view._set_initial_sash()
            sashpos.assert_called_once_with(0, 1000 - int(1000 * ACTIVITY_MAX_INITIAL_RATIO))
            unbind.assert_called_once_with("<Configure>", "bind-id")
            self.assertIsNone(view._initial_sash_bind_id)

    def test_initial_sash_uses_requested_height_and_waits_for_layout(self):
        """要求高さが上限未満ならそのまま使い、未レイアウト (高さ 1) のときは何もしない。"""
        view = self.browser.activity_view
        view._initial_sash_bind_id = None
        with (
            patch.object(view.frame, "winfo_reqheight", return_value=170),
            patch.object(view.parent, "sashpos") as sashpos,
        ):
            with patch.object(view.parent, "winfo_height", return_value=1):
                view._set_initial_sash()
            sashpos.assert_not_called()
            with patch.object(view.parent, "winfo_height", return_value=1000):
                view._set_initial_sash()
            sashpos.assert_called_once_with(0, 830)


def test_initial_state(make_browser: Callable[..., EpisodeGuiBrowser]) -> None:
    """起動直後は番組一覧だけを持ち、絞り込み・選択・取得・ダウンロードの状態は既定値で始まる。"""
    browser = make_browser()

    assert browser.programs == list(SAMPLE_PROGRAMS)
    assert browser.filtered_programs == list(SAMPLE_PROGRAMS)
    assert browser.filtered_programs is not browser.programs
    assert browser.program_order_map == {"S1_01": 1, "S2_02": 2}
    assert browser.program_search_history == []
    assert browser.program_search_var.get() == ""
    assert browser.program_genre_filter_var.get() == "すべて"
    assert browser.episode_search_var.get() == ""
    assert browser.episode_saved_only_var.get() is False
    assert browser.status_var.get() == "番組を選択してください。"
    assert browser.fetch_button_var.get() == "一覧を取得"
    assert browser.program_fetch_queue.empty()
    assert browser.loading is False
    assert browser.ui_settings.theme == "light"
    assert browser.displayed_program is None
    assert browser.displayed_episodes == []
    assert browser.activity_view.rows == {}
    assert len(browser.episodes_cache) == 0


def test_help_not_shown_when_already_seen(make_browser: Callable[..., EpisodeGuiBrowser], tk_root: tk.Tk) -> None:
    """初めての起動ではヘルプを開く予約をし、見たことを記録した後の起動では予約しない。"""
    after = MagicMock()
    tk_root.after = after  # type: ignore[method-assign]

    def help_scheduled(browser: EpisodeGuiBrowser) -> bool:
        return any(len(c.args) > 1 and c.args[1] == browser.help_dialog.show for c in after.call_args_list)

    first = make_browser()
    assert help_scheduled(first)

    after.reset_mock()
    second = make_browser()
    assert not help_scheduled(second)
