import argparse
import importlib.util
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest

from nhk_radio import cli
from nhk_radio.types import Episode, Program
from tests.factories import make_episode


class CliHelpersTest(unittest.TestCase):
    def test_create_parser_has_all_arguments(self):
        """パーサーが期待されるすべての引数を定義しているか検証する"""
        parser = cli.create_parser()

        # 定義されているべき引数のチェック
        expected_args = {
            "url", "output_dir", "max_items", "keep_video", "clear_cache", "genre", "verbose"
        }
        actions = {a.dest for action in parser._actions for a in [action] if a.dest != "help"}
        for arg in expected_args:
            with self.subTest(arg=arg):
                self.assertIn(arg, actions, f"引数 '{arg}' がパーサーに定義されていません")

    def test_parser_actual_parsing(self):
        """モックを使わず、実際の文字列リストをパースして Namespace を検証する"""
        parser = cli.create_parser()

        # 1) フルオプション
        args = parser.parse_args(["http://test", "-o", "/tmp/out", "-n", "5", "--keep-video", "--verbose"])
        self.assertEqual(args.url, "http://test")
        self.assertEqual(args.output_dir, "/tmp/out")
        self.assertEqual(args.max_items, 5)
        self.assertTrue(args.keep_video)
        self.assertTrue(args.verbose)

        # 2) デフォルト値
        args = parser.parse_args([])
        self.assertEqual(args.output_dir, "./downloads")
        self.assertIsNone(args.max_items)
        self.assertFalse(args.clear_cache)

    def test_select_program_paths(self):
        programs = [
            Program(site_id="SITE", corner_id="01", title="番組A", display_title="番組A", display_date="2024-04-15(月)", url="U"),
        ]
        with patch("builtins.input", side_effect=["1"]):
            self.assertEqual(cli.select_program(programs), programs[0])

    def test_select_program_lists_latest_broadcast_datetime(self):
        """番組一覧には最新回の放送日時 (JST) を表示し、読めなければ表示日付に戻る。"""
        programs = [
            Program(
                site_id="S1", corner_id="01", title="番組A", display_title="番組A", display_date="2026-12-14(月)",
                url="U1", started_at="2026-12-15T04:00:03+09:00",
            ),
            Program(site_id="S2", corner_id="01", title="番組B", display_title="番組B", display_date="", url="U2"),
        ]
        with patch("builtins.input", side_effect=["0"]), patch("builtins.print") as print_mock:
            cli.select_program(programs)
        printed = [str(c.args[0]) for c in print_mock.call_args_list if c.args]
        self.assertIn("    1. [2026-12-15(火) 04:00] 番組A", printed)
        self.assertIn("    2. [----] 番組B", printed)

    def test_select_episodes_paths(self):
        episodes = [
            Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="2024-04-15(月)", broadcast_time="", duration_str="", url="U"),
        ]
        with patch("builtins.input", side_effect=["1"]):
            self.assertEqual(cli.select_episodes(episodes), episodes)

    def test_download_episode_logging(self):
        with (
            patch.object(cli, "download_episode_command", return_value=["ls"]),
            patch.object(cli.subprocess, "Popen") as popen_mock,
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            process = popen_mock.return_value
            process.stdout = []
            process.wait.return_value = 0
            cli.download_episode("http://url", Path("/tmp"), "tmpl")
            logger_mock.debug.assert_called_with("ダウンロード開始: http://url")

    def test_download_episode_reports_progress_and_newline(self):
        with (
            patch.object(cli, "download_episode_command", return_value=["ls"]),
            patch("nhk_radio.cli.run_yt_dlp_subprocess") as run_mock,
            patch.object(cli.sys.stdout, "write") as write_mock,
            patch.object(cli.sys.stdout, "flush") as flush_mock,
        ):
            def simulate_progress(cmd, on_progress, cancel_event=None, on_output_path=None):
                if on_progress:
                    on_progress(10.0, None, "downloading")
                return True
            run_mock.side_effect = simulate_progress
            self.assertTrue(cli.download_episode("http://url", Path("/tmp"), "tmpl"))
        write_mock.assert_any_call("\r  進捗:  10.0%")
        write_mock.assert_any_call("\n")
        self.assertGreaterEqual(flush_mock.call_count, 2)

    def test_download_episode_skips_small_progress_changes(self):
        """進捗の値が無いときや、前回から 1% 未満しか進んでいないときは表示を更新しない。"""
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "download_episode_command", return_value=["ls"]),
            patch("nhk_radio.cli.run_yt_dlp_subprocess") as run_mock,
            patch.object(cli.sys.stdout, "write") as write_mock,
            patch.object(cli.sys.stdout, "flush"),
        ):
            def simulate_progress(cmd, on_progress, on_output_path=None):
                on_progress(None, None, "変換中...")
                on_progress(10.0, None, "downloading")
                on_progress(10.5, None, "downloading")
                on_progress(11.0, None, "downloading")
                return True
            run_mock.side_effect = simulate_progress
            self.assertTrue(cli.download_episode("http://url", Path(tmp), "tmpl"))
        self.assertEqual(
            write_mock.call_args_list,
            [call("\r  進捗:  10.0%"), call("\r  進捗:  11.0%"), call("\n")],
        )

    def test_download_episode_cleans_up_process_on_unexpected_error(self):
        with (
            patch.object(cli, "download_episode_command", return_value=["ls"]),
            patch("nhk_radio.cli.run_yt_dlp_subprocess") as run_mock,
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            run_mock.return_value = False
            self.assertFalse(cli.download_episode("http://url", Path("/tmp"), "tmpl"))
            logger_mock.debug.assert_called_with("ダウンロード開始: http://url")

    def test_download_url_direct_success(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="D", display_date="----", url="U")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "resolve_program_from_url", return_value=program),
            patch.object(cli, "program_output_dir", return_value=Path(tmp) / "out"),
            patch.object(cli, "program_filename_template", return_value="t"),
            patch.object(cli, "program_download_command", return_value=["ls"]),
            patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(args=[], returncode=0)) as run_mock,
        ):
            self.assertEqual(cli.download_url_direct("http://url", Path("/tmp"), None, True), 0)
            # subprocess.run が呼ばれることと、正しいコマンドで呼ばれたことを確認
            run_mock.assert_called_once()
            cmd_args = run_mock.call_args[0][0]
            self.assertIn("ls", cmd_args)
            self.assertIsInstance(cmd_args, list)

    def test_download_url_direct_yt_dlp_argv(self):
        """番組の一括保存で yt-dlp に渡すコマンドが、件数の有無ごとに従来と同じであること。"""
        from nhk_radio.constants import YTDLP_CONCURRENT_FRAGMENTS, YTDLP_SOCKET_TIMEOUT

        program = Program(site_id="S", corner_id="01", title="P", display_title="D", display_date="----", url="U")
        common = [
            "yt-dlp", "--hls-use-mpegts",
            "--concurrent-fragments", str(YTDLP_CONCURRENT_FRAGMENTS),
            "--socket-timeout", str(YTDLP_SOCKET_TIMEOUT),
        ]
        audio = ["-x", "--audio-format", "mp3", "--audio-quality", "0"]
        cases = [
            (None, True, [*common, *audio, "-o", "OUT/t", "--no-playlist", "--", "U"]),
            (0, False, [*common, "-o", "OUT/t", "--no-playlist", "--", "U"]),
            (3, True, [*common, *audio, "-o", "OUT/t", "--playlist-end", "3", "--", "U"]),
        ]
        for max_items, audio_only, expected in cases:
            with (
                self.subTest(max_items=max_items, audio_only=audio_only),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(cli, "resolve_program_from_url", return_value=program),
                patch.object(cli, "program_output_dir", return_value=Path(tmp) / "out"),
                patch.object(cli, "program_filename_template", return_value="t"),
                patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(args=[], returncode=0)) as run_mock,
            ):
                self.assertEqual(cli.download_url_direct("http://url", Path(tmp), max_items, audio_only), 0)
                out = str(Path(tmp) / "out")
                cmd = [arg.replace(out, "OUT") for arg in run_mock.call_args.args[0]]
                self.assertEqual(cmd, expected)

    def test_download_url_direct_invalid_url(self):
        with patch.object(cli, "resolve_program_from_url", return_value=None):
            self.assertEqual(cli.download_url_direct("bad", Path("/tmp"), None, True), 1)

    def test_download_selected_episodes_with_skip(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="2024-04-15(月)", broadcast_time="", duration_str="", url="U")]
        with (
            patch.object(cli, "is_episode_downloaded", return_value=True),
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            # 戻り値は (完了件数, 失敗件数)。スキップはどちらにも数えない (L6)
            result = cli._download_selected_episodes(program, episodes, Path("/tmp"), audio_only=True)
            self.assertEqual(result, (0, 0))
            logger_mock.info.assert_any_call("スキップ: E1 (保存済み)")

    def test_download_selected_episodes_warns_when_history_sync_fails(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="2024-04-15(月)", broadcast_time="", duration_str="", url="U")]
        with (
            patch.object(cli, "is_episode_downloaded", return_value=False),
            patch.object(cli, "download_episode", return_value=True),
            patch.object(cli, "sync_episode_download_history", return_value=None),
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            result = cli._download_selected_episodes(program, episodes, Path("/tmp"), audio_only=True)
        self.assertEqual(result, (1, 0))
        logger_mock.warning.assert_called_with("ダウンロード履歴の記録に失敗: E1")

    def test_download_selected_episodes_cleans_up_on_keyboard_interrupt(self):
        """ダウンロード中に中断されたら、途中のファイルを片付けてから中断を伝える。"""
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="2024-04-15(月)", broadcast_time="", duration_str="", url="U")]
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            with (
                patch.object(cli, "is_episode_downloaded", return_value=False),
                patch.object(cli, "download_episode", side_effect=KeyboardInterrupt),
                patch.object(cli, "cleanup_partial_episode_files") as cleanup_mock,
                patch("nhk_radio.cli.logger") as logger_mock,
                self.assertRaises(KeyboardInterrupt),
            ):
                cli._download_selected_episodes(program, episodes, output_dir, audio_only=True)
        cleanup_mock.assert_called_once_with(output_dir, program, episodes[0])
        logger_mock.info.assert_called_with("ダウンロードが中断されました。")

    def test_interactive_cli_fallback_flow(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="2024-04-15(月)", broadcast_time="", duration_str="", url="U")]
        with (
            patch.object(cli, "select_program", return_value=program) as select_program_mock,
            patch.object(cli, "get_episode_list", return_value=(episodes, "net")) as get_episode_list_mock,
            patch.object(cli, "select_episodes", return_value=episodes) as select_episodes_mock,
            patch.object(cli, "_download_selected_episodes", return_value=(1, 0)) as download_mock,
            patch("builtins.print"),
        ):
            self.assertEqual(cli._interactive_cli_fallback([program], Path("/tmp"), audio_only=True), 0)
            # 各関数が正しい引数で呼ばれたことを確認
            select_program_mock.assert_called_once_with([program])
            get_episode_list_mock.assert_called_once_with(program)
            select_episodes_mock.assert_called_once_with(episodes)
            download_mock.assert_called_once_with(program, episodes, Path("/tmp"), audio_only=True)

    def test_run_cli_dispatch(self):
        # 正常系: --clear-cache
        args = argparse.Namespace(
            url=None, output_dir="/tmp", max_items=None,
            keep_video=False, clear_cache=True, genre=None, verbose=False
        )
        with patch.object(cli, "clear_all_cache", return_value=1):
            self.assertEqual(cli.run_cli(args), 0)

        # 正常系: URL指定
        args.clear_cache = False
        args.url = "http://test"
        with patch.object(cli, "download_url_direct", return_value=0) as direct_mock:
            self.assertEqual(cli.run_cli(args), 0)
            direct_mock.assert_called_once_with(
                "http://test",
                Path("/tmp"),
                None,
                audio_only=True,
                genre=None
            )

    def test_main_exit_code(self):
        """main が run_cli の戻り値を sys.exit に渡しているか検証する"""
        with (
            patch.object(cli, "create_parser"),
            patch.object(cli, "run_cli", return_value=42),
            self.assertRaises(SystemExit) as ctx
        ):
            cli.main()
        self.assertEqual(ctx.exception.code, 42)


class CliInteractiveTest(unittest.TestCase):
    """番組とエピソードの選択、対話モード、URL 指定のダウンロード。"""

    def test_select_program_cancel(self):
        programs = [Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")]
        with patch("builtins.input", side_effect=["0"]):
            self.assertIsNone(cli.select_program(programs))

    def test_select_program_url_input_success(self):
        programs = [Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")]
        target_program = Program(site_id="TARGET", corner_id="02", title="Target", display_title="Target", display_date="----", url="U")
        with (
            patch("builtins.input", side_effect=["u", "http://example.com"]),
            patch("nhk_radio.cli.url_to_program", return_value=target_program),
        ):
            self.assertEqual(cli.select_program(programs), target_program)

    def test_select_program_url_input_invalid_then_retry(self):
        programs = [Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")]
        # 1回目 'u' -> 無効なURL -> 再度入力を求められる -> '1' を入力
        with (
            patch("builtins.input", side_effect=["u", "bad-url", "1"]),
            patch("nhk_radio.cli.url_to_program", return_value=None),
            patch("builtins.print") as print_mock,
        ):
            self.assertEqual(cli.select_program(programs), programs[0])
            print_mock.assert_any_call("  URL の形式が正しくありません: bad-url")

    def test_select_program_invalid_input_then_retry(self):
        programs = [Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")]
        # 数字以外、範囲外、最後に正しい番号
        with patch("builtins.input", side_effect=["abc", "99", "1"]):
            self.assertEqual(cli.select_program(programs), programs[0])

    def test_select_episodes_no_episodes(self):
        with patch("builtins.print") as print_mock:
            self.assertIsNone(cli.select_episodes([]))
            print_mock.assert_any_call("  利用可能なエピソードがありません。")

    def test_select_episodes_cancel(self):
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="")]
        with patch("builtins.input", side_effect=["0"]):
            self.assertIsNone(cli.select_episodes(episodes))

    def test_select_episodes_with_meta(self):
        episodes = [
            Episode(
                id="ep1",
                title="E1",
                display_title="E1",
                date="20240415",
                display_date="20240415",
                broadcast_time="10:00",
                duration_str="15:00",
                url=""
            )
        ]
        with patch("builtins.input", side_effect=["1"]):
            self.assertEqual(cli.select_episodes(episodes), [episodes[0]])

    def test_select_episodes_all(self):
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="")]
        with patch("builtins.input", side_effect=["a"]):
            self.assertEqual(cli.select_episodes(episodes), episodes)

    def test_select_episodes_multiple(self):
        episodes = [
            Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url=""),
            Episode(id="ep2", title="E2", display_title="E2", date="20240416", display_date="20240416", broadcast_time="", duration_str="", url=""),
            Episode(id="ep3", title="E3", display_title="E3", date="20240417", display_date="20240417", broadcast_time="", duration_str="", url=""),
        ]
        with patch("builtins.input", side_effect=["1, 3"]):
            selected = cli.select_episodes(episodes)
            self.assertEqual(len(selected), 2)
            self.assertEqual(selected[0].id, "ep1")
            self.assertEqual(selected[1].id, "ep3")

    def test_select_episodes_invalid_then_retry(self):
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="")]
        # 数字以外、範囲外、最後に正しい番号
        with (
            patch("builtins.input", side_effect=["xyz", "5", "1"]),
            patch("builtins.print") as print_mock,
        ):
            self.assertEqual(cli.select_episodes(episodes), [episodes[0]])
        print_mock.assert_any_call("  数字を入力してください。")
        print_mock.assert_any_call("  5 は範囲外です (1〜1)。")

    def test_download_selected_episodes_failure(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="U")]
        with (
            patch.object(cli, "is_episode_downloaded", return_value=False),
            patch.object(cli, "download_episode", return_value=False),
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            # 戻り値は (完了件数, 失敗件数) (L6)
            result = cli._download_selected_episodes(program, episodes, Path("/tmp"), audio_only=True)
            self.assertEqual(result, (0, 1))
            logger_mock.error.assert_called_with("失敗: E1")

    def test_interactive_cli_fallback_no_program(self):
        with patch.object(cli, "select_program", return_value=None):
            cli._interactive_cli_fallback([], Path("/tmp"), audio_only=True)

    def test_interactive_cli_fallback_fetch_error(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        with (
            patch.object(cli, "select_program", return_value=program),
            patch.object(cli, "get_episode_list", side_effect=RuntimeError("error")),
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            self.assertEqual(cli._interactive_cli_fallback([program], Path("/tmp"), audio_only=True), 1)
        logger_mock.error.assert_any_call("エピソード一覧を取得できませんでした: error")

    def test_interactive_cli_fallback_no_selection(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="U")]
        with (
            patch.object(cli, "select_program", return_value=program),
            patch.object(cli, "get_episode_list", return_value=(episodes, "net")),
            patch("builtins.input", return_value="0"),
            patch("builtins.print") as print_mock,
        ):
            cli._interactive_cli_fallback([program], Path("/tmp"), audio_only=True)
            print_mock.assert_any_call("終了します。")

    def test_interactive_mode_gui_fallback(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        with (
            patch.object(cli, "browse_programs", side_effect=RuntimeError("GUI Error")),
            patch.object(cli, "fetch_program_list", return_value=[program]),
            patch.object(cli, "_interactive_cli_fallback") as fallback_mock,
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            cli.interactive_mode(Path("/tmp"), genre="music")
            logger_mock.warning.assert_called_with("GUI を起動できませんでした: GUI Error")
            # 非同期化により browse_programs が先に呼ばれる
            fallback_mock.assert_called_once()

    def test_interactive_mode_gui_success(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episodes = [Episode(id="ep1", title="E1", display_title="E1", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="U")]
        with (
            patch.object(cli, "browse_programs", return_value=(program, episodes)),
            patch.object(cli, "_download_selected_episodes", autospec=True, return_value=(1, 0)) as download_mock,
        ):
            self.assertEqual(cli.interactive_mode(Path("/tmp")), 0)
            download_mock.assert_called_once_with(program, episodes, Path("/tmp"), audio_only=True)

    def test_interactive_mode_sets_tk_silence_deprecation_on_darwin(self):
        with (
            patch.object(cli.sys, "platform", "darwin"),
            patch.dict(cli.os.environ, {}, clear=True),
            patch.object(cli, "browse_programs", return_value=(None, None)),
        ):
            cli.interactive_mode(Path("/tmp"))
            self.assertEqual(cli.os.environ["TK_SILENCE_DEPRECATION"], "1")

    def test_interactive_mode_no_programs(self):
        # GUI 起動に失敗し、フォールバックで番組が見つからないケース
        with (
            patch.object(cli, "browse_programs", side_effect=RuntimeError("GUI Fail")),
            patch.object(cli, "fetch_program_list", return_value=[]),
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            self.assertEqual(cli.interactive_mode(Path("/tmp")), 1)
        logger_mock.error.assert_called_with("番組が見つかりませんでした。")

    def test_download_url_direct_failure(self):
        program = Program(site_id="S", corner_id="01", title="P", display_title="D", display_date="----", url="U")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "resolve_program_from_url", return_value=program),
            patch.object(cli, "program_output_dir", return_value=Path(tmp) / "out"),
            patch.object(cli, "program_filename_template", return_value="t"),
            patch.object(cli, "program_download_command", return_value=["ls"]),
            patch.object(cli.subprocess, "run", return_value=subprocess.CompletedProcess(args=[], returncode=1)),
            patch("nhk_radio.cli.logger") as logger_mock,
        ):
            self.assertEqual(cli.download_url_direct("http://url", Path("/tmp"), None, True), 1)
        logger_mock.error.assert_any_call("エラー (終了コード: 1)")

    def test_run_cli_verbose(self):
        args = argparse.Namespace(
            url=None, output_dir="/tmp", max_items=None,
            keep_video=False, clear_cache=False, genre=None, verbose=True
        )
        with (
            patch("nhk_radio.cli.logging.basicConfig") as basicConfig_mock,
            patch.object(cli, "interactive_mode")
        ):
            cli.run_cli(args)
            basicConfig_mock.assert_called_once()
            call_args = basicConfig_mock.call_args[1]
            self.assertEqual(call_args["level"], cli.logging.DEBUG)


class CliErrorPathTest(unittest.TestCase):
    """入力の終わり、中断、失敗など、CLI の例外的な経路。"""

    def test_cli_select_episodes_empty(self):
        # cli.py: 68-69 (Empty episodes)
        with patch("builtins.print") as mock_print:
            self.assertIsNone(cli.select_episodes([]))
            mock_print.assert_called_with("  利用可能なエピソードがありません。")

    def test_cli_interactive_fallback_selected_none(self):
        # cli.py: 174-175 (selected is None)
        program = {"site_id": "S", "corner_id": "01", "title": "P", "display_title": "D"}
        with (
            patch.object(cli, "select_program", return_value=program),
            patch.object(cli, "get_episode_list", return_value=([], "cache")),
            patch.object(cli, "select_episodes", return_value=None),
            patch("builtins.print")
        ):
            cli._interactive_cli_fallback([program], Path("/tmp"), audio_only=True)

    def test_cli_interactive_mode_end(self):
        # cli.py: 199-200, 242
        program = {"site_id": "S", "corner_id": "01", "title": "P", "display_title": "D"}
        with (
            patch.object(cli, "fetch_program_list", return_value=[program]),
            patch.object(cli, "browse_programs", return_value=(None, None)),
            patch("nhk_radio.cli.logger")
        ):
            cli.interactive_mode(Path("/tmp"))

    def test_download_selected_episodes_success_path(self):
        # cli.py: 178-180 (successful download path)
        from nhk_radio.types import Episode, Program
        program = Program(
            title="P", display_title="P", display_date="----",
            site_id="S", corner_id="01", url="U",
        )
        episode = Episode(
            id="ep1", title="E", display_title="E",
            date="20240415", display_date="2024-04-15",
            broadcast_time="", duration_str="", url="https://e.com/ep1",
        )
        with (
            patch.object(cli, "is_episode_downloaded", return_value=False),
            patch.object(cli, "download_episode", return_value=True),
            patch.object(cli, "sync_episode_download_history", return_value=Path("/tmp/out.mp3")) as sync_mock,
            patch.object(cli, "program_output_dir", return_value=Path("/tmp")),
            patch.object(cli, "program_filename_template", return_value="%(id)s.%(ext)s"),
        ):
            result = cli._download_selected_episodes(
                program, [episode], Path("/tmp"), audio_only=True
            )
            self.assertEqual(result, (1, 0))
            sync_mock.assert_called_once()

    def test_download_episode_keyboard_interrupt(self):
        # cli.py: KeyboardInterrupt handling (M6: 再送出されること)
        with (
            patch.object(cli, "download_episode_command", return_value=["ls"]),
            patch("nhk_radio.cli.run_yt_dlp_subprocess", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            cli.download_episode("url", Path("/tmp"), "tmpl")

    def test_download_episode_general_exception(self):
        # downloads.py: run_yt_dlp_subprocess exception handling
        with (
            patch.object(cli, "download_episode_command", return_value=["ls"]),
            patch("nhk_radio.cli.run_yt_dlp_subprocess", return_value=False)
        ):
            res = cli.download_episode("url", Path("/tmp"), "tmpl")
            self.assertFalse(res)

    def test_download_url_direct_failure(self):
        # yt-dlp の終了コードをそのまま返す
        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "resolve_program_from_url", return_value=program),
            patch("subprocess.run", return_value=MagicMock(returncode=2)),
        ):
            self.assertEqual(cli.download_url_direct("url", Path(tmp), None, True), 2)

    def test_select_program_eof_error(self):
        with patch("builtins.input", side_effect=EOFError):
            self.assertIsNone(cli.select_program([]))

    def test_select_episodes_eof_error(self):
        from nhk_radio.types import Episode
        ep = Episode(id="1", title="T", display_title="T", date="20240101", display_date="D", broadcast_time="", duration_str="", url="U")
        with patch("builtins.input", side_effect=EOFError):
            self.assertIsNone(cli.select_episodes([ep]))

    def test_download_url_direct_timeout(self):
        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "resolve_program_from_url", return_value=program),
            patch("subprocess.run", side_effect=subprocess.TimeoutExpired("cmd", 3600)) as run_mock,
        ):
            self.assertEqual(cli.download_url_direct("url", Path(tmp), 2, True), 1)
            self.assertEqual(run_mock.call_args.kwargs["timeout"], 2 * cli.DOWNLOAD_TIMEOUT_PER_ITEM_SECONDS)

    def test_download_url_direct_file_not_found(self):
        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(cli, "resolve_program_from_url", return_value=program),
            patch("subprocess.run", side_effect=FileNotFoundError),
        ):
            self.assertEqual(cli.download_url_direct("url", Path(tmp), None, True), 1)


PROGRAM = Program(title="P", display_title="P", display_date="", site_id="S", corner_id="01", url="U")


# ── tkinter が無い環境 ─────────────────────────────


def test_cli_imports_without_tkinter() -> None:
    """tkinter が無くても cli を import でき、URL モードを使える。"""
    code = (
        "import sys\n"
        "sys.modules['tkinter'] = None\n"
        "import nhk_radio.cli as cli\n"
        "print(cli.browse_programs is None)\n"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "True"


def test_cli_module_sets_browse_programs_none_when_gui_import_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """GUI を import できないときは browse_programs を None にする。

    上の別プロセスのテストはカバレッジに数えられないため、同じプロセスで cli.py を
    別名のモジュールとして読み込み直して確かめる (本物の nhk_radio.cli は差し替えない)。
    """
    spec = importlib.util.spec_from_file_location("nhk_radio._cli_without_gui", cli.__file__)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    original_browse_programs = cli.browse_programs
    monkeypatch.setitem(sys.modules, "nhk_radio.gui", None)

    spec.loader.exec_module(module)

    assert module.browse_programs is None
    assert cli.browse_programs is original_browse_programs


def test_interactive_mode_without_gui_uses_cli_fallback(tmp_path: Path) -> None:
    """GUI を import できなかった環境では、対話モードは CLI のフォールバックで動く。"""
    with (
        patch.object(cli, "browse_programs", None),
        patch.object(cli, "fetch_program_list", return_value=[PROGRAM]),
        patch.object(cli, "_interactive_cli_fallback", return_value=0) as fallback_mock,
    ):
        assert cli.interactive_mode(tmp_path) == 0

    fallback_mock.assert_called_once()


# ── -n の検証 ───────────────────────────────────


@pytest.mark.parametrize("value", ["0", "-1", "abc"])
def test_max_items_rejects_non_positive(value: str, capsys: pytest.CaptureFixture[str]) -> None:
    """-n に 0 以下や整数でない値を渡すとエラーで終了する。"""
    parser = cli.create_parser()
    with pytest.raises(SystemExit) as exc_info:
        parser.parse_args(["https://example.com", "-n", value])

    assert exc_info.value.code == 2
    assert "1 以上の整数" in capsys.readouterr().err


def test_max_items_accepts_positive() -> None:
    """-n に 1 以上を渡すとそのまま使う。"""
    args = cli.create_parser().parse_args(["https://example.com", "-n", "3"])
    assert args.max_items == 3


# ── 対話モードの終了コード ──────────────────────────


def test_download_selected_episodes_counts_failures(tmp_path: Path) -> None:
    """完了件数と失敗件数を返す。保存済みでスキップした回はどちらにも数えない。"""
    episodes = [make_episode(episode_id, url=f"https://example.com/{episode_id}") for episode_id in ("ok", "ng", "skip")]

    def is_downloaded(_output_dir, _program, episode, *, audio_only):
        return episode.id == "skip"

    with (
        patch.object(cli, "is_episode_downloaded", side_effect=is_downloaded),
        patch.object(cli, "download_episode", side_effect=lambda url, *_a, **_k: url.endswith("ok")),
        patch.object(cli, "sync_episode_download_history", return_value=tmp_path / "ok.mp3"),
    ):
        assert cli._download_selected_episodes(PROGRAM, episodes, tmp_path, audio_only=True) == (1, 1)


@pytest.mark.parametrize(("failed", "expected_code"), [(0, 0), (2, 1)])
def test_interactive_mode_returns_exit_code(tmp_path: Path, failed: int, expected_code: int) -> None:
    """GUI で選んだ回のダウンロードに失敗があれば、終了コード 1 を返す。"""
    with (
        patch.object(cli, "browse_programs", return_value=(PROGRAM, [make_episode("e1")])),
        patch.object(cli, "_download_selected_episodes", return_value=(1, failed)),
    ):
        assert cli.interactive_mode(tmp_path) == expected_code


@pytest.mark.parametrize(("failed", "expected_code"), [(0, 0), (1, 1)])
def test_interactive_cli_fallback_returns_exit_code(tmp_path: Path, failed: int, expected_code: int) -> None:
    """CLI のフォールバックでも、失敗があれば終了コード 1 を返す。"""
    with (
        patch.object(cli, "select_program", return_value=PROGRAM),
        patch.object(cli, "get_episode_list", return_value=([make_episode("e1")], "network")),
        patch.object(cli, "select_episodes", return_value=[make_episode("e1")]),
        patch.object(cli, "_download_selected_episodes", return_value=(0, failed)),
    ):
        assert cli._interactive_cli_fallback([PROGRAM], tmp_path, audio_only=True) == expected_code


def test_run_cli_returns_interactive_exit_code(tmp_path: Path) -> None:
    """run_cli は対話モードの終了コードをそのまま返す。"""
    args = cli.create_parser().parse_args(["-o", str(tmp_path)])
    with patch.object(cli, "interactive_mode", return_value=1):
        assert cli.run_cli(args) == 1


# ── main を通した終了コード ─────────────────────────

VALID_URL = "https://www.nhk.or.jp/radio/ondemand/detail.html?p=S_01"


@pytest.mark.parametrize(("returncode", "expected_code"), [(0, 0), (3, 3)])
def test_main_exits_with_yt_dlp_code_in_url_mode(tmp_path: Path, returncode: int, expected_code: int) -> None:
    """URL モードでは、yt-dlp の終了コードがそのままプロセスの終了コードになる。"""
    completed: subprocess.CompletedProcess[bytes] = subprocess.CompletedProcess(args=[], returncode=returncode)
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", VALID_URL, "-o", str(tmp_path)]),
        patch.object(cli, "resolve_program_from_url", return_value=PROGRAM),
        patch.object(cli.subprocess, "run", return_value=completed),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == expected_code


@pytest.mark.parametrize("error", [subprocess.TimeoutExpired("yt-dlp", 1), FileNotFoundError("yt-dlp")])
def test_main_exits_with_1_when_yt_dlp_cannot_finish(tmp_path: Path, error: Exception) -> None:
    """yt-dlp がタイムアウトしたり見つからなかったりしたら、終了コード 1 で終わる。"""
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", VALID_URL, "-o", str(tmp_path)]),
        patch.object(cli, "resolve_program_from_url", return_value=PROGRAM),
        patch.object(cli.subprocess, "run", side_effect=error),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 1


def test_main_exits_with_1_for_invalid_url(tmp_path: Path) -> None:
    """NHK のものでない URL を渡すと、終了コード 1 で終わる。"""
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", "https://example.com/?p=S_01", "-o", str(tmp_path)]),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 1


@pytest.mark.parametrize(
    ("programs", "episode_error"),
    [([], None), ([PROGRAM], RuntimeError("network"))],
    ids=["no_programs", "episode_error"],
)
def test_main_exits_with_1_when_cli_fallback_cannot_fetch(
    tmp_path: Path, programs: list[Program], episode_error: Exception | None
) -> None:
    """GUI を起動できず、番組一覧やエピソード一覧を取れなければ、終了コード 1 で終わる。"""
    with (
        patch.object(sys, "argv", ["nhk_radio_dl.py", "-o", str(tmp_path)]),
        patch.object(cli, "browse_programs", side_effect=RuntimeError("GUI なし")),
        patch.object(cli, "fetch_program_list", return_value=programs),
        patch.object(cli, "select_program", return_value=PROGRAM),
        patch.object(cli, "get_episode_list", side_effect=episode_error),
        pytest.raises(SystemExit) as exc_info,
    ):
        cli.main()
    assert exc_info.value.code == 1


# ── 番号入力の解析と集計の文言 ───────────────────────


@pytest.mark.parametrize(("raw", "expected"), [("1", [0]), ("3,1", [2, 0]), (" 2 , 3 ", [1, 2]), ("2,2", [1, 1])])
def test_parse_episode_selection(raw: str, expected: list[int]) -> None:
    """カンマ区切りの番号を、入力の順に 0 始まりの位置へ変える。"""
    assert cli._parse_episode_selection(raw, 3) == expected


@pytest.mark.parametrize(
    ("raw", "message"),
    [("4", "4 は範囲外です (1〜3)。"), ("1,0", "0 は範囲外です (1〜3)。"), ("4,x", "4 は範囲外です (1〜3)。")],
)
def test_parse_episode_selection_rejects_out_of_range(raw: str, message: str) -> None:
    """範囲外の番号があれば、最初の 1 つを示す IndexError にする。"""
    with pytest.raises(IndexError) as exc_info:
        cli._parse_episode_selection(raw, 3)
    assert str(exc_info.value) == message


@pytest.mark.parametrize("raw", ["", "x", "1,x", "1,,2"])
def test_parse_episode_selection_rejects_non_numbers(raw: str) -> None:
    """数字でない部分があれば ValueError にする。"""
    with pytest.raises(ValueError):
        cli._parse_episode_selection(raw, 3)


def test_format_summary() -> None:
    """失敗があるときだけ失敗の件数を続ける。"""
    assert cli._format_summary(2, 0) == "完了: 2 件"
    assert cli._format_summary(1, 3) == "完了: 1 件 / 失敗: 3 件"


# ── 実際の保存先をマニフェストに記録する ─────────────────

EPISODE = make_episode("ep1", title="t", display_date="", url="https://example.com/ep1")


def test_download_episode_reports_output_path(tmp_path: Path) -> None:
    """CLI の download_episode は、yt-dlp が出力した保存先を on_output_path に渡す。"""
    reported: list[Path] = []
    output_dir = tmp_path / "out"
    saved = output_dir / "20240415_番組A_t.mp3"

    def fake_run(cmd, *, on_progress=None, on_output_path=None, **_kwargs):
        if on_output_path:
            on_output_path(saved)
        return True

    with patch.object(cli, "run_yt_dlp_subprocess", side_effect=fake_run):
        assert cli.download_episode("u", output_dir, "tmpl", on_output_path=reported.append)

    assert reported == [saved]


def test_download_selected_episodes_marks_reported_path(tmp_path: Path) -> None:
    """保存先が分かれば、名前のパターン照合に頼らずマニフェストに記録する (名前を詰めた回でも保存済みと分かる)。"""
    saved = tmp_path / "S_01" / "20240415_番組A_とても長い名前を詰めたもの.mp3"
    saved.parent.mkdir(parents=True)
    saved.write_text("x", encoding="utf-8")

    def fake_download(_url, _target, _tmpl, *, audio_only, on_output_path=None):
        if on_output_path:
            on_output_path(saved)
        return True

    with (
        patch.object(cli, "is_episode_downloaded", return_value=False),
        patch.object(cli, "download_episode", side_effect=fake_download),
        patch.object(cli, "mark_episode_downloaded") as mark_mock,
        patch.object(cli, "sync_episode_download_history") as sync_mock,
    ):
        assert cli._download_selected_episodes(PROGRAM, [EPISODE], tmp_path, audio_only=True) == (1, 0)

    mark_mock.assert_called_once_with(tmp_path, PROGRAM, EPISODE, saved)
    sync_mock.assert_not_called()
