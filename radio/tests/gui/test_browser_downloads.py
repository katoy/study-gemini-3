"""ダウンロードの開始とアクティビティ欄 (進捗、再試行、完了分の片付け) のブラウザでのテスト。"""

from unittest.mock import MagicMock, patch

from tests.factories import make_episode
from tests.gui.helpers import BrowserTestCase


class BrowserDownloadsTest(BrowserTestCase):
    """ダウンロードの開始の確認と、アクティビティ欄の行の扱い。"""

    def _prepare_download(self) -> None:
        self.browser._show_episodes(self.programs[0], self.episodes, "loaded")
        self.browser.episode_tree.selection_set(self.browser.episode_tree.get_children()[0])

    # --- H3 / H4: 自動選択と即 DL の抑止 ---

    def test_start_download_from_event_requires_confirmation(self):
        """Enter / ダブルクリック経由の DL は確認でキャンセルできる。"""
        self._prepare_download()
        event = MagicMock(keysym="Return", num=None)
        with (
            patch("nhk_radio.downloads.find_episode_downloaded_path", return_value=None),
            patch("tkinter.messagebox.askyesno", return_value=False) as ask,
        ):
            self.browser._start_download_selected(event)
        ask.assert_called_once()
        self.browser.download_manager.start_download.assert_not_called()

    def test_start_download_from_event_confirmed_starts(self):
        """確認で「はい」を選ぶと DL が始まる。"""
        self._prepare_download()
        event = MagicMock(keysym="Return", num=None)
        with (
            patch("nhk_radio.downloads.find_episode_downloaded_path", return_value=None),
            patch("tkinter.messagebox.askyesno", return_value=True),
        ):
            self.browser._start_download_selected(event)
        self.browser.download_manager.start_download.assert_called_once()

    def test_start_download_from_button_skips_confirmation(self):
        """ボタン / D キー (イベントなし) では確認を出さない。"""
        self._prepare_download()
        with (
            patch("nhk_radio.downloads.find_episode_downloaded_path", return_value=None),
            patch("tkinter.messagebox.askyesno") as ask,
        ):
            self.browser._start_download_selected()
        ask.assert_not_called()
        self.browser.download_manager.start_download.assert_called_once()

    # --- F4: 完了分をクリア ---

    def test_clear_finished_keeps_running_rows(self):
        """「完了分をクリア」は実行中の行だけを残す。"""
        view = self.browser.activity_view
        self.assertTrue(view.clear_finished_button.instate(["disabled"]))
        for episode in self.episodes:
            view.add(episode)
        running_key, done_key = list(view.rows)
        view.finish(done_key, "完了")
        self.assertFalse(view.clear_finished_button.instate(["disabled"]))
        view.clear_finished()
        self.assertEqual(list(view.rows), [running_key])
        self.assertTrue(view.clear_finished_button.instate(["disabled"]))

    def test_failed_download_row_offers_retry(self):
        """失敗した行には「再試行」ボタンが出て、押すと同じエピソードを再ダウンロードする。"""
        program, episode = self.programs[0], self.episodes[0]
        self.browser._add_download_row(program, episode)
        key = next(iter(self.browser.activity_view.rows))
        self.browser.download_result_queue.put(("failed_one", key, program, episode, None))
        self.browser.download_polling = True
        with (
            patch.object(self.browser.root, "after"),
            patch.object(self.browser.activity_view, "finish") as finish,
        ):
            self.browser._poll_download_result()
            _key, status, on_retry, _reason = finish.call_args.args
            self.assertEqual(status, "失敗")
            self.browser.activity_view.rows[key]["state"] = "done"
            on_retry()
        self.browser.download_manager.start_download.assert_called_once_with(program, episode)
        self.assertEqual(self.browser.activity_view.rows[key]["state"], "running")

    def test_failed_download_shows_reason(self):
        """失敗理由をステータスとアクティビティの行に表示する (F4)。"""
        program, episode = self.programs[0], self.episodes[0]
        self.browser._add_download_row(program, episode)
        key = next(iter(self.browser.activity_view.rows))
        self.browser.download_result_queue.put(("failed_one", key, program, episode, "HTTP Error 404"))
        self.browser.download_polling = True
        with patch.object(self.browser.root, "after"):
            self.browser._poll_download_result()
        self.assertEqual(self.browser.status_var.get(), "ダウンロード失敗: E1 (HTTP Error 404)")
        self.assertEqual(self.browser.activity_view.rows[key]["reason_var"].get(), "失敗理由: HTTP Error 404")

    def test_failed_download_without_reason(self):
        """理由が取れない失敗では理由を表示しない。"""
        program, episode = self.programs[0], self.episodes[0]
        self.browser._add_download_row(program, episode)
        key = next(iter(self.browser.activity_view.rows))
        self.browser.download_result_queue.put(("failed_one", key, program, episode, None))
        self.browser.download_polling = True
        with patch.object(self.browser.root, "after"):
            self.browser._poll_download_result()
        self.assertEqual(self.browser.status_var.get(), "ダウンロード失敗: E1")
        self.assertEqual(self.browser.activity_view.rows[key]["reason_var"].get(), "")

    def test_completed_download_row_offers_remove(self):
        """完了した行は従来どおり「削除」ボタンになる。"""
        view = self.browser.activity_view
        view.add(self.episodes[0])
        key = next(iter(view.rows))
        button = MagicMock()
        view.rows[key]["action_button"] = button
        self.browser._finish_download_row(key, "完了")
        self.assertEqual(button.configure.call_args.kwargs["text"], "削除")
        on_retry = MagicMock()
        view.finish(key, "失敗", on_retry)
        self.assertEqual(button.configure.call_args.kwargs, {"text": "再試行", "command": on_retry})

    def test_retry_download_skips_running_row(self):
        """実行中の行に対する再試行は何もしない。"""
        program, episode = self.programs[0], self.episodes[0]
        self.browser._add_download_row(program, episode)
        self.browser._retry_download(program, episode)
        self.browser.download_manager.start_download.assert_not_called()

    # --- Task 3: アクティビティ自動伸縮 & すべて中止ボタン ---

    def test_activity_view_compacts_when_empty_and_cancel_all_button_tracks_running(self):
        """ジョブ 0 件時は高さを畳み、追加で拡張し、すべて中止ボタンの有効/無効が連動する。"""
        from nhk_radio.gui.activity_view import JOBS_CANVAS_EMPTY_HEIGHT, JOBS_CANVAS_HEIGHT

        view = self.browser.activity_view
        view.canvas.configure.assert_any_call(height=JOBS_CANVAS_EMPTY_HEIGHT)
        self.assertTrue(view.cancel_all_button.instate(["disabled"]))

        view.canvas.configure.reset_mock()
        view.add(self.episodes[0])
        view.canvas.configure.assert_any_call(height=JOBS_CANVAS_HEIGHT)
        self.assertFalse(view.cancel_all_button.instate(["disabled"]))

        view.cancel_all_button.invoke()
        self.browser.download_manager.cancel_all.assert_called_once()

        key = next(iter(view.rows))
        view.finish(key, "中断")
        self.assertTrue(view.cancel_all_button.instate(["disabled"]))

        view.canvas.configure.reset_mock()
        view.clear_finished()
        view.canvas.configure.assert_any_call(height=JOBS_CANVAS_EMPTY_HEIGHT)

    # --- G11: 進捗表示 ---

    def test_activity_add_updates_summary(self):
        """ジョブ行を追加したら、概要の「実行中: N」を更新する。"""
        self.browser.activity_view.add(make_episode("e1"))
        self.assertEqual(self.browser.progress_text_var.get(), "実行中: 1 / 全体: 1")

        self.browser.activity_view.add(make_episode("e2"))
        self.assertEqual(self.browser.progress_text_var.get(), "実行中: 2 / 全体: 2")

    def test_fetch_episodes_does_not_overwrite_download_summary(self):
        """エピソード一覧の取得を始めても、ダウンロードの概要表示を " 0/1" で上書きしない。"""
        self.browser.activity_view.add(make_episode("e1"))
        self.browser.data_manager = MagicMock()
        self.browser._select_program_item("program-0")

        self.browser._start_fetch_selected()

        self.assertEqual(self.browser.progress_text_var.get(), "実行中: 1 / 全体: 1")
