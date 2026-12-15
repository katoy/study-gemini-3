"""キャッシュユーティリティのテスト."""

import json
import shutil
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from nhk_radio.cache_utils import CacheEntry, clear_cache_dir


class CacheEntryTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path("/tmp/test_cache")
        self.temp_dir.mkdir(exist_ok=True)
        self.cache_path = self.temp_dir / "test.json"
        self.entry = CacheEntry(
            path=self.cache_path,
            data_key="items",
            ttl_seconds=3600,
            schema_version=1,
        )

    def tearDown(self):
        # Clean up
        if self.temp_dir.exists():
            shutil.rmtree(self.temp_dir)

    def test_load_missing_file(self):
        # ファイルが存在しない場合は None を返す
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry.load()
        self.assertIsNone(result)

    def test_load_corrupted_json(self):
        # 破損した JSON の場合は None を返す
        self.cache_path.write_text("invalid json", encoding="utf-8")
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry.load()
        self.assertIsNone(result)

    def test_load_read_error(self):
        # ファイル読み込みエラーの場合は None を返す
        self.cache_path.write_text("{}", encoding="utf-8")
        with patch("nhk_radio.cache_utils.logger"), patch(
            "nhk_radio.cache_utils.Path.read_text",
            side_effect=OSError("permission denied"),
        ):
            result = self.entry.load()
        self.assertIsNone(result)

    def test_load_invalid_schema_version(self):
        # スキーマバージョンが一致しない場合は None を返す
        payload = {
            "schema_version": 2,  # 期待: 1
            "fetched_at": time.time(),
            "items": [{"id": 1}],
        }
        self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry.load()
        self.assertIsNone(result)

    def test_load_expired_cache(self):
        # キャッシュが期限切れの場合は None を返す
        payload = {
            "schema_version": 1,
            "fetched_at": time.time() - 7200,  # 2時間前
            "items": [{"id": 1}],
        }
        self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry.load()
        self.assertIsNone(result)

    def test_load_invalid_fetched_at(self):
        # fetched_at が無効な場合は None を返す
        for invalid_value in [True, False, "string", None]:
            with self.subTest(fetched_at=invalid_value):
                payload = {
                    "schema_version": 1,
                    "fetched_at": invalid_value,
                    "items": [{"id": 1}],
                }
                self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
                with patch("nhk_radio.cache_utils.logger"):
                    result = self.entry.load()
                self.assertIsNone(result)

    def test_load_invalid_items_type(self):
        # items がリストでない場合は None を返す
        payload = {
            "schema_version": 1,
            "fetched_at": time.time(),
            "items": {"id": 1},  # dict instead of list
        }
        self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry.load()
        self.assertIsNone(result)

    def test_load_valid_cache(self):
        # 有効なキャッシュを読み込む
        items = [{"id": 1, "name": "test1"}, {"id": 2, "name": "test2"}]
        payload = {
            "schema_version": 1,
            "fetched_at": time.time(),
            "items": items,
        }
        self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        result = self.entry.load()
        self.assertEqual(result, items)

    def test_load_filters_non_dict_items(self):
        # リスト内の dict 以外は除外
        items = [{"id": 1}, "string", 123, {"id": 2}]
        payload = {
            "schema_version": 1,
            "fetched_at": time.time(),
            "items": items,
        }
        self.cache_path.write_text(json.dumps(payload), encoding="utf-8")
        result = self.entry.load()
        self.assertEqual(result, [{"id": 1}, {"id": 2}])

    def test_save_success(self):
        # キャッシュを正常に保存
        data = [{"id": 1}, {"id": 2}]
        result = self.entry.save(data)
        self.assertTrue(result)
        self.assertTrue(self.cache_path.exists())

        # 保存内容を確認
        payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["items"], data)
        self.assertIn("fetched_at", payload)

    def test_save_with_metadata(self):
        # メタデータ付きで保存
        data = [{"id": 1}]
        metadata = {"total": 1, "extra": "value"}
        result = self.entry.save(data, metadata=metadata)
        self.assertTrue(result)

        payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        self.assertEqual(payload["total"], 1)
        self.assertEqual(payload["extra"], "value")

    def test_save_creates_parent_directories(self):
        # 親ディレクトリを自動作成
        nested_path = self.temp_dir / "sub" / "dir" / "cache.json"
        entry = CacheEntry(
            path=nested_path,
            data_key="items",
            ttl_seconds=3600,
        )
        result = entry.save([{"id": 1}])
        self.assertTrue(result)
        self.assertTrue(nested_path.exists())

    def test_save_uses_atomic_write(self):
        # アトミックライト（.tmp ファイルが使われてから消える）を確認
        data = [{"id": 1}]
        result = self.entry.save(data)
        self.assertTrue(result)
        # .tmp ファイルは消えているはず
        tmp_path = self.cache_path.with_suffix(".tmp")
        self.assertFalse(tmp_path.exists())

    def test_save_write_error(self):
        # 書き込みエラーの場合は False を返す
        entry = CacheEntry(
            path=Path("/root/no_permission.json"),  # 書き込み不可能なパス
            data_key="items",
            ttl_seconds=3600,
        )
        with patch("nhk_radio.cache_utils.logger"):
            result = entry.save([{"id": 1}])
        self.assertFalse(result)

    def test_clear_success(self):
        # キャッシュを正常に削除
        self.cache_path.write_text("{}", encoding="utf-8")
        self.assertTrue(self.cache_path.exists())

        result = self.entry.clear()
        self.assertTrue(result)
        self.assertFalse(self.cache_path.exists())

    def test_clear_missing_file(self):
        # ファイルが存在しない場合も True を返す
        self.assertFalse(self.cache_path.exists())
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry.clear()
        self.assertTrue(result)

    def test_clear_error(self):
        # 削除エラーの場合は False を返す
        self.cache_path.write_text("{}", encoding="utf-8")
        with patch(
            "nhk_radio.cache_utils.Path.unlink", side_effect=OSError("permission denied")
        ), patch("nhk_radio.cache_utils.logger"):
            result = self.entry.clear()
        self.assertFalse(result)

    def test_load_json_missing_file(self):
        # _load_json で存在しないファイル
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry._load_json()
        self.assertIsNone(result)

    def test_load_json_oserror(self):
        # _load_json で OSError
        self.cache_path.write_text("{}", encoding="utf-8")
        with patch(
            "nhk_radio.cache_utils.Path.read_text", side_effect=OSError("error")
        ), patch("nhk_radio.cache_utils.logger"):
            result = self.entry._load_json()
        self.assertIsNone(result)

    def test_load_json_json_decode_error(self):
        # _load_json で JSONDecodeError
        self.cache_path.write_text("not json", encoding="utf-8")
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry._load_json()
        self.assertIsNone(result)

    def test_validate_cache_non_dict_payload(self):
        # ペイロードが辞書ではない
        with patch("nhk_radio.cache_utils.logger"):
            result = self.entry._validate_cache([])
        self.assertFalse(result)


class ClearCacheDirTest(unittest.TestCase):
    def setUp(self):
        self.cache_dir = Path("/tmp/test_cache_dir")
        self.cache_dir.mkdir(exist_ok=True)

    def tearDown(self):
        if self.cache_dir.exists():
            shutil.rmtree(self.cache_dir)

    def test_clear_cache_dir_missing_directory(self):
        # ディレクトリが存在しない場合は 0 を返す
        missing_dir = Path("/tmp/nonexistent_cache_dir")
        with patch("nhk_radio.cache_utils.logger"):
            result = clear_cache_dir(missing_dir)
        self.assertEqual(result, 0)

    def test_clear_cache_dir_success(self):
        # JSON と TMP ファイルを削除
        json_file = self.cache_dir / "cache.json"
        tmp_file = self.cache_dir / "cache.tmp"
        other_file = self.cache_dir / "other.txt"

        json_file.write_text("{}", encoding="utf-8")
        tmp_file.write_text("{}", encoding="utf-8")
        other_file.write_text("text", encoding="utf-8")

        with patch("nhk_radio.cache_utils.logger"):
            result = clear_cache_dir(self.cache_dir)

        self.assertEqual(result, 2)  # JSON と TMP のみ削除
        self.assertFalse(json_file.exists())
        self.assertFalse(tmp_file.exists())
        self.assertTrue(other_file.exists())

    def test_clear_cache_dir_skip_directories(self):
        # ディレクトリをスキップ
        subdir = self.cache_dir / "subdir"
        subdir.mkdir(exist_ok=True)
        json_file = self.cache_dir / "cache.json"
        json_file.write_text("{}", encoding="utf-8")

        with patch("nhk_radio.cache_utils.logger"):
            result = clear_cache_dir(self.cache_dir)

        self.assertEqual(result, 1)  # JSON のみ削除
        self.assertTrue(subdir.exists())

    def test_clear_cache_dir_delete_error(self):
        # ファイル削除エラーでも continue する
        json_file = self.cache_dir / "cache.json"
        json_file.write_text("{}", encoding="utf-8")

        with patch(
            "nhk_radio.cache_utils.Path.unlink", side_effect=OSError("error")
        ), patch("nhk_radio.cache_utils.logger"):
            result = clear_cache_dir(self.cache_dir)

        self.assertEqual(result, 0)
        self.assertTrue(json_file.exists())  # 削除されていない
