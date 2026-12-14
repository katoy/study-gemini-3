"""downloads/runner.py (yt-dlp のコマンドと子プロセスの実行) のテスト。"""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from nhk_radio import downloads
from nhk_radio.downloads import runner

# スレッド間の同期で待つ上限 (秒)。通常はすぐに通り、異常時だけテストを失敗させる
_THREAD_SYNC_TIMEOUT_SECONDS = 5.0


class RunnerTest(unittest.TestCase):
    """yt-dlp のコマンドの組み立て、進捗の読み取り、子プロセスの停止。"""

    def test_download_progress_formatters_and_command_builders(self):
        self.assertEqual(downloads.format_download_percent(None), "--%")
        self.assertEqual(downloads.format_download_percent(10.0), "10%")
        self.assertEqual(downloads.format_download_percent(10.26), "10.3%")
        self.assertEqual(downloads.format_download_eta("00:10"), "残り 00:10")
        self.assertEqual(downloads.format_download_eta(None), "残り --:--")
        self.assertEqual(runner._parse_yt_dlp_progress(""), (None, None, None))
        self.assertEqual(runner._parse_yt_dlp_progress("[ExtractAudio] Destination"), (100.0, None, "変換中..."))
        self.assertEqual(
            runner._parse_yt_dlp_progress("[download]  53.2% of 1.0MiB at 1MiB/s ETA 00:03"),
            (53.2, "00:03", "ダウンロード中..."),
        )
        self.assertEqual(
            runner._parse_yt_dlp_progress("[download]  100% of 1.0MiB at 1MiB/s"),
            (100.0, None, "変換中..."),
        )
        self.assertEqual(runner._parse_yt_dlp_progress("noise"), (None, None, None))
        self.assertIn("--newline", downloads.download_episode_command("https://e", Path("/tmp"), "%(title)s.%(ext)s"))
        self.assertIn(
            "--playlist-end",
            runner._yt_dlp_command("https://e", "x", audio_only=False, max_items=3),
        )
        self.assertIn("--no-playlist", runner._yt_dlp_command("https://e", "x", audio_only=False))
        # AES-128 暗号化 HLS の ffmpeg muxer 失敗を防ぐため --hls-use-mpegts が必須
        self.assertIn(
            "--hls-use-mpegts", downloads.download_episode_command("https://e", Path("/tmp"), "%(title)s.%(ext)s")
        )
        self.assertIn(
            "--hls-use-mpegts", runner._yt_dlp_command("https://e", "x", audio_only=True)
        )

    def test_download_episode_command_argv(self):
        """エピソード 1 件の保存で yt-dlp に渡すコマンドが、従来と同じであること。"""
        from nhk_radio.constants import YTDLP_CONCURRENT_FRAGMENTS, YTDLP_SOCKET_TIMEOUT

        fragments = ["--concurrent-fragments", str(YTDLP_CONCURRENT_FRAGMENTS), "--socket-timeout", str(YTDLP_SOCKET_TIMEOUT)]
        printing = ["--print", "after_move:filepath", "--progress"]
        self.assertEqual(
            downloads.download_episode_command("https://e/1", Path("/out/100%"), "t.%(ext)s"),
            [
                "yt-dlp", "--newline", "--hls-use-mpegts", *printing, *fragments,
                "-x", "--audio-format", "mp3", "--audio-quality", "0",
                "-o", "/out/100%%/t.%(ext)s", "--no-playlist", "--", "https://e/1",
            ],
        )
        self.assertEqual(
            downloads.download_episode_command("https://e/1", Path("/out"), "t.%(ext)s", False, force_overwrites=True),
            [
                "yt-dlp", "--newline", "--hls-use-mpegts", "--force-overwrites", *printing, *fragments,
                "-o", "/out/t.%(ext)s", "--no-playlist", "--", "https://e/1",
            ],
        )

    def test_yt_dlp_command_contains_concurrency_and_timeout_flags(self):
        """yt-dlp コマンドが HLS フラグメント並列化とソケットタイムアウトオプションを含む"""
        from nhk_radio.constants import YTDLP_CONCURRENT_FRAGMENTS, YTDLP_SOCKET_TIMEOUT

        cmd = runner._yt_dlp_command("https://e", "x", audio_only=False)
        self.assertIn("--concurrent-fragments", cmd)
        self.assertIn(str(YTDLP_CONCURRENT_FRAGMENTS), cmd)
        self.assertIn("--socket-timeout", cmd)
        self.assertIn(str(YTDLP_SOCKET_TIMEOUT), cmd)

    def test_run_yt_dlp_subprocess_timeout_returns_false(self):
        """yt-dlp プロセスがタイムアウトした場合 False を返す"""
        import subprocess
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen") as popen_mock,
            patch("nhk_radio.downloads.runner.logger")
        ):
            mock_process = popen_mock.return_value
            # 最初の wait() で TimeoutExpired、その後の wait() は成功（行 133 カバー）
            mock_process.wait.side_effect = [
                subprocess.TimeoutExpired("cmd", 120),
                0  # 2 回目の wait() は成功
            ]
            result = downloads.run_yt_dlp_subprocess(["test"])
            self.assertFalse(result)
            mock_process.kill.assert_called_once()
            self.assertEqual(mock_process.wait.call_count, 2)

    def test_run_yt_dlp_subprocess_with_cancel_event(self):
        """キャンセルイベントがセットされた場合、プロセスを terminate する"""
        import threading
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen") as popen_mock,
            patch("nhk_radio.downloads.runner.logger")
        ):
            mock_process = popen_mock.return_value
            # stdout ループをシミュレート：2 行目でキャンセルイベントをセット
            def mock_iter():
                cancel_event.set()
                yield "line1"
            mock_process.stdout = mock_iter()
            cancel_event = threading.Event()
            downloads.run_yt_dlp_subprocess(["test"], cancel_event=cancel_event)
            mock_process.terminate.assert_called_once()

    def test_run_yt_dlp_subprocess_exception_returns_false(self):
        """例外発生時に False を返す"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen", side_effect=RuntimeError("test error")),
            patch("nhk_radio.downloads.runner.logger")
        ):
            result = downloads.run_yt_dlp_subprocess(["test"])
            self.assertFalse(result)

    def test_run_yt_dlp_subprocess_wait_exception_cleanup(self):
        """wait() 中に例外が発生した場合、cleanup が実行される（行 137-139）。"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen") as popen_mock,
            patch("nhk_radio.downloads.runner.logger")
        ):
            mock_process = popen_mock.return_value
            mock_process.wait.side_effect = RuntimeError("wait error")
            result = downloads.run_yt_dlp_subprocess(["test"])
            self.assertFalse(result)
            # terminate と wait が呼ばれることを確認
            mock_process.terminate.assert_called()
            self.assertGreaterEqual(mock_process.wait.call_count, 1)

    def test_run_yt_dlp_subprocess_with_progress_callback(self):
        """進捗コールバックが呼ばれることをテスト"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen") as popen_mock,
            patch("nhk_radio.downloads.runner.logger")
        ):
            mock_process = popen_mock.return_value
            # yt-dlp のダウンロード進捗出力をシミュレート
            mock_process.stdout = ["[download]  10.0% of 100.00KiB at 50.00KiB/s ETA 00:01"]
            mock_process.wait.return_value = 0

            progress_calls = []
            def on_progress(percent, eta, status):
                progress_calls.append((percent, eta, status))

            result = downloads.run_yt_dlp_subprocess(["test"], on_progress=on_progress)
            self.assertTrue(result)
            self.assertTrue(any(call[0] == 10.0 for call in progress_calls))

    def test_run_yt_dlp_subprocess_without_progress_callback(self):
        """進捗コールバックなしでも正常に動作することをテスト（L121 カバレッジ）"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen") as popen_mock,
            patch("nhk_radio.downloads.runner.logger")
        ):
            mock_process = popen_mock.return_value
            mock_process.stdout = ["[download]  10.0% of 100.00KiB at 50.00KiB/s ETA 00:01"]
            mock_process.wait.return_value = 0

            # on_progress=None（デフォルト）で実行
            result = downloads.run_yt_dlp_subprocess(["test"])
            self.assertTrue(result)

    def test_run_yt_dlp_subprocess_popen_fails(self):
        """subprocess.Popen 呼び出し自体が失敗した場合、False を返す"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen", side_effect=OSError("fork failed")),
            patch("nhk_radio.downloads.runner.logger")
        ):
            result = downloads.run_yt_dlp_subprocess(["test"])
            self.assertFalse(result)

    def test_on_progress_callback_tuple_format_validation(self):
        """T-1: on_progress コールバックが (percent, eta, status) の 3-tuple を返すことを検証。"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen") as popen_mock,
            patch("nhk_radio.downloads.runner.logger")
        ):
            mock_process = popen_mock.return_value
            mock_process.stdout = ["[download]  10.0% of 100.00KiB at 50.00KiB/s ETA 00:01"]
            mock_process.wait.return_value = 0

            progress_calls = []
            def on_progress(percent, eta, status):
                # 3-tuple 形式の検証
                self.assertIsInstance(percent, (float, type(None)))
                self.assertIsInstance(eta, (str, type(None)))
                self.assertIsInstance(status, (str, type(None)))
                progress_calls.append((percent, eta, status))

            downloads.run_yt_dlp_subprocess(["test"], on_progress=on_progress)
            self.assertTrue(len(progress_calls) > 0, "on_progress が呼ばれていない")

    def test_run_yt_dlp_subprocess_cancel_watcher(self):
        """キャンセル済みなら、監視スレッドがプロセスを止める。"""
        import threading

        from nhk_radio.downloads import runner
        cancel_event = threading.Event()
        terminated = threading.Event()
        mock_proc = MagicMock()
        mock_proc.poll.return_value = None
        mock_proc.stdout = []
        mock_proc.terminate.side_effect = terminated.set

        def _wait_until_terminated(timeout=None):
            # 監視スレッドが terminate するまで本体の wait を止め、監視スレッドの処理を必ず通す
            self.assertTrue(terminated.wait(_THREAD_SYNC_TIMEOUT_SECONDS))
            return 0

        mock_proc.wait.side_effect = _wait_until_terminated
        with patch("subprocess.Popen", return_value=mock_proc):
            cancel_event.set()
            res = runner.run_yt_dlp_subprocess(["test"], cancel_event=cancel_event)
        self.assertFalse(res)
        mock_proc.terminate.assert_called_once_with()

    def test_run_yt_dlp_subprocess_on_process_and_watcher_timeout(self):
        """on_process にプロセスを渡し、未キャンセル時は監視スレッドが待機を繰り返す。"""
        import threading

        from nhk_radio.downloads import runner

        class _TimeoutEvent(threading.Event):
            """wait() を、待たずにタイムアウトしたものとして扱う Event。"""

            def wait(self, timeout: float | None = None) -> bool:
                return False

        watcher_saw_exit = threading.Event()
        polls = iter([None, None])

        def _poll():
            # 2 回は実行中、3 回目で終了を返す。終了を返したら監視スレッドは抜ける
            result = next(polls, 0)
            if result is not None:
                watcher_saw_exit.set()
            return result

        mock_proc = MagicMock()
        mock_proc.poll.side_effect = _poll
        mock_proc.wait.return_value = 0

        def _stdout_after_watcher():
            # 監視スレッドが待機のタイムアウトを 2 回経てプロセスの終了を見るまで、出力を終えない
            self.assertTrue(watcher_saw_exit.wait(_THREAD_SYNC_TIMEOUT_SECONDS))
            yield from ()

        mock_proc.stdout = _stdout_after_watcher()
        received = []
        with patch("subprocess.Popen", return_value=mock_proc):
            res = runner.run_yt_dlp_subprocess(
                ["test"], cancel_event=_TimeoutEvent(), on_process=received.append
            )
        self.assertTrue(res)
        self.assertEqual(received, [mock_proc])
        self.assertEqual(mock_proc.poll.call_count, 3)

    def test_run_yt_dlp_subprocess_on_output_path(self):
        from nhk_radio.downloads import runner
        captured = []
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 0
        mock_proc.wait.return_value = 0
        mock_proc.stdout = ["/path/to/downloaded.mp3\n"]
        with patch("subprocess.Popen", return_value=mock_proc):
            runner.run_yt_dlp_subprocess(["test"], on_output_path=captured.append)
            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0], Path("/path/to/downloaded.mp3"))

    def test_run_yt_dlp_subprocess_reports_only_paths_and_parsed_progress(self):
        """保存先はフォルダを含むパスの行だけ、進捗は解釈できた行だけを伝える。"""
        from nhk_radio.downloads import runner
        captured = []
        progress = []
        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_proc.stdout = [
            "downloaded.mp3\n",  # ファイル名だけの行は保存先として扱わない
            "[info] 情報\n",  # 進捗ではない行
            "[download]  50.0% of 1.00MiB ETA 00:10\n",
            "/path/to/downloaded.mp3\n",
        ]
        with patch("subprocess.Popen", return_value=mock_proc):
            res = runner.run_yt_dlp_subprocess(
                ["test"],
                on_progress=lambda *args: progress.append(args),
                on_output_path=captured.append,
            )
        self.assertTrue(res)
        self.assertEqual(captured, [Path("/path/to/downloaded.mp3")])
        self.assertEqual(progress, [(50.0, "00:10", "ダウンロード中...")])

    def test_terminate_process_on_windows_does_not_use_process_group(self):
        """Windows ではプロセスグループを使わず、terminate だけを呼ぶ。"""
        from types import SimpleNamespace

        from nhk_radio.downloads import runner
        process = MagicMock()
        with (
            patch.object(runner, "sys", SimpleNamespace(platform="win32")),
            patch("os.killpg") as killpg_mock,
        ):
            runner.terminate_process(process)
        killpg_mock.assert_not_called()
        process.terminate.assert_called_once_with()

    def test_run_yt_dlp_subprocess_on_windows_does_not_start_new_session(self):
        """Windows では start_new_session を渡さずに yt-dlp を起動する。"""
        from types import SimpleNamespace

        from nhk_radio.downloads import runner
        mock_proc = MagicMock()
        mock_proc.wait.return_value = 0
        mock_proc.stdout = []
        with (
            patch.object(runner, "sys", SimpleNamespace(platform="win32")),
            patch("subprocess.Popen", return_value=mock_proc) as popen_mock,
        ):
            self.assertTrue(runner.run_yt_dlp_subprocess(["test"]))
        self.assertNotIn("start_new_session", popen_mock.call_args.kwargs)

    def test_yt_dlp_command_with_max_items_has_no_no_playlist(self):
        """件数を指定したときは、--no-playlist を付けずに --playlist-end を付ける。"""
        from nhk_radio.downloads import runner
        cmd = runner._yt_dlp_command("https://e", "out.%(ext)s", audio_only=False, max_items=2)
        self.assertNotIn("--no-playlist", cmd)
        self.assertEqual(cmd[-6:], ["-o", "out.%(ext)s", "--playlist-end", "2", "--", "https://e"])

    def test_run_yt_dlp_subprocess_error_logging(self):
        from nhk_radio.downloads import runner
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 1
        mock_proc.wait.return_value = 1
        mock_proc.stdout = ["error message line 1\n"]
        with (
            patch("subprocess.Popen", return_value=mock_proc),
            patch("nhk_radio.downloads.runner.logger.error") as log_error,
        ):
            res = runner.run_yt_dlp_subprocess(["test"])
            self.assertFalse(res)
            log_error.assert_called_once()
            self.assertIn("error message line 1", log_error.call_args[0][0])

    def test_failure_reason_prefers_last_error_line(self):
        """失敗理由は最後の ERROR 行、無ければ終了コードになる (F4)。"""
        from nhk_radio.downloads.runner import _failure_reason
        lines = ["[info] x\n", "ERROR: first\n", "ERROR: [generic] HTTP Error 404\n", "done\n"]
        self.assertEqual(_failure_reason(lines, 1), "[generic] HTTP Error 404")
        self.assertEqual(_failure_reason(["ERROR:\n"], 1), "ERROR:")
        self.assertEqual(_failure_reason(["plain\n"], 2), "yt-dlp が終了コード 2 で終了しました")

    def test_run_yt_dlp_subprocess_reports_failure_reason(self):
        """終了コードが 0 以外なら on_error に理由を渡す。"""
        from nhk_radio.downloads import runner
        mock_proc = MagicMock()
        mock_proc.poll.return_value = 1
        mock_proc.wait.return_value = 1
        mock_proc.stdout = ["ERROR: Unsupported URL\n"]
        reasons: list[str] = []
        with patch("subprocess.Popen", return_value=mock_proc):
            self.assertFalse(runner.run_yt_dlp_subprocess(["test"], on_error=reasons.append))
        self.assertEqual(reasons, ["Unsupported URL"])

    def test_run_yt_dlp_subprocess_reports_timeout_and_exception(self):
        """タイムアウトと起動失敗でも on_error に理由を渡す。"""
        from nhk_radio.downloads import runner
        mock_proc = MagicMock()
        mock_proc.stdout = []
        mock_proc.wait.side_effect = [subprocess.TimeoutExpired("yt-dlp", 120), 0]
        reasons: list[str] = []
        with patch("subprocess.Popen", return_value=mock_proc):
            self.assertFalse(runner.run_yt_dlp_subprocess(["test"], on_error=reasons.append))
        with patch("subprocess.Popen", side_effect=OSError("not found")):
            self.assertFalse(runner.run_yt_dlp_subprocess(["test"], on_error=reasons.append))
        self.assertEqual(reasons, ["yt-dlp が応答しないため強制終了しました", "yt-dlp の実行エラー: not found"])

    def test_terminate_process_killpg(self):
        from nhk_radio.downloads import runner
        mock_proc = MagicMock()
        mock_proc.pid = 12345
        with (
            patch("sys.platform", "linux"),
            patch("os.getpgid", return_value=12345) as mock_getpgid,
            patch("os.killpg") as mock_killpg,
        ):
            runner.terminate_process(mock_proc)
            mock_getpgid.assert_called_once_with(12345)
            mock_killpg.assert_called_once()
            mock_proc.terminate.assert_called_once()

        # killpg が OSError を出しても terminate が呼ばれる
        mock_proc.reset_mock()
        with (
            patch("sys.platform", "darwin"),
            patch("os.getpgid", side_effect=ProcessLookupError),
        ):
            runner.terminate_process(mock_proc)
            mock_proc.terminate.assert_called_once()

    def test_build_yt_dlp_options_includes_progress_with_after_move(self):
        from nhk_radio.downloads import runner
        cmd = runner._yt_dlp_command("https://example.com", "/out/%(title)s.%(ext)s", audio_only=True, print_filepath=True)
        self.assertIn("--progress", cmd)
        self.assertIn("--print", cmd)
        self.assertIn("after_move:filepath", cmd)

    def test_run_yt_dlp_subprocess_terminates_child_on_keyboard_interrupt(self):
        from nhk_radio.downloads import runner
        process = MagicMock()
        process.stdout = iter(["start\n"])
        process.poll.return_value = None
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen", return_value=process),
            patch("nhk_radio.downloads.runner._parse_yt_dlp_progress", side_effect=KeyboardInterrupt),
            patch("nhk_radio.downloads.runner.terminate_process") as terminate_mock,
        ):
            with self.assertRaises(KeyboardInterrupt):
                runner.run_yt_dlp_subprocess(["yt-dlp"], on_progress=MagicMock())
            # Ctrl+C でも子プロセス (別セッション) を止めてから再送出すること (followup-4 2-2)
            terminate_mock.assert_called_once_with(process)
            process.wait.assert_called()

    def test_run_yt_dlp_subprocess_terminates_child_on_exception(self):
        from nhk_radio.downloads import runner
        process = MagicMock()
        process.stdout = iter(["start\n"])
        process.poll.return_value = None
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen", return_value=process),
            patch("nhk_radio.downloads.runner._parse_yt_dlp_progress", side_effect=RuntimeError("unexpected")),
            patch("nhk_radio.downloads.runner.terminate_process") as terminate_mock,
        ):
            result = runner.run_yt_dlp_subprocess(["yt-dlp"], on_progress=MagicMock())
            self.assertFalse(result)
            terminate_mock.assert_called_once_with(process)
            process.wait.assert_called()

    def test_run_yt_dlp_subprocess_keyboard_interrupt_before_process_created(self):
        from nhk_radio.downloads import runner
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            runner.run_yt_dlp_subprocess(["yt-dlp"])
