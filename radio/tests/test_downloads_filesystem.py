"""downloads/filesystem.py (保存先フォルダ、ファイル名、保存済みファイルの照合) のテスト。

ファイル名の日付は JST にする (レビュー L1 の残り)。yt-dlp の upload_date は UTC の日付で、JST 0〜9 時の放送は前日になる。
新しく保存するファイル名は JST の日付にし、UTC の日付で保存済みの既存ファイルも引き続き見つける。
"""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yt_dlp  # type: ignore[import-untyped]

from nhk_radio import downloads
from nhk_radio.downloads import filesystem
from nhk_radio.types import Episode, Program
from tests.factories import DOWNLOAD_EPISODE, DOWNLOAD_PROGRAM

PROGRAM = Program(title="番組A", display_title="番組A", display_date="", site_id="S", corner_id="01", url="U")

# JST 2025-07-07 06:25 の放送。yt-dlp の upload_date は UTC の 20250706
EARLY = Episode(id="ep1", title="t", display_title="t", date="20250706", display_date="2025-07-07(月)",
                broadcast_time="06:25", duration_str="", url="")
# JST 2025-07-07 20:00 の放送。UTC でも同じ日
EVENING = Episode(id="ep2", title="t", display_title="t", date="20250707", display_date="2025-07-07(月)",
                  broadcast_time="20:00", duration_str="", url="")


def _render(template: str, info: dict) -> str:
    """yt-dlp にファイル名テンプレートを展開させ、ファイル名 (ディレクトリを除く) を返す。"""
    with yt_dlp.YoutubeDL({"outtmpl": f"/tmp/dir/{template}", "quiet": True}) as ydl:
        return Path(ydl.prepare_filename({"title": "t", "ext": "mp3", "id": "x", "playlist_index": 1, **info})).name


@pytest.mark.parametrize("max_items", [False, True])
def test_filename_uses_jst_date_for_early_broadcast(max_items: bool) -> None:
    """放送時刻があれば、ファイル名の日付は JST にする。"""
    template = downloads.program_filename_template(PROGRAM, max_items=max_items)
    name = _render(template, {"release_timestamp": 1751837100, "upload_date": "20250706"})

    assert "20250707_番組A_t.mp3" in name


def test_filename_falls_back_to_timestamp_then_upload_date() -> None:
    """release_timestamp が無ければ timestamp、どちらも無ければ upload_date を使う。"""
    template = downloads.program_filename_template(PROGRAM)

    assert _render(template, {"timestamp": 1751837100, "upload_date": "20250706"}) == "20250707_番組A_t.mp3"
    assert _render(template, {"upload_date": "20250706"}) == "20250706_番組A_t.mp3"


def test_episode_dates_include_utc_and_jst() -> None:
    """照合に使う日付は、yt-dlp の date (UTC) と表示日付 (JST) の 2 つ。同じなら 1 つ。"""
    assert filesystem._episode_dates(EARLY) == ["20250706", "20250707"]
    assert filesystem._episode_dates(EVENING) == ["20250707"]


@pytest.mark.parametrize("name", ["20250706_番組A_t.mp3", "20250707_番組A_t.mp3"])
def test_early_episode_matches_both_utc_and_jst_named_files(tmp_path: Path, name: str) -> None:
    """早朝の回は、UTC の日付で保存済みの既存ファイルも、JST の日付の新しいファイルも見つける。"""
    path = tmp_path / name
    path.write_text("x", encoding="utf-8")

    assert filesystem._episode_output_matches(path, filesystem._episode_output_identity(PROGRAM, EARLY))


@pytest.mark.parametrize("name", ["20250705_番組A_t.mp3", "20250708_番組A_t.mp3"])
def test_early_episode_does_not_match_adjacent_days(tmp_path: Path, name: str) -> None:
    """隣の日の回 (同じタイトルの毎日の番組など) とは取り違えない。"""
    path = tmp_path / name
    path.write_text("x", encoding="utf-8")

    assert not filesystem._episode_output_matches(path, filesystem._episode_output_identity(PROGRAM, EARLY))


def test_evening_episode_does_not_match_previous_day(tmp_path: Path) -> None:
    """UTC と JST が同じ日の回は、その日だけを受け付ける。"""
    path = tmp_path / "20250706_番組A_t.mp3"
    path.write_text("x", encoding="utf-8")

    assert not filesystem._episode_output_matches(path, filesystem._episode_output_identity(PROGRAM, EVENING))


def test_output_patterns_cover_both_dates() -> None:
    """一時ファイルの片付けなどで使うパターンにも、両方の日付が入る。"""
    patterns = filesystem._episode_output_patterns(PROGRAM, EARLY)

    assert "20250706_番組A_t.*" in patterns
    assert "20250707_番組A_t.*" in patterns


# ── ファイル名の長さ (レビュー L5 の残り) ─────────────────

def test_long_episode_title_fits_in_filename_limit() -> None:
    """エピソード名が長くても、退避や一時ファイルの接尾辞を付けた名前が上限に収まる。"""
    template = downloads.program_filename_template(PROGRAM)
    name = _render(template, {"title": "あ" * 300, "upload_date": "20240415"})

    longest = name + ".part-Frag9999"
    assert len(longest.encode("utf-8")) <= filesystem.FILENAME_MAX_BYTES
    assert len((name + downloads.BACKUP_SUFFIX).encode("utf-8")) <= filesystem.FILENAME_MAX_BYTES
    assert name.startswith("20240415_番組A_ああ")


def test_long_episode_title_fits_with_playlist_index() -> None:
    """件数指定 (playlist_index 付き) のテンプレートでも上限に収まる。"""
    template = downloads.program_filename_template(PROGRAM, max_items=True)
    name = _render(template, {"title": "あ" * 300, "upload_date": "20240415"})

    assert len((name + ".part-Frag9999").encode("utf-8")) <= filesystem.FILENAME_MAX_BYTES


def test_ordinary_title_is_not_truncated() -> None:
    """普通の長さの名前は従来と同じファイル名になる (既存ファイルとの照合を保つ)。"""
    template = downloads.program_filename_template(PROGRAM)
    assert _render(template, {"title": "第1回 はじめに", "upload_date": "20240415"}) == "20240415_番組A_第1回 はじめに.mp3"


def test_episode_title_budget_has_minimum() -> None:
    """番組名が極端に長くても、エピソード名には最低限のバイト数を残す。"""
    assert filesystem._episode_title_max_bytes("あ" * 85) == filesystem.EPISODE_TITLE_MIN_BYTES


class FilesystemTest(unittest.TestCase):
    """保存先フォルダの決め方と、保存済みファイルの名前の照合。"""

    def test_program_storage_helpers(self):
        output_dir = Path("/tmp/output")
        self.assertEqual(downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM), output_dir / "SITE_01")
        self.assertEqual(filesystem._program_storage_id(Program(title="番/組", display_title="", display_date="", site_id="", corner_id="", url="")), "番_組")
        self.assertEqual(filesystem._program_storage_title(Program(title="", display_title="表示", display_date="", site_id="", corner_id="", url="")), "表示")
        self.assertEqual(
            filesystem._program_storage_titles(
                Program(title="A", display_title="A", site_id="SITE", corner_id="01", display_date="", url="")
            ),
            ["A", "SITE_01"],
        )

    def test_legacy_search_dirs(self):
        legacy_dirs = filesystem._legacy_program_output_dirs(Path("/tmp/out"), DOWNLOAD_PROGRAM)
        self.assertIn(Path("/tmp/out/語学/番組A"), legacy_dirs)
        search_dirs = downloads.program_search_dirs(Path("/tmp/out"), DOWNLOAD_PROGRAM)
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
        identity = filesystem._episode_output_identity(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
        self.assertEqual(
            (identity.program_titles, identity.episode_title, identity.episode_date),
            (("番組A", "SITE_01"), "第1回", "20240415"),
        )
        # エピソード名はファイル名が上限を超えないようバイト数で詰める (L5)
        # 日付は放送時刻があれば JST にする (L1)
        title_bytes = downloads.filesystem._episode_title_max_bytes("番組A")
        date_field = downloads.filesystem.FILENAME_DATE_FIELD
        self.assertEqual(
            downloads.program_filename_template(DOWNLOAD_PROGRAM), f"{date_field}_番組A_%(title).{title_bytes}B.%(ext)s"
        )
        self.assertEqual(
            downloads.program_filename_template(DOWNLOAD_PROGRAM, max_items=True),
            f"%(playlist_index)s_{date_field}_番組A_%(title).{title_bytes}B.%(ext)s",
        )
        self.assertEqual(downloads.episode_key(Episode(id="", date="20240415", title="第1回", display_title="", display_date="", broadcast_time="", duration_str="", url="")), "20240415:第1回")

    def test_episode_output_pattern_matching_and_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            preferred = program_dir / "20240415_番組A_第1回.mp3"
            other = program_dir / "001_20240415_番組A_第1回.m4a"
            partial = program_dir / "20240415_番組A_第1回.part"
            preferred.write_text("x", encoding="utf-8")
            other.write_text("x", encoding="utf-8")
            partial.write_text("x", encoding="utf-8")

            patterns = filesystem._episode_output_patterns(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
            self.assertIn("20240415_番組A_第1回.*", patterns)
            self.assertTrue(filesystem._episode_output_matches(preferred, filesystem._episode_output_identity(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)))
            self.assertFalse(filesystem._episode_output_matches(partial, filesystem._episode_output_identity(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)))
            self.assertEqual(filesystem._episode_output_candidates(program_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)[0], preferred)

    def test_episode_output_matches_when_sanitized_title_is_empty(self):
        """yt-dlp のサニタイズ結果が空でも、他の表記ゆれ候補で照合できる。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "20240415_番組A_第1回.mp3"
            path.write_text("x", encoding="utf-8")
            with patch("yt_dlp.utils.sanitize_filename", return_value=""):
                self.assertTrue(filesystem._episode_output_matches(path, filesystem._episode_output_identity(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)))

    def test_episode_output_candidates_skips_duplicate_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            file_path = program_dir / "dup.mp3"
            file_path.write_text("x", encoding="utf-8")
            with (
                patch("nhk_radio.downloads.filesystem._episode_output_patterns", return_value=["*.mp3", "*.mp3"]),
                patch("nhk_radio.downloads.filesystem._episode_output_matches", return_value=True),
            ):
                candidates = filesystem._episode_output_candidates(program_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
            self.assertEqual(candidates, [file_path])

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

    def test_get_program_search_dirs_with_duplicate_genres(self):
        """重複した genre で program_search_dirs が重複をスキップすることをテスト"""
        program = DOWNLOAD_PROGRAM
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
        program = DOWNLOAD_PROGRAM
        with patch("nhk_radio.downloads.filesystem._program_genre_labels") as mock_labels:
            # _safe_name 処理を通すと同じ値になる異なるラベルを返す
            mock_labels.return_value = ("A", "A")  # 同じラベルを 2 回（_safe_name 後も同じ）
            dirs = filesystem._legacy_program_output_dirs(Path("/tmp"), program)
            # duplicate detection で、同じ (genre_dir, title_dir) 組み合わせは dict.fromkeys により 1 回だけ追加
            # genre_labels=["A","A"], titles=["番組A","SITE_01"] → 2×2 - 2 (重複) = 2 件
            self.assertEqual(len(dirs), 2)
            self.assertEqual(len(dirs), len(set(dirs)))  # 重複がない

    def test_downloads_episode_output_matches_not_file(self):
        # 名前が合っても、ファイルでなければ保存済みとみなさない (path.is_file() が False)
        from nhk_radio.types import Episode, Program
        program = Program(title="P", display_title="P", display_date="", site_id="S", corner_id="01", url="")
        episode = Episode(id="1", title="E", display_title="E", date="20240401", display_date="", broadcast_time="", duration_str="", url="")
        identity = filesystem._episode_output_identity(program, episode)
        with patch("pathlib.Path.is_file", return_value=False) as is_file_mock:
            self.assertFalse(filesystem._episode_output_matches(Path("20240401_P_E.mp3"), identity))
        is_file_mock.assert_called_once()

    def test_clear_file_scan_cache_without_directory_clears_all(self):
        # downloads.py: 206 (_FILE_SCAN_CACHE.clear() branch)
        filesystem._FILE_SCAN_CACHE[Path("/tmp/a")] = (0.0, [])
        filesystem._FILE_SCAN_CACHE[Path("/tmp/b")] = (0.0, [])
        filesystem._clear_file_scan_cache()
        self.assertEqual(filesystem._FILE_SCAN_CACHE, {})

    def test_episode_output_candidates_filters_and_sorts_by_suffix(self):
        # downloads/filesystem.py: 一致しないファイルを除き、拡張子の優先度 (.mp3 > .m4a) で並べる
        from nhk_radio.types import Episode, Program
        program = Program(
            title="番組A", display_title="番組A", display_date="----",
            site_id="S", corner_id="01", url="U",
        )
        episode = Episode(
            id="ep1", title="第1回", display_title="第1回",
            date="20240415", display_date="2024-04-15",
            broadcast_time="", duration_str="", url="",
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            mp3 = d / "20240415_番組A_第1回.mp3"
            m4a = d / "20240415_番組A_第1回.m4a"
            other = d / "20240416_番組A_第2回.mp3"
            for path in (mp3, m4a, other):
                path.write_text("x", encoding="utf-8")
            # 走査結果の順序を固定するため、filesystem モジュール内で参照される名前を差し替える
            with patch(
                "nhk_radio.downloads.filesystem._list_cached_files", return_value=[other, m4a, mp3]
            ) as glob_mock:
                candidates = filesystem._episode_output_candidates(d, program, episode)
            glob_mock.assert_called_once_with(d)
            self.assertEqual(candidates, [mp3, m4a])

    def test_episode_output_candidates_tolerates_vanished_files(self):
        # downloads/filesystem.py: 走査の後に消えたファイルは、更新時刻を読めなくても並べられる
        from nhk_radio.types import Episode, Program
        program = Program(
            title="番組A", display_title="番組A", display_date="----",
            site_id="S", corner_id="01", url="U",
        )
        episode = Episode(
            id="ep1", title="第1回", display_title="第1回",
            date="20240415", display_date="2024-04-15",
            broadcast_time="", duration_str="", url="",
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            vanished_m4a = d / "20240415_番組A_第1回.m4a"
            vanished_mp3 = d / "20240415_番組A_第1回.mp3"
            with (
                patch(
                    "nhk_radio.downloads.filesystem._list_cached_files",
                    return_value=[vanished_m4a, vanished_mp3],
                ),
                patch("nhk_radio.downloads.filesystem._episode_output_matches", return_value=True),
            ):
                candidates = filesystem._episode_output_candidates(d, program, episode)
            self.assertEqual(candidates, [vanished_mp3, vanished_m4a])

    def test_downloads_file_scan_cache_lru_eviction(self):
        # downloads.py: 204 (LRU eviction logic)
        from nhk_radio.downloads import filesystem
        with (
            patch("nhk_radio.downloads.filesystem._FILE_SCAN_CACHE_MAX_SIZE", 2),
            patch.object(filesystem, "_FILE_SCAN_CACHE", filesystem.OrderedDict())
        ):
            # 新しい空の OrderedDict でテスト
            d1, d2, d3 = Path("/dir1"), Path("/dir2"), Path("/dir3")
            filesystem._FILE_SCAN_CACHE[d1] = (1.0, [])
            filesystem._FILE_SCAN_CACHE[d2] = (1.0, [])
            # 3つ目を入れるのは _list_cached_files 経由である必要がある (関数内の len チェックを通すため)
            with (
                patch.object(Path, "is_dir", return_value=True),
                patch.object(Path, "stat", return_value=MagicMock(st_mtime=1.0)),
                patch.object(Path, "iterdir", return_value=[])
            ):
                downloads.filesystem._list_cached_files(d3)
                self.assertEqual(len(filesystem._FILE_SCAN_CACHE), 2)
                self.assertNotIn(d1, filesystem._FILE_SCAN_CACHE)

    def test_list_cached_files_oserror_on_stat(self):
        # downloads.py: 191 (OSError on stat)
        with (
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "stat", side_effect=OSError("denied")),
        ):
            self.assertEqual(downloads.filesystem._list_cached_files(Path("/tmp/any")), ())

    def test_list_cached_files_oserror_on_iterdir(self):
        # downloads.py: 200 (OSError on iterdir)
        with (
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "stat", return_value=MagicMock(st_mtime=1.0)),
            patch.object(Path, "iterdir", side_effect=OSError("iterdir fail")),
            patch("nhk_radio.downloads.filesystem.logger") as log_mock
        ):
            self.assertEqual(downloads.filesystem._list_cached_files(Path("/tmp/any")), ())
            log_mock.debug.assert_called()

    def test_episode_output_matches_empty_sanitized(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode, Program
        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        # sanitize_filename が空文字を返すようなタイトル
        episode = Episode(id="1", title="///", display_title="///", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        with tempfile.NamedTemporaryFile(suffix=".mp3") as tmp:
            p = Path(tmp.name)
            self.assertFalse(filesystem._episode_output_matches(p, filesystem._episode_output_identity(program, episode)))

    def test_filesystem_audio_only_matches_false_for_video(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="第1回", display_title="第1回", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        path = Path("/tmp/20240401_番組_第1回.mp4")
        with patch.object(Path, "is_file", return_value=True):
            self.assertFalse(filesystem._episode_output_matches(path, filesystem._episode_output_identity(program, episode), audio_only=True))

    def test_filesystem_empty_episode_title_matches(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="", display_title="", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        path = Path("/tmp/20240401_番組.mp3")
        with patch.object(Path, "is_file", return_value=True):
            self.assertTrue(filesystem._episode_output_matches(path, filesystem._episode_output_identity(program, episode), audio_only=True))

    def test_filesystem_title_variants_with_empty_tv(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="///", display_title="///", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        path = Path("/tmp/20240401_番組_nomatch.mp3")
        with patch.object(Path, "is_file", return_value=True):
            self.assertFalse(filesystem._episode_output_matches(path, filesystem._episode_output_identity(program, episode), audio_only=True))

    def test_episode_output_patterns_yt_dlp_sanitize(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="Q&A: 何？/なぜ?", display_title="Q&A: 何？/なぜ?", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        patterns = filesystem._episode_output_patterns(program, episode)
        self.assertTrue(any("何" in p for p in patterns))

    def test_filesystem_module_import_invalid_env(self):
        import importlib

        from nhk_radio.downloads import filesystem
        # reload はキャッシュとロックを作り直す。downloads パッケージなどが持つ参照とずれないよう元に戻す
        original_cache = filesystem._FILE_SCAN_CACHE
        original_lock = filesystem._FILE_SCAN_CACHE_LOCK
        with patch.dict("os.environ", {"NHK_RADIO_FILE_SCAN_CACHE_SIZE": "invalid"}):
            importlib.reload(filesystem)
            self.assertEqual(filesystem._FILE_SCAN_CACHE_MAX_SIZE, 100)
        importlib.reload(filesystem)
        filesystem._FILE_SCAN_CACHE = original_cache
        filesystem._FILE_SCAN_CACHE_LOCK = original_lock

    def test_episode_output_patterns_yt_dlp_sanitize_exception(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="Title", display_title="Title", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        with patch("yt_dlp.utils.sanitize_filename", side_effect=Exception("sanitize fail")):
            patterns = filesystem._episode_output_patterns(program, episode)
            self.assertTrue(len(patterns) > 0)

            path = Path("/tmp/20240401_番組_Title.mp3")
            with patch.object(Path, "is_file", return_value=True):
                self.assertTrue(filesystem._episode_output_matches(path, filesystem._episode_output_identity(program, episode), audio_only=True))

    def test_filesystem_matches_excludes_bak(self):
        from nhk_radio.downloads import filesystem
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        ep = Episode(id="ep1", title="回1", display_title="回1", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")
        bak_path = Path("/dummy/2024-04-15_回1.m4a.bak")
        nhk_bak_path = Path("/dummy/2024-04-15_回1.m4a.nhkradio-bak")
        self.assertFalse(filesystem._episode_output_matches(bak_path, filesystem._episode_output_identity(program, ep), audio_only=True))
        self.assertFalse(filesystem._episode_output_matches(nhk_bak_path, filesystem._episode_output_identity(program, ep), audio_only=True))
