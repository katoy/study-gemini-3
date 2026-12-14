import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nhk_radio import downloads
from nhk_radio.downloads import filesystem, runner
from nhk_radio.downloads import manifest as manifest_module
from nhk_radio.types import Episode, Program
from tests import _support  # noqa: F401

PROGRAM = Program(
    title="番組A",
    display_title="番組A",
    genre="language",
    genre_label="語学",
    site_id="SITE",
    corner_id="01",
    url="https://example.com/SITE_01",
    display_date="2024-04-15(月)",
)

EPISODE = Episode(
    id="ep-1",
    date="20240415",
    title="第1回",
    display_title="第1回",
    display_date="2024-04-15",
    broadcast_time="",
    duration_str="",
    url="https://example.com/ep1",
)


class DownloadHelpersTest(unittest.TestCase):
    def test_program_storage_helpers(self):
        output_dir = Path("/tmp/output")
        self.assertEqual(downloads.program_output_dir(output_dir, PROGRAM), output_dir / "SITE_01")
        self.assertEqual(filesystem._program_storage_id(Program(title="番/組", display_title="", display_date="", site_id="", corner_id="", url="")), "番_組")
        self.assertEqual(filesystem._program_storage_title(Program(title="", display_title="表示", display_date="", site_id="", corner_id="", url="")), "表示")
        self.assertEqual(
            filesystem._program_storage_titles(
                Program(title="A", display_title="A", site_id="SITE", corner_id="01", display_date="", url="")
            ),
            ["A", "SITE_01"],
        )

    def test_legacy_search_dirs(self):
        legacy_dirs = filesystem._legacy_program_output_dirs(Path("/tmp/out"), PROGRAM)
        self.assertIn(Path("/tmp/out/語学/番組A"), legacy_dirs)
        search_dirs = downloads.program_search_dirs(Path("/tmp/out"), PROGRAM)
        self.assertEqual(search_dirs[0], Path("/tmp/out/SITE_01"))

        multi_genre_program = Program(
            title="ラジオ文芸館",
            display_title="ラジオ文芸館",
            display_date="2024-04-15(月)",
            site_id="SITE2",
            corner_id="01",
            url="https://example.com/SITE2_01",
            genre="hobby",
            genre_label="新番組",
            genres=("hobby",),
            genre_labels=("新番組", "趣味/教養"),
        )
        multi_dirs = filesystem._legacy_program_output_dirs(Path("/tmp/out"), multi_genre_program)
        self.assertIn(Path("/tmp/out/新番組/ラジオ文芸館"), multi_dirs)
        self.assertIn(Path("/tmp/out/趣味_教養/ラジオ文芸館"), multi_dirs)

    def test_episode_identity_and_filename_templates(self):
        identity = filesystem._episode_output_identity(PROGRAM, EPISODE)
        self.assertEqual(
            (identity.program_titles, identity.episode_title, identity.episode_date),
            (("番組A", "SITE_01"), "第1回", "20240415"),
        )
        # エピソード名はファイル名が上限を超えないようバイト数で詰める (L5)
        # 日付は放送時刻があれば JST にする (L1)
        title_bytes = downloads.filesystem._episode_title_max_bytes("番組A")
        date_field = downloads.filesystem.FILENAME_DATE_FIELD
        self.assertEqual(
            downloads.program_filename_template(PROGRAM), f"{date_field}_番組A_%(title).{title_bytes}B.%(ext)s"
        )
        self.assertEqual(
            downloads.program_filename_template(PROGRAM, max_items=True),
            f"%(playlist_index)s_{date_field}_番組A_%(title).{title_bytes}B.%(ext)s",
        )
        self.assertEqual(downloads.episode_key(Episode(id="", date="20240415", title="第1回", display_title="", display_date="", broadcast_time="", duration_str="", url="")), "20240415:第1回")

    def test_load_download_manifest_handles_invalid_and_legacy_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            legacy_dir = output_dir / "語学" / "番組A"
            program_dir.mkdir(parents=True, exist_ok=True)
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (program_dir / ".downloaded.json").write_text("{bad", encoding="utf-8")
            (legacy_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {"ep-1": "20240415_番組A_第1回.mp3"}}),
                encoding="utf-8",
            )

            saved_paths = manifest_module._load_download_manifest(PROGRAM, output_dir)

        # 旧ディレクトリの相対パスは、旧ディレクトリを基準にした絶対パスになる (L3)
        self.assertEqual(saved_paths["ep-1"], str(legacy_dir / "20240415_番組A_第1回.mp3"))

    def test_episode_output_pattern_matching_and_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            preferred = program_dir / "20240415_番組A_第1回.mp3"
            other = program_dir / "001_20240415_番組A_第1回.m4a"
            partial = program_dir / "20240415_番組A_第1回.part"
            preferred.write_text("x", encoding="utf-8")
            other.write_text("x", encoding="utf-8")
            partial.write_text("x", encoding="utf-8")

            patterns = filesystem._episode_output_patterns(PROGRAM, EPISODE)
            self.assertIn("20240415_番組A_第1回.*", patterns)
            self.assertTrue(filesystem._episode_output_matches(preferred, filesystem._episode_output_identity(PROGRAM, EPISODE)))
            self.assertFalse(filesystem._episode_output_matches(partial, filesystem._episode_output_identity(PROGRAM, EPISODE)))
            self.assertEqual(filesystem._episode_output_candidates(program_dir, PROGRAM, EPISODE)[0], preferred)

    def test_episode_output_matches_when_sanitized_title_is_empty(self):
        """yt-dlp のサニタイズ結果が空でも、他の表記ゆれ候補で照合できる。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "20240415_番組A_第1回.mp3"
            path.write_text("x", encoding="utf-8")
            with patch("yt_dlp.utils.sanitize_filename", return_value=""):
                self.assertTrue(filesystem._episode_output_matches(path, filesystem._episode_output_identity(PROGRAM, EPISODE)))

    def test_episode_output_helpers_without_date_and_manifest_only_cases(self):
        episode = Episode(id="", title="第1回", display_title="第1回", date="", display_date="", broadcast_time="", duration_str="", url="")
        patterns = filesystem._episode_output_patterns(PROGRAM, episode)
        self.assertIn("番組A_第1回.*", patterns)

        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            nested = program_dir / "001_番組A_第1回.mp3"
            direct = program_dir / "番組A_第1回.mp3"
            nested.write_text("x", encoding="utf-8")
            direct.write_text("x", encoding="utf-8")
            self.assertTrue(filesystem._episode_output_matches(nested, filesystem._episode_output_identity(PROGRAM, episode)))
            wrong = program_dir / "other.mp3"
            wrong.write_text("x", encoding="utf-8")
            self.assertEqual(filesystem._episode_output_candidates(program_dir, PROGRAM, episode)[0], direct)
            self.assertFalse(filesystem._episode_output_matches(wrong, filesystem._episode_output_identity(PROGRAM, episode)))

        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            dated = program_dir / "20240415_番組A_第1回.mp3"
            mismatch = program_dir / "20240415_番組A_別回.mp3"
            dated.write_text("x", encoding="utf-8")
            mismatch.write_text("x", encoding="utf-8")
            self.assertFalse(filesystem._episode_output_matches(mismatch, filesystem._episode_output_identity(PROGRAM, EPISODE)))
            self.assertEqual(filesystem._episode_output_candidates(program_dir, PROGRAM, EPISODE), [dated])

        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            manifest_dir = output_dir / "SITE_01"
            manifest_dir.mkdir(parents=True, exist_ok=True)
            (manifest_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {}}), encoding="utf-8"
            )
            # 修正後: ファイルが実在しない場合は False を返す
            self.assertFalse(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE))
            self.assertIsNone(downloads.find_episode_downloaded_path(output_dir, PROGRAM, EPISODE))

        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = output_dir / "SITE_01"
            program_dir.mkdir(parents=True, exist_ok=True)
            found = program_dir / "20240415_番組A_第1回.mp3"
            found.write_text("x", encoding="utf-8")
            self.assertTrue(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE))
            self.assertEqual(downloads.find_episode_downloaded_path(output_dir, PROGRAM, EPISODE), found)

        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(downloads.find_episode_downloaded_path(Path(tmp), PROGRAM, EPISODE))

    def test_sync_primary_candidate_updates_manifest_when_relative_path_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            manifest_dir = output_dir / "SITE_01"
            manifest_dir.mkdir(parents=True, exist_ok=True)
            primary = manifest_dir / "20240415_番組A_第1回.mp3"
            primary.write_text("x", encoding="utf-8")
            (manifest_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {"ep-1": "old.mp3"}}),
                encoding="utf-8",
            )

            resolved = downloads.sync_episode_download_history(output_dir, PROGRAM, EPISODE)

            self.assertEqual(resolved, primary)
            manifest = json.loads((manifest_dir / ".downloaded.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["paths"]["ep-1"], "20240415_番組A_第1回.mp3")

    def test_episode_output_candidates_skips_duplicate_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            file_path = program_dir / "dup.mp3"
            file_path.write_text("x", encoding="utf-8")
            with (
                patch("nhk_radio.downloads.filesystem._episode_output_patterns", return_value=["*.mp3", "*.mp3"]),
                patch("nhk_radio.downloads.filesystem._episode_output_matches", return_value=True),
            ):
                candidates = filesystem._episode_output_candidates(program_dir, PROGRAM, EPISODE)
            self.assertEqual(candidates, [file_path])

    def test_mark_and_resolve_downloaded_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("dummy", encoding="utf-8")

            downloads.mark_episode_downloaded(output_dir, PROGRAM, EPISODE, file_path)

            self.assertTrue(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE))
            self.assertEqual(downloads.find_episode_downloaded_path(output_dir, PROGRAM, EPISODE), file_path)

    def test_mark_episode_downloaded_stores_absolute_path_outside_program_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            outside_path = Path(tmp) / "outside.mp3"
            outside_path.write_text("dummy", encoding="utf-8")

            downloads.mark_episode_downloaded(output_dir, PROGRAM, EPISODE, outside_path)

            manifest = json.loads((output_dir / "SITE_01" / ".downloaded.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["paths"]["ep-1"], str(outside_path))

    def test_list_cached_files_returns_empty_on_iterdir_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            filesystem._clear_file_scan_cache()
            with patch.object(Path, "iterdir", side_effect=OSError("denied")):
                result = filesystem._list_cached_files(target)
            self.assertEqual(result, ())

    def test_list_cached_files_returns_empty_on_stat_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp)
            filesystem._clear_file_scan_cache()
            with (
                patch.object(Path, "is_dir", return_value=True),
                patch("pathlib.Path.stat", side_effect=OSError("denied")),
            ):
                result = filesystem._list_cached_files(target)
            self.assertEqual(result, ())

    def test_cleanup_partial_episode_files_swallows_iterdir_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            # 例外が発生しても呼び出し元に伝播しないことを確認
            with patch.object(Path, "iterdir", side_effect=OSError("denied")):
                # OSError が伝播しないことを確認
                downloads.cleanup_partial_episode_files(output_dir, PROGRAM, EPISODE)

    def test_mark_episode_downloaded_returns_false_on_save_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("dummy", encoding="utf-8")

            # アトミック書き込みで tempfile.mkstemp をモック
            with (
                patch("tempfile.mkstemp", side_effect=OSError("disk full")),
                self.assertLogs("nhk_radio.downloads", level="WARNING") as logs,
            ):
                result = downloads.mark_episode_downloaded(output_dir, PROGRAM, EPISODE, file_path)
            self.assertFalse(result)
            self.assertTrue(any("ダウンロード履歴の保存に失敗" in m for m in logs.output))

    def test_find_episode_downloaded_path_supports_legacy_title_based_folder_and_saved_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            legacy_dir = output_dir / "語学" / "番組A"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            legacy_file = legacy_dir / "20240415_番組A_第1回.mp3"
            legacy_file.write_text("dummy", encoding="utf-8")

            resolved = downloads.find_episode_downloaded_path(output_dir, PROGRAM, EPISODE)
            self.assertEqual(resolved, legacy_file)

            manifest_dir = output_dir / "SITE_01"
            manifest_dir.mkdir(parents=True, exist_ok=True)
            (manifest_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {"ep-1": "saved.mp3"}}),
                encoding="utf-8",
            )
            saved = manifest_dir / "saved.mp3"
            saved.write_text("x", encoding="utf-8")
            legacy_file.unlink()
            self.assertEqual(downloads.find_episode_downloaded_path(output_dir, PROGRAM, EPISODE), saved)

            (manifest_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {"ep-1": "missing.mp3"}}),
                encoding="utf-8",
            )
            self.assertIsNone(downloads.find_episode_downloaded_path(output_dir, PROGRAM, EPISODE))

    def test_cleanup_partial_episode_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            partial = program_dir / "20240415_番組A_第1回.mp3.part"
            ytdl = program_dir / "20240415_番組A_第1回.mp3.ytdl"
            partial.write_text("partial", encoding="utf-8")
            ytdl.write_text("partial", encoding="utf-8")

            downloads.cleanup_partial_episode_files(output_dir, PROGRAM, EPISODE)

            self.assertFalse(partial.exists())
            self.assertFalse(ytdl.exists())

    def test_manifest_lock_is_shared_rlock(self):
        # 全番組で 1 つの RLock を共有する
        self.assertEqual(type(manifest_module._MANIFEST_LOCK).__name__, "RLock")

    def test_load_download_manifest_error(self):
        program = Program(site_id="SITE", corner_id="01", title="番組", display_title="番組", display_date="----", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            prog_dir = out / "SITE_01"
            prog_dir.mkdir()
            manifest = prog_dir / ".downloaded.json"
            manifest.write_text("{bad", encoding="utf-8")

            with patch("nhk_radio.downloads.manifest.logger") as logger_mock:
                paths = manifest_module._load_download_manifest(program, out)
                self.assertEqual(paths, {})
                logger_mock.debug.assert_called()

    def test_episode_output_patterns_no_date(self):
        program = Program(site_id="SITE", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episode = Episode(id="", title="E", display_title="E", date="", display_date="", broadcast_time="", duration_str="", url="")
        patterns = filesystem._episode_output_patterns(program, episode)
        self.assertIn("P_E.*", patterns)

    def test_episode_output_matches_edge_cases(self):
        program = Program(site_id="SITE", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episode = Episode(id="", title="E", display_title="E", date="20240415", display_date="20240415", broadcast_time="", duration_str="", url="")

        # タイトル不一致
        path = Path("20240415_OTHER_E.mp3")
        with patch("pathlib.Path.is_file", return_value=True):
            self.assertFalse(filesystem._episode_output_matches(path, filesystem._episode_output_identity(program, episode)))

    def test_episode_output_patterns_multi_title(self):
        program = Program(site_id="SITE", corner_id="01", title="P", display_title="D", display_date="----", url="U")
        episode = Episode(id="", title="E", display_title="E", date="2024", display_date="2024", broadcast_time="", duration_str="", url="")
        patterns = filesystem._episode_output_patterns(program, episode)
        self.assertIn("2024_P_E.*", patterns)
        self.assertIn("2024_D_E.*", patterns)

    def test_episode_output_matches_no_date_in_episode(self):
        program = Program(site_id="SITE", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episode = Episode(id="", title="E", display_title="E", date="", display_date="", broadcast_time="", duration_str="", url="")
        path = Path("P_E.mp3")
        with patch("pathlib.Path.is_file", return_value=True):
            self.assertTrue(filesystem._episode_output_matches(path, filesystem._episode_output_identity(program, episode)))

    def test_find_episode_downloaded_path_missing_file(self):
        program = Program(site_id="SITE", corner_id="01", title="P", display_title="P", display_date="----", url="U")
        episode = Episode(id="ep1", title="E", display_title="E", date="", display_date="", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            prog_dir = out / "SITE_01"
            prog_dir.mkdir()
            manifest = prog_dir / ".downloaded.json"
            manifest.write_text(json.dumps({"downloaded": ["ep1"], "paths": {"ep1": "missing.mp3"}}), encoding="utf-8")

            # マニフェストにはあるがファイルがない
            self.assertIsNone(downloads.find_episode_downloaded_path(out, program, episode))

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

    def test_is_episode_downloaded_false_when_nothing_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(downloads.is_episode_downloaded(Path(tmp), PROGRAM, EPISODE))

    def test_is_episode_downloaded_reflects_physical_file_deletion_regression(self):
        """Finderなどでファイルが消された場合に[済]マークが消えることを保証する回帰テスト"""
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)

            # 1. ファイルを作成し、ダウンロード済みとしてマーク
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("dummy", encoding="utf-8")
            downloads.mark_episode_downloaded(output_dir, PROGRAM, EPISODE, file_path)

            self.assertTrue(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE))

            # 2. 物理ファイルを削除
            file_path.unlink()

            # 3. 判定が False に戻ることを確認 (キャッシュクリアと実在確認の合わせ技)
            self.assertFalse(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE),
                             "物理ファイル削除後は、マニフェストに記録があっても False を返すべき")

    def test_is_episode_downloaded_cache_invalidation(self):
        """同一プロセス内でファイルが削除された際、キャッシュに邪魔されず検知できるか"""
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)

            # 命名規則に沿ったファイルを作成
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("x", encoding="utf-8")

            # 1回目の呼び出しでキャッシュが作成され、True が返るべき
            self.assertTrue(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE))

            # ファイル削除
            file_path.unlink()

            # 2回目の呼び出しでキャッシュが効いていると True になってしまうが、
            # 修正後は _clear_file_scan_cache() が呼ばれるため False になるはず
            self.assertFalse(downloads.is_episode_downloaded(output_dir, PROGRAM, EPISODE))

    def test_open_downloaded_folder_success_macos(self):
        """open_downloaded_folder() が macOS で正常に動作することをテスト。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            with patch("sys.platform", "darwin"), patch("subprocess.run") as run_mock:
                result = downloads.open_downloaded_folder(folder_path)
                self.assertTrue(result)
                run_mock.assert_called_once_with(["open", str(folder_path)], check=True)

    def test_open_downloaded_folder_success_windows(self):
        """open_downloaded_folder() が Windows で正常に動作することをテスト。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            with patch("sys.platform", "win32"), patch("subprocess.run") as run_mock:
                result = downloads.open_downloaded_folder(folder_path)
                self.assertTrue(result)
                run_mock.assert_called_once_with(["explorer", str(folder_path)], check=True)

    def test_open_downloaded_folder_success_linux(self):
        """open_downloaded_folder() が Linux で正常に動作することをテスト。"""
        with tempfile.TemporaryDirectory() as tmp:
            folder_path = Path(tmp)
            with patch("sys.platform", "linux"), patch("subprocess.run") as run_mock:
                result = downloads.open_downloaded_folder(folder_path)
                self.assertTrue(result)
                run_mock.assert_called_once_with(["xdg-open", str(folder_path)], check=True)

    def test_open_downloaded_folder_nonexistent(self):
        """open_downloaded_folder() が存在しないフォルダで False を返すことをテスト。"""
        nonexistent = Path("/nonexistent/path/12345")
        result = downloads.open_downloaded_folder(nonexistent)
        self.assertFalse(result)

    def test_open_downloaded_folder_command_error(self):
        """open_downloaded_folder() がコマンド失敗時に False を返すことをテスト。"""
        import subprocess
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch("sys.platform", "darwin"),
            patch("subprocess.run", side_effect=subprocess.CalledProcessError(1, "open")),
        ):
            folder_path = Path(tmp)
            result = downloads.open_downloaded_folder(folder_path)
            self.assertFalse(result)

    def test_remove_episode_from_manifest_not_found(self):
        """remove_episode_from_manifest() が存在しないエピソードで False を返すことをテスト。"""
        program = Program(site_id="S01", corner_id="C01", title="番組", url="", display_title="番組", display_date="2024-01-01", genre="", genre_label="")
        episode = Episode(id="e99", title="存在しないエピソード", display_title="存在しないエピソード", date="2024-01-01", display_date="2024-01-01", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            result = downloads.remove_episode_from_manifest(output_dir, program, episode)
            self.assertFalse(result)



    def test_run_yt_dlp_subprocess_popen_fails(self):
        """subprocess.Popen 呼び出し自体が失敗した場合、False を返す"""
        with (
            patch("nhk_radio.downloads.runner.subprocess.Popen", side_effect=OSError("fork failed")),
            patch("nhk_radio.downloads.runner.logger")
        ):
            result = downloads.run_yt_dlp_subprocess(["test"])
            self.assertFalse(result)

    def test_get_program_search_dirs_with_duplicate_genres(self):
        """重複した genre で program_search_dirs が重複をスキップすることをテスト"""
        program = PROGRAM
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            # 同じジャンルが複数回現れる場合でも、重複のディレクトリが追加されないことを確認
            # _legacy_program_output_dirs が重複を返すシナリオをシミュレート
            with patch("nhk_radio.downloads.filesystem._legacy_program_output_dirs") as mock_legacy:
                # 同じディレクトリを 2 回返す
                same_dir = Path(tmp) / "genre" / "title"
                mock_legacy.return_value = [same_dir, same_dir]
                result = downloads.program_search_dirs(output_dir, program)
                # primary + レガシー 1 件（2 番目の重複はスキップ）
                self.assertEqual(len(result), 2)  # primary + レガシー 1 件
                self.assertEqual(len(result), len(set(result)))  # 重複なし

    def test_legacy_program_output_dirs_duplicate_detection(self):
        """_legacy_program_output_dirs で重複パス検出をテスト（行 67）。"""
        program = PROGRAM
        with patch("nhk_radio.downloads.filesystem._program_genre_labels") as mock_labels:
            # _safe_name 処理を通すと同じ値になる異なるラベルを返す
            mock_labels.return_value = ("A", "A")  # 同じラベルを 2 回（_safe_name 後も同じ）
            dirs = filesystem._legacy_program_output_dirs(Path("/tmp"), program)
            # duplicate detection で、同じ (genre_dir, title_dir) 組み合わせは dict.fromkeys により 1 回だけ追加
            # genre_labels=["A","A"], titles=["番組A","SITE_01"] → 2×2 - 2 (重複) = 2 件
            self.assertEqual(len(dirs), 2)
            self.assertEqual(len(dirs), len(set(dirs)))  # 重複がない

    def test_load_download_manifest_stat_oserror(self):
        """マニフェスト path.stat() が OSError を発生させた場合、キャッシュから読み込み。"""
        program = PROGRAM
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            manifest_path = manifest_module._download_manifest_path(program, output_dir)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_data = {"paths": {"key1": "/path/to/file1"}}
            import json
            manifest_path.write_text(json.dumps(manifest_data))

            # 最初の読み込みでキャッシュを作成
            result1 = manifest_module._load_download_manifest(program, output_dir)
            self.assertEqual(result1, {"key1": "/path/to/file1"})

            # stat() をモック化して OSError を発生させ、キャッシュが使用されることを確認
            with patch("pathlib.Path.stat", side_effect=OSError("permission denied")):
                result2 = manifest_module._load_download_manifest(program, output_dir)
                self.assertEqual(result2, result1)  # キャッシュから返される

    def test_load_download_manifest_json_decode_error(self):
        """JSON デコードエラーが発生した場合、スキップして空辞書を返す。"""
        program = PROGRAM
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            manifest_path = manifest_module._download_manifest_path(program, output_dir)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text("{ invalid json }")  # 無効な JSON

            with patch("nhk_radio.downloads.manifest.logger"):
                result = manifest_module._load_download_manifest(program, output_dir)
            self.assertEqual(result, {})

    def test_save_download_manifest_oserror(self):
        """マニフェスト保存が OSError で失敗した場合、False を返す。"""
        program = PROGRAM
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            with (
                patch("nhk_radio._io.atomic_write_json", side_effect=OSError("disk full")),
                patch("nhk_radio.downloads.manifest.logger")
            ):
                result = manifest_module._save_download_manifest(program, output_dir, {})
            self.assertFalse(result)

    def test_clear_manifest_cache_all(self):
        """すべてのマニフェストキャッシュをクリア（行 121）。"""
        program = PROGRAM
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            manifest_path = manifest_module._download_manifest_path(program, output_dir)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)

            # キャッシュを作成
            manifest_path.write_text(json.dumps({"paths": {"ep1": "file1.mp3"}}))
            result1 = manifest_module._load_download_manifest(program, output_dir)
            self.assertEqual(result1, {"ep1": "file1.mp3"})

            # すべてクリア
            manifest_module._clear_manifest_cache(None)
            # クリア後に再ロードするとキャッシュではなくファイルから読まれる
            result2 = manifest_module._load_download_manifest(program, output_dir)
            self.assertEqual(result2, {"ep1": "file1.mp3"})

    def test_get_downloaded_episode_keys_relative_path(self):
        """相対パスのエピソード検出テスト（行 161-165）。"""
        program = PROGRAM
        episode = EPISODE
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = output_dir / "SITE_01"
            program_dir.mkdir(parents=True)
            (program_dir / "test.m4a").touch()

            # マニフェストに相対パスを記録 (key は episode.id)
            manifest_data = {"paths": {"ep-1": "test.m4a"}}
            manifest_path = manifest_module._download_manifest_path(program, output_dir)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps(manifest_data))

            result = downloads.get_downloaded_episode_keys(output_dir, program, [episode])
            self.assertIn("ep-1", result)

    def test_get_downloaded_episode_keys_directory_scan(self):
        """ディレクトリスキャンでエピソード検出（行 174-175）。"""
        program = PROGRAM
        episode = EPISODE
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = output_dir / "SITE_01"
            program_dir.mkdir(parents=True)
            # ファイルを作成（マニフェストには記録しない）
            (program_dir / "20240415_番組A_第1回.m4a").touch()

            # マニフェストは空
            manifest_path = manifest_module._download_manifest_path(program, output_dir)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps({"paths": {}}))

            result = downloads.get_downloaded_episode_keys(output_dir, program, [episode])
            # ディレクトリスキャンで検出されるはず
            self.assertIn("ep-1", result)

    def test_remove_episode_from_manifest_success(self):
        """マニフェストからエピソードを削除（行 240-245）。"""
        program = PROGRAM
        episode = EPISODE
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = output_dir / "SITE_01"
            program_dir.mkdir(parents=True)

            # マニフェストを作成 (key は episode.id)
            manifest_data = {"paths": {"ep-1": "test.mp4"}}
            manifest_path = manifest_module._download_manifest_path(program, output_dir)
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text(json.dumps(manifest_data))

            result = downloads.remove_episode_from_manifest(output_dir, program, episode)
            self.assertTrue(result)

            # マニフェストから削除されたことを確認
            updated = manifest_module._load_download_manifest(program, output_dir)
            self.assertNotIn("ep-1", updated)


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

    def test_data_manager_thread_safe_episodes_cache(self):
        """T-3: DataManager の episodes_cache が複数スレッドアクセスで安定していることを検証。"""
        import threading
        from collections import OrderedDict

        from nhk_radio.gui.data_manager import DataManager

        dm = DataManager(on_program_result=None, on_episode_result=None)
        cache = dm.episodes_cache

        # cache は OrderedDict であることを確認
        self.assertIsInstance(cache, OrderedDict)

        # 複数スレッドから読み取りアクセス
        results = []
        def read_cache():
            try:
                _ = len(cache)
                results.append(True)
            except Exception:
                results.append(False)

        threads = [threading.Thread(target=read_cache) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        # 全スレッドが成功したことを確認
        self.assertTrue(all(results), "キャッシュへのアクセスで例外が発生した")


if __name__ == "__main__":
    unittest.main()
