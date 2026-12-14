"""downloads/manifest.py (保存履歴のマニフェスト) のテスト。"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import pytest

from nhk_radio import _io, downloads
from nhk_radio.downloads import filesystem, manifest
from nhk_radio.downloads import manifest as manifest_module
from nhk_radio.types import Episode, Program
from tests.factories import DOWNLOAD_EPISODE, DOWNLOAD_PROGRAM


@pytest.fixture(autouse=True)
def _clear_manifest_cache():
    """テストごとにマニフェストのキャッシュを空にする。"""
    manifest._clear_manifest_cache()
    yield
    manifest._clear_manifest_cache()


def _write_manifest(directory: Path, paths: dict[str, str]) -> None:
    """directory にマニフェストを書く。"""
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ".downloaded.json").write_text(json.dumps({"paths": paths}), encoding="utf-8")


def test_load_download_manifest_returns_copy_of_cache(tmp_path: Path) -> None:
    """呼び出し側が戻り値を書き換えても、キャッシュの内容は変わらない。"""
    _write_manifest(downloads.program_output_dir(tmp_path, DOWNLOAD_PROGRAM), {"ep-1": "a.mp3"})

    first = manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path)
    first["ep-1"] = "changed.mp3"
    first["ep-2"] = "added.mp3"
    second = manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path)

    assert second == {"ep-1": "a.mp3"}


def test_load_download_manifest_cache_hit_returns_copy(tmp_path: Path) -> None:
    """キャッシュから返した値を書き換えても、次の読み込みに影響しない。"""
    _write_manifest(downloads.program_output_dir(tmp_path, DOWNLOAD_PROGRAM), {"ep-1": "a.mp3"})
    manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path)

    hit = manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path)
    hit.clear()

    assert manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path) == {"ep-1": "a.mp3"}


def test_load_download_manifest_resolves_legacy_relative_path_against_legacy_dir(tmp_path: Path) -> None:
    """旧ディレクトリのマニフェストの相対パスは、旧ディレクトリを基準にした絶対パスにする。"""
    legacy_dir = tmp_path / "語学" / "番組A"
    _write_manifest(legacy_dir, {"ep-1": "old.mp3"})

    saved_paths = manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path)

    assert saved_paths == {"ep-1": str(legacy_dir / "old.mp3")}


def test_load_download_manifest_keeps_primary_relative_path(tmp_path: Path) -> None:
    """現在の番組ディレクトリのマニフェストの相対パスは、そのまま返す。"""
    _write_manifest(downloads.program_output_dir(tmp_path, DOWNLOAD_PROGRAM), {"ep-1": "new.mp3"})

    assert manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path) == {"ep-1": "new.mp3"}


def test_find_episode_downloaded_path_finds_file_recorded_in_legacy_manifest(tmp_path: Path) -> None:
    """旧ディレクトリのマニフェストに記録されたファイルを、旧ディレクトリから見つける。"""
    legacy_dir = tmp_path / "語学" / "番組A"
    # パターン照合では見つからない名前にして、マニフェスト経由で見つかることを確かめる
    saved = legacy_dir / "renamed.mp3"
    _write_manifest(legacy_dir, {downloads.episode_key(DOWNLOAD_EPISODE): "renamed.mp3"})
    saved.write_text("x", encoding="utf-8")

    assert downloads.find_episode_downloaded_path(tmp_path, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE) == saved


def test_load_download_manifest_reads_each_manifest_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """旧ディレクトリの一覧に同じディレクトリが重なっても、マニフェストは 1 度だけ読む。"""
    legacy_dir = tmp_path / "語学" / "番組A"
    _write_manifest(legacy_dir, {"ep-1": "old.mp3"})
    real_read_text = Path.read_text
    read_paths: list[Path] = []

    def _read_text(path: Path, *args, **kwargs) -> str:
        # 他のスレッドの読み込みを数えないよう、このテストのフォルダの下だけを記録する
        if path.is_relative_to(tmp_path):
            read_paths.append(path)
        return real_read_text(path, *args, **kwargs)

    monkeypatch.setattr(filesystem, "_legacy_program_output_dirs", lambda _output_dir, _program: [legacy_dir, legacy_dir])
    monkeypatch.setattr(Path, "read_text", _read_text)

    saved_paths = manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path)

    assert saved_paths == {"ep-1": str(legacy_dir / "old.mp3")}
    assert read_paths == [legacy_dir / ".downloaded.json"]


def test_load_download_manifest_ignores_non_dict_paths(tmp_path: Path) -> None:
    """paths が辞書でないマニフェストは、記録が無いものとして扱う。"""
    program_dir = downloads.program_output_dir(tmp_path, DOWNLOAD_PROGRAM)
    program_dir.mkdir(parents=True)
    (program_dir / ".downloaded.json").write_text(json.dumps({"paths": ["a.mp3"]}), encoding="utf-8")

    assert manifest._load_download_manifest(DOWNLOAD_PROGRAM, tmp_path) == {}


def test_sync_episode_download_history_returns_none_without_saved_file(tmp_path: Path) -> None:
    """保存済みのファイルが無ければ、マニフェストを書かずに None を返す。"""
    assert downloads.sync_episode_download_history(tmp_path, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE) is None
    assert not (downloads.program_output_dir(tmp_path, DOWNLOAD_PROGRAM) / ".downloaded.json").exists()


class ManifestTest(unittest.TestCase):
    """マニフェストの読み書きと、保存済みかどうかの判定。"""

    def test_load_download_manifest_handles_invalid_and_legacy_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            legacy_dir = output_dir / "語学" / "番組A"
            program_dir.mkdir(parents=True, exist_ok=True)
            legacy_dir.mkdir(parents=True, exist_ok=True)
            (program_dir / ".downloaded.json").write_text("{bad", encoding="utf-8")
            (legacy_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {"ep-1": "20240415_番組A_第1回.mp3"}}),
                encoding="utf-8",
            )

            saved_paths = manifest_module._load_download_manifest(DOWNLOAD_PROGRAM, output_dir)

        # 旧ディレクトリの相対パスは、旧ディレクトリを基準にした絶対パスになる (L3)
        self.assertEqual(saved_paths["ep-1"], str(legacy_dir / "20240415_番組A_第1回.mp3"))

    def test_episode_output_helpers_without_date_and_manifest_only_cases(self):
        episode = Episode(id="", title="第1回", display_title="第1回", date="", display_date="", broadcast_time="", duration_str="", url="")
        patterns = filesystem._episode_output_patterns(DOWNLOAD_PROGRAM, episode)
        self.assertIn("番組A_第1回.*", patterns)

        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            nested = program_dir / "001_番組A_第1回.mp3"
            direct = program_dir / "番組A_第1回.mp3"
            nested.write_text("x", encoding="utf-8")
            direct.write_text("x", encoding="utf-8")
            self.assertTrue(filesystem._episode_output_matches(nested, filesystem._episode_output_identity(DOWNLOAD_PROGRAM, episode)))
            wrong = program_dir / "other.mp3"
            wrong.write_text("x", encoding="utf-8")
            self.assertEqual(filesystem._episode_output_candidates(program_dir, DOWNLOAD_PROGRAM, episode)[0], direct)
            self.assertFalse(filesystem._episode_output_matches(wrong, filesystem._episode_output_identity(DOWNLOAD_PROGRAM, episode)))

        with tempfile.TemporaryDirectory() as tmp:
            program_dir = Path(tmp)
            dated = program_dir / "20240415_番組A_第1回.mp3"
            mismatch = program_dir / "20240415_番組A_別回.mp3"
            dated.write_text("x", encoding="utf-8")
            mismatch.write_text("x", encoding="utf-8")
            self.assertFalse(filesystem._episode_output_matches(mismatch, filesystem._episode_output_identity(DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)))
            self.assertEqual(filesystem._episode_output_candidates(program_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE), [dated])

        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            manifest_dir = output_dir / "SITE_01"
            manifest_dir.mkdir(parents=True, exist_ok=True)
            (manifest_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {}}), encoding="utf-8"
            )
            # 修正後: ファイルが実在しない場合は False を返す
            self.assertFalse(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))
            self.assertIsNone(downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = output_dir / "SITE_01"
            program_dir.mkdir(parents=True, exist_ok=True)
            found = program_dir / "20240415_番組A_第1回.mp3"
            found.write_text("x", encoding="utf-8")
            self.assertTrue(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))
            self.assertEqual(downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE), found)

        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(downloads.find_episode_downloaded_path(Path(tmp), DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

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

            resolved = downloads.sync_episode_download_history(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)

            self.assertEqual(resolved, primary)
            manifest = json.loads((manifest_dir / ".downloaded.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["paths"]["ep-1"], "20240415_番組A_第1回.mp3")

    def test_mark_and_resolve_downloaded_episode(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("dummy", encoding="utf-8")

            downloads.mark_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE, file_path)

            self.assertTrue(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))
            self.assertEqual(downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE), file_path)

    def test_mark_episode_downloaded_stores_absolute_path_outside_program_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            outside_path = Path(tmp) / "outside.mp3"
            outside_path.write_text("dummy", encoding="utf-8")

            downloads.mark_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE, outside_path)

            manifest = json.loads((output_dir / "SITE_01" / ".downloaded.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["paths"]["ep-1"], str(outside_path))

    def test_mark_episode_downloaded_returns_false_on_save_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("dummy", encoding="utf-8")

            # アトミック書き込みで tempfile.mkstemp をモック
            with (
                patch("tempfile.mkstemp", side_effect=OSError("disk full")),
                self.assertLogs("nhk_radio.downloads", level="WARNING") as logs,
            ):
                result = downloads.mark_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE, file_path)
            self.assertFalse(result)
            self.assertTrue(any("ダウンロード履歴の保存に失敗" in m for m in logs.output))

    def test_find_episode_downloaded_path_supports_legacy_title_based_folder_and_saved_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            legacy_dir = output_dir / "語学" / "番組A"
            legacy_dir.mkdir(parents=True, exist_ok=True)
            legacy_file = legacy_dir / "20240415_番組A_第1回.mp3"
            legacy_file.write_text("dummy", encoding="utf-8")

            resolved = downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE)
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
            self.assertEqual(downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE), saved)

            (manifest_dir / ".downloaded.json").write_text(
                json.dumps({"downloaded": ["ep-1"], "paths": {"ep-1": "missing.mp3"}}),
                encoding="utf-8",
            )
            self.assertIsNone(downloads.find_episode_downloaded_path(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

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

    def test_is_episode_downloaded_false_when_nothing_matches(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(downloads.is_episode_downloaded(Path(tmp), DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

    def test_is_episode_downloaded_reflects_physical_file_deletion_regression(self):
        """Finderなどでファイルが消された場合に[済]マークが消えることを保証する回帰テスト"""
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)

            # 1. ファイルを作成し、ダウンロード済みとしてマーク
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("dummy", encoding="utf-8")
            downloads.mark_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE, file_path)

            self.assertTrue(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

            # 2. 物理ファイルを削除
            file_path.unlink()

            # 3. 判定が False に戻ることを確認 (キャッシュクリアと実在確認の合わせ技)
            self.assertFalse(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE),
                             "物理ファイル削除後は、マニフェストに記録があっても False を返すべき")

    def test_is_episode_downloaded_cache_invalidation(self):
        """同一プロセス内でファイルが削除された際、キャッシュに邪魔されず検知できるか"""
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = downloads.program_output_dir(output_dir, DOWNLOAD_PROGRAM)
            program_dir.mkdir(parents=True, exist_ok=True)

            # 命名規則に沿ったファイルを作成
            file_path = program_dir / "20240415_番組A_第1回.mp3"
            file_path.write_text("x", encoding="utf-8")

            # 1回目の呼び出しでキャッシュが作成され、True が返るべき
            self.assertTrue(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

            # ファイル削除
            file_path.unlink()

            # 2回目の呼び出しでキャッシュが効いていると True になってしまうが、
            # 修正後は _clear_file_scan_cache() が呼ばれるため False になるはず
            self.assertFalse(downloads.is_episode_downloaded(output_dir, DOWNLOAD_PROGRAM, DOWNLOAD_EPISODE))

    def test_remove_episode_from_manifest_not_found(self):
        """remove_episode_from_manifest() が存在しないエピソードで False を返すことをテスト。"""
        program = Program(site_id="S01", corner_id="C01", title="番組", url="", display_title="番組", display_date="2024-01-01", genre="", genre_label="")
        episode = Episode(id="e99", title="存在しないエピソード", display_title="存在しないエピソード", date="2024-01-01", display_date="2024-01-01", broadcast_time="", duration_str="", url="")
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            result = downloads.remove_episode_from_manifest(output_dir, program, episode)
            self.assertFalse(result)

    def test_load_download_manifest_stat_oserror(self):
        """マニフェスト path.stat() が OSError を発生させた場合、キャッシュから読み込み。"""
        program = DOWNLOAD_PROGRAM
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
        program = DOWNLOAD_PROGRAM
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
        program = DOWNLOAD_PROGRAM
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
        program = DOWNLOAD_PROGRAM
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
        program = DOWNLOAD_PROGRAM
        episode = DOWNLOAD_EPISODE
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
        program = DOWNLOAD_PROGRAM
        episode = DOWNLOAD_EPISODE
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
        program = DOWNLOAD_PROGRAM
        episode = DOWNLOAD_EPISODE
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

    def test_get_downloaded_episode_keys_no_match(self):
        # manifest.py: 165 (any() が False の場合)
        import tempfile

        from nhk_radio.downloads import manifest
        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            # ファイルがないため any(...) は False
            result = manifest.get_downloaded_episode_keys(output_dir, program, [])
            self.assertEqual(result, set())

    def test_get_downloaded_episode_keys_with_match(self):
        # manifest.py: 165 (any() が True の場合 = 165->166 ブランチ)
        import tempfile

        from nhk_radio.downloads import filesystem, manifest
        from nhk_radio.types import Episode
        program = Program(title="番組A", display_title="番組A", display_date="D", site_id="SITE", corner_id="01", url="U")
        episode = Episode(id="ep1", title="第1回", display_title="第1回", date="20240415", display_date="D", broadcast_time="", duration_str="", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp)
            program_dir = filesystem.program_output_dir(output_dir, program)
            program_dir.mkdir(parents=True, exist_ok=True)
            # マッチするファイルを作成
            (program_dir / "20240415_番組A_第1回.mp3").write_text("x")
            # マニフェストには記録されていないため、ディレクトリスキャンでマッチする
            result = manifest.get_downloaded_episode_keys(output_dir, program, [episode])
            self.assertIn(filesystem.episode_key(episode), result)

    def test_is_episode_downloaded_audio_only_ignores_mp4(self):
        import tempfile

        from nhk_radio.downloads import filesystem, manifest
        from nhk_radio.types import Episode
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        episode = Episode(id="1", title="第2回", display_title="第2回", date="20240401", display_date="D", broadcast_time="", duration_str="", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            p_dir = filesystem.program_output_dir(out, program)
            p_dir.mkdir(parents=True, exist_ok=True)
            (p_dir / "20240401_番組_第2回.mp4").write_text("dummy")
            self.assertFalse(manifest.is_episode_downloaded(out, program, episode, audio_only=True))
            self.assertTrue(manifest.is_episode_downloaded(out, program, episode, audio_only=False))

    def test_manifest_load_non_dict_payload(self):
        import tempfile

        from nhk_radio.downloads import manifest
        program = Program(title="番組", display_title="番組", display_date="D", site_id="S", corner_id="C", url="U")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            p_dir = out / "S_C"
            p_dir.mkdir()
            (p_dir / ".downloaded.json").write_text("[]", encoding="utf-8")
            res = manifest._load_download_manifest(program, out)
            self.assertEqual(res, {})


# ── プロセスをまたぐマニフェストのロック (レビュー L3) ─────────────────

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
EPISODES_PER_PROCESS = 40
# 別の取得者がロック待ちで止まり続けることを観察する時間 (秒)
BLOCK_OBSERVE_SECONDS = 0.2
# スレッドの到達・終了を待つ上限 (秒)
THREAD_TIMEOUT_SECONDS = 5

# 別プロセスで、エピソードを 1 件ずつマニフェストに記録する
WRITER_SCRIPT = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from nhk_radio import downloads
from nhk_radio.types import Episode, Program

output_dir = Path(sys.argv[2])
prefix = sys.argv[3]
count = int(sys.argv[4])
program = Program(title="P", display_title="P", display_date="", site_id="S", corner_id="01", url="U")
program_dir = downloads.program_output_dir(output_dir, program)
program_dir.mkdir(parents=True, exist_ok=True)
for i in range(count):
    episode = Episode(id=f"{prefix}{i}", title="t", display_title="t", date="20240415",
                      display_date="", broadcast_time="", duration_str="", url="")
    path = program_dir / f"{prefix}{i}.mp3"
    path.write_text("x")
    downloads.mark_episode_downloaded(output_dir, program, episode, path)
"""


def test_concurrent_processes_do_not_lose_manifest_entries(tmp_path: Path) -> None:
    """2 つのプロセスが同時にマニフェストへ記録しても、記録が失われない。"""
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", WRITER_SCRIPT, str(SRC_DIR), str(tmp_path), prefix, str(EPISODES_PER_PROCESS)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for prefix in ("a", "b")
    ]
    for proc in procs:
        _stdout, stderr = proc.communicate(timeout=120)
        assert proc.returncode == 0, stderr

    program = Program(title="P", display_title="P", display_date="", site_id="S", corner_id="01", url="U")
    manifest_path = downloads.program_output_dir(tmp_path, program) / ".downloaded.json"
    paths = json.loads(manifest_path.read_text(encoding="utf-8"))["paths"]

    assert len(paths) == EPISODES_PER_PROCESS * 2


def test_file_lock_blocks_other_holder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """ロックを持っている間、別の取得者は待たされる。

    「待たされている」ことは一定時間止まっていることでしか確かめられないため、観察の時間は残す。
    ただし観察は、別の取得者がロックを取りに来たのを Event で確かめてから始める。
    """
    lock_path = tmp_path / "x.lock"
    events: list[str] = []
    holder_thread = threading.current_thread()
    other_trying = threading.Event()
    real_lock_fd = _io._lock_fd

    def _lock_fd_and_notify(fd: int) -> None:
        if threading.current_thread() is not holder_thread:
            other_trying.set()
        real_lock_fd(fd)

    monkeypatch.setattr(_io, "_lock_fd", _lock_fd_and_notify)

    def other() -> None:
        with _io.file_lock(lock_path):
            events.append("other")

    with _io.file_lock(lock_path):
        thread = threading.Thread(target=other)
        thread.start()
        assert other_trying.wait(THREAD_TIMEOUT_SECONDS)
        thread.join(timeout=BLOCK_OBSERVE_SECONDS)
        assert thread.is_alive()
        events.append("holder")
    thread.join(timeout=THREAD_TIMEOUT_SECONDS)

    assert not thread.is_alive()
    assert events == ["holder", "other"]


def test_file_lock_is_reentrant_in_same_thread(tmp_path: Path) -> None:
    """同じスレッドで入れ子に取得しても、自分自身を待って止まらない。"""
    lock_path = tmp_path / "x.lock"
    with _io.file_lock(lock_path), _io.file_lock(lock_path):
        pass


# ── UI から呼ぶ判定のファイル I/O (レビュー G13) ─────────────────

PLAIN_PROGRAM = Program(title="番組A", display_title="番組A", display_date="", site_id="SITE", corner_id="01", url="U")
# 一括判定の I/O を測るときのエピソード数と、どの回にも合わないファイルの数
EPISODE_COUNT = 10
UNRELATED_FILE_COUNT = 30


def _count_fs_calls(func) -> int:
    """func を実行し、その間の os.stat / os.lstat の呼び出し回数を返す。"""
    calls = 0
    real_stat, real_lstat = os.stat, os.lstat

    def counting_stat(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_stat(*args, **kwargs)

    def counting_lstat(*args, **kwargs):
        nonlocal calls
        calls += 1
        return real_lstat(*args, **kwargs)

    with patch("os.stat", counting_stat), patch("os.lstat", counting_lstat):
        func()
    return calls


def test_resolve_manifest_path_does_not_touch_filesystem(tmp_path: Path) -> None:
    """パス検証は字句的に行い、ファイルシステムに問い合わせない (NAS で UI が固まらないように)。"""
    calls = _count_fs_calls(lambda: manifest._resolve_manifest_path("a/b/c.mp3", tmp_path, PLAIN_PROGRAM))
    assert calls == 0


@pytest.mark.parametrize("saved", ["../../victim.mp3", "sub/../../../victim.mp3", "/etc/passwd"])
def test_resolve_manifest_path_rejects_outside(tmp_path: Path, saved: str) -> None:
    """字句的な検証でも、`..` や保存先の外の絶対パスは弾く。"""
    assert manifest._resolve_manifest_path(saved, tmp_path / "out", PLAIN_PROGRAM) is None


def test_resolve_manifest_path_accepts_inside_with_dotdot(tmp_path: Path) -> None:
    """`..` を含んでも、正規化して保存先の下に収まるパスは受け付ける。"""
    output_dir = tmp_path / "out"
    resolved = manifest._resolve_manifest_path("sub/../a.mp3", output_dir, PLAIN_PROGRAM)
    assert resolved == output_dir / "SITE_01" / "a.mp3"


def test_resolve_manifest_path_with_relative_output_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """保存先が相対パス (既定の ./downloads など) でも正しく判定する。"""
    monkeypatch.chdir(tmp_path)
    assert manifest._resolve_manifest_path("a.mp3", Path("downloads"), PLAIN_PROGRAM) is not None
    assert manifest._resolve_manifest_path("../../../x.mp3", Path("downloads"), PLAIN_PROGRAM) is None


def _episodes(count: int) -> list[Episode]:
    """同じ日に放送された、タイトルだけが違うエピソードを count 件作る。"""
    return [
        Episode(
            id=f"ep{i}", title=f"第{i}回", display_title=f"第{i}回", date="20240415",
            display_date="2024-04-15", broadcast_time="", duration_str="", url="",
        )
        for i in range(count)
    ]


def _make_saved_files(output_dir: Path) -> None:
    """各エピソードの保存済みファイルと、どの回にも合わないファイルを作る。"""
    program_dir = filesystem.program_output_dir(output_dir, PLAIN_PROGRAM)
    program_dir.mkdir(parents=True)
    for episode in _episodes(EPISODE_COUNT):
        (program_dir / f"20240415_番組A_{episode.title}.mp3").write_text("x", encoding="utf-8")
    for i in range(UNRELATED_FILE_COUNT):
        (program_dir / f"20240501_番組A_別の回{i}.mp3").write_text("x", encoding="utf-8")


def test_get_downloaded_episode_keys_stats_only_matched_files(tmp_path: Path) -> None:
    """保存済みの一括判定で、エピソード数 × ファイル数の stat をしない。

    名前が合ったファイルだけを stat するため、エピソードを増やしても増える stat は合ったファイルの数だけ。
    """
    _make_saved_files(tmp_path)
    one, many = _episodes(1), _episodes(EPISODE_COUNT)
    # マニフェストとフォルダ走査のキャッシュを温めてから測る
    manifest.get_downloaded_episode_keys(tmp_path, PLAIN_PROGRAM, many)

    keys: set[str] = set()
    calls_one = _count_fs_calls(lambda: manifest.get_downloaded_episode_keys(tmp_path, PLAIN_PROGRAM, one))
    calls_many = _count_fs_calls(lambda: keys.update(manifest.get_downloaded_episode_keys(tmp_path, PLAIN_PROGRAM, many)))

    assert keys == {episode.id for episode in many}
    assert calls_many - calls_one == EPISODE_COUNT - 1


def test_get_downloaded_episode_keys_sanitizes_each_title_once(tmp_path: Path) -> None:
    """タイトルの無害化 (yt-dlp) は、ファイルごとではなくエピソードごとに 1 回だけ行う。"""
    import yt_dlp.utils

    _make_saved_files(tmp_path)
    with patch("yt_dlp.utils.sanitize_filename", wraps=yt_dlp.utils.sanitize_filename) as sanitize_mock:
        manifest.get_downloaded_episode_keys(tmp_path, PLAIN_PROGRAM, _episodes(EPISODE_COUNT))

    assert sanitize_mock.call_count == EPISODE_COUNT
