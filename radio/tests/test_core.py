import asyncio
import email.utils
import unittest
from unittest.mock import AsyncMock, MagicMock, call, patch

import httpx
import pytest
import yt_dlp  # type: ignore[import-untyped]  # type: ignore[import-untyped]

from nhk_radio import core
from nhk_radio.types import Episode, Program


class CoreHelpersTest(unittest.TestCase):
    def test_http_get_json_async_retries_on_request_error(self):
        # リクエストエラー → バックオフ → 成功
        mock_resp = unittest.mock.Mock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        mock_client = unittest.mock.AsyncMock()
        mock_client.get = unittest.mock.AsyncMock(
            side_effect=[
                httpx.RequestError("connection 1"),
                httpx.RequestError("connection 2"),
                mock_resp,
            ]
        )

        # 実際には待たず、指数バックオフの待ち時間だけを確かめる
        with (
            patch("nhk_radio.core.logger"),
            patch("nhk_radio.core.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
        ):
            result = asyncio.run(core.http_get_json_async(mock_client, "https://example.com"))
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mock_client.get.call_count, 3)
        self.assertEqual(
            sleep_mock.await_args_list,
            [call(core.HTTP_RETRY_BASE_DELAY), call(core.HTTP_RETRY_BASE_DELAY * 2)],
        )

    def test_http_get_json_async_retries_on_429(self):
        # 429 エラー → バックオフ → 成功
        mock_resp = unittest.mock.Mock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = unittest.mock.Mock()
        error_resp.status_code = 429
        error_resp.headers = {}

        mock_client = unittest.mock.AsyncMock()
        mock_client.get = unittest.mock.AsyncMock(
            side_effect=[
                httpx.HTTPStatusError("429", request=unittest.mock.Mock(), response=error_resp),
                httpx.HTTPStatusError("429", request=unittest.mock.Mock(), response=error_resp),
                mock_resp,
            ]
        )

        # Retry-After が無いときは指数バックオフで待つ (実際には待たない)
        with (
            patch("nhk_radio.core.logger"),
            patch("nhk_radio.core.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
        ):
            result = asyncio.run(core.http_get_json_async(mock_client, "https://example.com"))
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mock_client.get.call_count, 3)
        self.assertEqual(
            sleep_mock.await_args_list,
            [call(core.HTTP_RETRY_BASE_DELAY), call(core.HTTP_RETRY_BASE_DELAY * 2)],
        )

    def test_http_get_json_async_retries_on_5xx(self):
        # 500 エラー → バックオフ → 成功
        mock_resp = unittest.mock.Mock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = unittest.mock.Mock()
        error_resp.status_code = 503
        error_resp.headers = {}

        mock_client = unittest.mock.AsyncMock()
        mock_client.get = unittest.mock.AsyncMock(
            side_effect=[
                httpx.HTTPStatusError("503", request=unittest.mock.Mock(), response=error_resp),
                mock_resp,
            ]
        )

        with (
            patch("nhk_radio.core.logger"),
            patch("nhk_radio.core.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
        ):
            result = asyncio.run(core.http_get_json_async(mock_client, "https://example.com"))
        self.assertEqual(result, {"ok": True})
        self.assertEqual(mock_client.get.call_count, 2)
        sleep_mock.assert_awaited_once_with(core.HTTP_RETRY_BASE_DELAY)

    def test_http_get_json_async_429_retry_after_header(self):
        # 429 + Retry-After ヘッダー → ヘッダー値を使用
        mock_resp = unittest.mock.Mock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = unittest.mock.Mock()
        error_resp.status_code = 429
        error_resp.headers = {"Retry-After": "1.5"}

        mock_client = unittest.mock.AsyncMock()
        mock_client.get = unittest.mock.AsyncMock(
            side_effect=[
                httpx.HTTPStatusError("429", request=unittest.mock.Mock(), response=error_resp),
                mock_resp,
            ]
        )

        with (
            patch("nhk_radio.core.logger"),
            patch("nhk_radio.core.asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
        ):
            result = asyncio.run(core.http_get_json_async(mock_client, "https://example.com"))
        self.assertEqual(result, {"ok": True})
        sleep_mock.assert_called_once_with(1.5)

    def test_http_get_json_async_exhausts_retries(self):
        # すべての retry が失敗 → 例外を起こす
        error_resp = unittest.mock.Mock()
        error_resp.status_code = 429
        error_resp.headers = {}

        mock_client = unittest.mock.AsyncMock()
        mock_client.get = unittest.mock.AsyncMock(
            side_effect=httpx.HTTPStatusError("429", request=unittest.mock.Mock(), response=error_resp)
        )

        with (
            patch("nhk_radio.core.logger"),
            patch("nhk_radio.core.asyncio.sleep", new_callable=AsyncMock),
            self.assertRaisesRegex(httpx.HTTPStatusError, "429"),
        ):
            asyncio.run(core.http_get_json_async(mock_client, "https://example.com"))

    def test_fetch_by_genre_async_error(self):
        # ジャンル取得失敗時の空リスト返却 (language 以外)
        # 注: http_get_json_async がリトライするようになったため、
        # RequestError が複数回発生してから最終的に例外になる
        with (
            patch.object(core, "http_get_json_async", side_effect=httpx.RequestError("API Error")),
            patch("nhk_radio.core.logger") as logger_mock
        ):
            result, had_failure = asyncio.run(core._fetch_by_genre_with_status_async("music"))
            self.assertEqual(result, [])
            self.assertTrue(had_failure)
            logger_mock.error.assert_called()

    def test_fetch_episodes_error_cases(self):
        program = Program(site_id="SITE", corner_id="01", title="番組A", url="https://example.com/program", display_title="番組A", display_date="----")
        # ydl.extract_info が None を返すケース
        with patch("yt_dlp.YoutubeDL") as ydl_mock:
            instance = ydl_mock.return_value.__enter__.return_value
            instance.extract_info.return_value = None
            with self.assertRaisesRegex(RuntimeError, "番組情報の取得に失敗しました"):
                core.fetch_episodes(program)

    def test_refresh_episode_list_stale_cache(self):
        program = Program(site_id="SITE", corner_id="01", title="P", url="U", display_title="P", display_date="----")
        stale = [Episode(id="stale", title="stale", display_title="stale", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")]
        with (
            patch.object(core, "fetch_episodes", side_effect=Exception("network-fail")),
            patch.object(core, "load_episode_cache", return_value=stale),
            patch("time.sleep")
        ):
            episodes, source = core.refresh_episode_list(program)
            self.assertEqual(episodes, stale)
            self.assertEqual(source, "stale-cache")
        cached = [Program(title="cached", display_title="cached", display_date="----", site_id="S", corner_id="01", url="U", genre="language", genre_label="語学")]
        with patch.object(core, "load_program_cache", return_value=cached):
            self.assertEqual(core.fetch_program_list("language"), cached)

        fresh = [Program(title="fresh", display_title="fresh", display_date="----", site_id="S", corner_id="01", url="U", genre="language", genre_label="語学")]
        with (
            patch.object(core, "load_program_cache", side_effect=[None]),
            patch.object(core, "_fetch_by_genre_with_status_async", new_callable=AsyncMock, return_value=(fresh, False)),
            patch.object(core, "save_program_cache") as save_mock,
        ):
            self.assertEqual(core.fetch_program_list("language"), fresh)
            save_mock.assert_called_once_with("language", fresh)

        stale_list = [Program(title="stale", display_title="stale", display_date="----", site_id="S", corner_id="01", url="U")]
        with (
            patch.object(core, "load_program_cache", side_effect=[None, stale_list]),
            patch.object(core, "_fetch_all_with_status_async", new_callable=AsyncMock, return_value=([], False)),
        ):
            self.assertEqual(core.fetch_program_list(None), stale_list)

    def test_url_to_program_and_resolve_program_from_url(self):
        self.assertIsNone(core.url_to_program("https://example.com"))
        self.assertIsNone(core.resolve_program_from_url("https://example.com"))
        parsed = core.url_to_program("https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01")
        self.assertEqual(parsed.site_id, "SITE")

        cached_program = Program(
            title="番組A",
            display_title="番組A",
            display_date="2024-04-15(月)",
            genre="language",
            genre_label="語学",
            site_id="SITE",
            corner_id="01",
            url="https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01",
        )
        with patch.object(core, "load_program_cache", return_value=[cached_program]) as load_cache_mock:
            resolved = core.resolve_program_from_url("https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01")

        self.assertEqual(resolved, cached_program)
        load_cache_mock.assert_called_once_with(None)

        with patch.object(core, "load_program_cache", side_effect=[None, None]) as load_cache_mock:
            resolved = core.resolve_program_from_url(
                "https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01",
                genre="music",
            )

        self.assertEqual(resolved.title, "SITE_01")
        self.assertEqual(resolved.genre, "music")
        self.assertEqual(resolved.genre_label, "音楽")
        self.assertEqual(resolved.genres, ("music",))
        self.assertEqual(resolved.genre_labels, ("音楽",))
        self.assertEqual(load_cache_mock.call_count, 2)

    def test_resolve_program_from_url_without_match_or_genre(self):
        """キャッシュに同じ番組が無く、ジャンルの指定も無ければ URL から作った番組をそのまま返す。"""
        other_program = Program(
            title="番組B", display_title="番組B", display_date="2024-04-15(月)",
            site_id="OTHER", corner_id="01",
            url="https://www.nhk.or.jp/radio/ondemand/detail.html?p=OTHER_01",
        )
        url = "https://www.nhk.or.jp/radio/ondemand/detail.html?p=SITE_01"
        with patch.object(core, "load_program_cache", return_value=[other_program]):
            resolved = core.resolve_program_from_url(url)

        self.assertEqual(resolved, core.url_to_program(url))
        self.assertIsNone(resolved.genre)

    def test_fetch_all_skips_duplicate_new_arrival_corners(self):
        """最新追加の一覧に同じ番組が重なっても、1 件だけにする。"""
        corner = {"series_site_id": "SITE", "corner_site_id": "01", "title": "番組A"}
        with (
            patch.object(core, "NHK_GENRES", ["music"]),
            patch.object(
                core,
                "http_get_json_async",
                new_callable=AsyncMock,
                side_effect=[{"corners": [corner, dict(corner)]}, {"series": []}],
            ),
            patch("nhk_radio.core.logger"),
        ):
            programs, had_failure = asyncio.run(core._fetch_all_with_status_async())
        self.assertEqual([(p.site_id, p.corner_id) for p in programs], [("SITE", "01")])
        self.assertFalse(had_failure)

    def test_make_entry_with_corner_name_and_genre(self):
        entry = core._make_entry(
            {
                "series_site_id": "SITE",
                "corner_site_id": "01",
                "corner_name": "コーナー",
                "genre_label": "語学講座",
            },
            genre="language",
        )
        self.assertEqual(entry.title, "コーナー")
        self.assertEqual(entry.display_title, "コーナー")
        self.assertEqual(entry.genre, "language")
        self.assertEqual(entry.genres, ("language",))
        self.assertEqual(entry.genre_labels, ("語学講座",))

    def test_fetch_all_concurrency_limited(self):
        """_fetch_all_with_status_async() が MAX_CONCURRENT_API_REQUESTS を超える同時リクエストを送らないことを確認"""
        from nhk_radio.constants import MAX_CONCURRENT_API_REQUESTS

        concurrent_count = 0
        max_concurrent = 0
        lock = asyncio.Lock()

        async def mock_http_get_json_async(client, url, **kwargs):
            nonlocal concurrent_count, max_concurrent
            async with lock:
                concurrent_count += 1
                max_concurrent = max(max_concurrent, concurrent_count)
            try:
                await asyncio.sleep(0.05)
                return {"series": []}
            finally:
                async with lock:
                    concurrent_count -= 1

        with (
            patch.object(core, "NHK_GENRES", ["language", "music", "news", "drama", "sports", "documentary", "variety"]),
            patch.object(core, "http_get_json_async", new_callable=AsyncMock, side_effect=mock_http_get_json_async),
            patch("nhk_radio.core.logger"),
        ):
            asyncio.run(core._fetch_all_with_status_async())
        self.assertLessEqual(max_concurrent, MAX_CONCURRENT_API_REQUESTS)

    def test_fetch_all_merges_genres_and_falls_back(self):
        # http_get_json_async をモック
        with (
            patch.object(core, "NHK_GENRES", ["hobby", "music"]),
            patch.object(
                core,
                "http_get_json_async",
                new_callable=AsyncMock,
                side_effect=[
                    {
                        "corners": [
                            {
                                "series_site_id": "SITE",
                                "corner_site_id": "01",
                                "title": "番組A",
                                "genre_label": "新番組",
                            }
                        ]
                    },
                    {
                        "series": [
                            {
                                "series_site_id": "SITE",
                                "corner_site_id": "01",
                                "title": "番組A",
                                "genre_label": "趣味/教養",
                            }
                        ]
                    },
                    {"series": [{"series_site_id": "S2", "corner_site_id": "02", "title": "番組B"}]},
                ],
            ),
        ):
            programs, had_failure = asyncio.run(core._fetch_all_with_status_async())
        self.assertFalse(had_failure)
        self.assertEqual(len(programs), 2)
        self.assertEqual(programs[0].genre, "hobby")
        self.assertEqual(programs[0].genre_labels, ("新番組", "趣味/教養"))
        self.assertEqual(programs[1].genre, "music")

        with (
            patch.object(core, "NHK_GENRES", ["language"]),
            patch.object(core, "http_get_json_async", new_callable=AsyncMock, side_effect=httpx.RequestError("x")),
        ):
            res, had_failure = asyncio.run(core._fetch_all_with_status_async())
            self.assertEqual(res, [])
            self.assertTrue(had_failure)

    def test_fetch_by_genre_success_and_failure_paths(self):
        with patch.object(
            core,
            "http_get_json_async",
            new_callable=AsyncMock,
            return_value={"series": [{"site_id": "SITE", "title": "番組A"}]},
        ):
            programs, had_failure = asyncio.run(core._fetch_by_genre_with_status_async("music"))
        self.assertEqual(len(programs), 1)
        self.assertFalse(had_failure)

        with patch.object(core, "http_get_json_async", new_callable=AsyncMock, side_effect=httpx.HTTPError("bad")):
            self.assertEqual(asyncio.run(core._fetch_by_genre_with_status_async("language")), ([], True))
            self.assertEqual(asyncio.run(core._fetch_by_genre_with_status_async("news")), ([], True))

    def test_parse_episode_info_and_report_fetch_result(self):
        parsed = core._parse_episode_info(
            {"id": "ep1", "title": "第1回", "upload_date": "20240415", "duration": 60}
        )
        self.assertIn("ep1", parsed.url)
        # ep_id がある場合は stream URL より NHK プレイヤー URL を優先する（期限切れ防止）
        parsed_absolute = core._parse_episode_info({"id": "ep1", "url": "https://example.com"})
        self.assertEqual(parsed_absolute.url, "https://www.nhk.or.jp/radio/player/ondemand.html?p=ep1")

    def test_fetch_episodes_success_and_failure(self):
        program = Program(site_id="SITE", corner_id="01", title="番組A", url="https://example.com/program", display_title="番組A", display_date="----")

        # yt_dlp.YoutubeDL をモック
        mock_info = {
            "entries": [
                {"id": "ep-1", "title": "第1回", "url": "https://example.com/ep1"}
            ]
        }

        with patch("yt_dlp.YoutubeDL") as ydl_mock:
            instance = ydl_mock.return_value.__enter__.return_value
            instance.extract_info.return_value = mock_info

            episodes = core.fetch_episodes(program)
            self.assertEqual(len(episodes), 1)
            self.assertEqual(episodes[0].id, "ep-1")

        with patch("yt_dlp.YoutubeDL") as ydl_mock:
            instance = ydl_mock.return_value.__enter__.return_value
            instance.extract_info.side_effect = Exception("failed to fetch")

            with self.assertRaisesRegex(RuntimeError, "failed to fetch"):
                core.fetch_episodes(program)

        with patch("yt_dlp.YoutubeDL") as ydl_mock:
            instance = ydl_mock.return_value.__enter__.return_value
            instance.extract_info.side_effect = yt_dlp.utils.DownloadError("playlist parse error")

            with self.assertRaisesRegex(RuntimeError, "番組情報の解析に失敗しました: playlist parse error"):
                core.fetch_episodes(program)

    def test_get_episode_list_and_refresh_episode_list_paths(self):
        program = Program(site_id="SITE", corner_id="01", title="番組A", url="https://example.com/program", display_title="番組A", display_date="----")
        cached = [Episode(id="cached", title="t", display_title="t", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")]
        with patch.object(core, "load_episode_cache", return_value=cached):
            self.assertEqual(core.get_episode_list(program), (cached, "cache"))

        with patch.object(core, "refresh_episode_list", return_value=([], "network")) as refresh_mock:
            self.assertEqual(core.get_episode_list(program, use_cache=False), ([], "network"))
            refresh_mock.assert_called_once_with(program, retry_delay=1.0)

        with (
            patch.object(core, "load_episode_cache", return_value=None),
            patch.object(core, "refresh_episode_list", return_value=([], "network")) as refresh_mock,
        ):
            self.assertEqual(core.get_episode_list(program), ([], "network"))
            refresh_mock.assert_called_once_with(program, retry_delay=1.0)

        with (
            patch.object(core, "fetch_episodes", return_value=[]) as fetch_mock,
            patch.object(core, "save_episode_cache") as save_cache_mock,
        ):
            episodes, source = core.refresh_episode_list(program)
        self.assertEqual((episodes, source), ([], "network"))
        fetch_mock.assert_called_once_with(program)
        save_cache_mock.assert_called_once_with(program, [])

        expected = [Episode(id="ep-1", title="第1回", display_title="第1回", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="https://example.com/ep1")]
        with (
            patch.object(core, "fetch_episodes", side_effect=[RuntimeError("timeout"), expected]) as fetch_mock,
            patch.object(core, "save_episode_cache") as save_cache_mock,
            patch.object(core.time, "sleep") as sleep_mock,
        ):
            episodes, source = core.refresh_episode_list(program, retry_delay=0.25)
        self.assertEqual((episodes, source), (expected, "network"))
        self.assertEqual(fetch_mock.call_count, 2)
        sleep_mock.assert_called_once_with(0.25)
        save_cache_mock.assert_called_once_with(program, expected)

        stale_ep = [Episode(id="stale", title="t", display_title="t", date="2024-04-15", display_date="2024-04-15", broadcast_time="", duration_str="", url="")]
        with (
            patch.object(core, "fetch_episodes", side_effect=[RuntimeError("timeout"), RuntimeError("timeout"), RuntimeError("timeout")]),
            patch.object(core, "load_episode_cache", return_value=stale_ep),
            patch.object(core.time, "sleep"),
        ):
            self.assertEqual(core.refresh_episode_list(program), (stale_ep, "stale-cache"))

        with (
            patch.object(core, "fetch_episodes", side_effect=[RuntimeError("timeout"), RuntimeError("timeout"), RuntimeError("timeout")]),
            patch.object(core, "load_episode_cache", return_value=None),
            patch.object(core.time, "sleep"),
            self.assertRaisesRegex(RuntimeError, "timeout"),
        ):
            core.refresh_episode_list(program)

    @patch("nhk_radio.core.http_get_json_async")
    def test_fetch_program_list_async_non_dict_response(self, mock_http):
        """API レスポンスが dict でない場合をテスト（core.py L227 カバレッジ）。"""
        import asyncio

        async def mock_get(*args, **kwargs):
            # 非 dict レスポンス（リストなど）をシミュレート
            return []

        mock_http.side_effect = mock_get

        # 実際の .cache に新しい番組一覧があると API を呼ばずに返ってしまうため、キャッシュは空として扱う
        with (
            patch.object(core, "load_program_cache", return_value=None) as load_cache_mock,
            patch.object(core, "save_program_cache") as save_cache_mock,
        ):
            # fetch_program_list_async は非 dict レスポンスでも安全に処理されることを確認
            result = asyncio.run(core.fetch_program_list_async())
        # 非 dict レスポンスではプログラムが取得されないはず
        self.assertEqual(result, [])
        # 新しいキャッシュと古いキャッシュの両方を探し、空の一覧は保存しない
        self.assertEqual(load_cache_mock.call_count, 2)
        save_cache_mock.assert_not_called()


class EpisodeUrlRegressionTest(unittest.TestCase):
    """
    エピソード URL が期限付き m3u8 ストリーム URL になるバグの再発防止テスト。

    修正前: info["url"] (vod-stream.nhk.jp の m3u8) をそのまま保存 → キャッシュ後に期限切れ
    修正後: ep_id がある場合は常に NHK プレイヤー URL を使用 → yt-dlp がダウンロード時に最新 URL を取得
    """

    PROGRAM = Program(site_id="M65G6QLKMY", corner_id="01", title="P", url="U", display_title="P", display_date="----")
    STREAM_URL = "https://vod-stream.nhk.jp/radioondemand/r/M65G6QLKMY/s/stream_M65G6QLKMY_abc123/index_48k.m3u8"

    def test_episode_url_is_nhk_player_not_stream_when_ep_id_present(self):
        """ep_id がある場合、期限付きストリーム URL ではなく NHK プレイヤー URL を使う。"""
        info = {"id": "M65G6QLKMY_01_4311868", "url": self.STREAM_URL}
        parsed = core._parse_episode_info(info)
        self.assertNotIn("vod-stream.nhk.jp", parsed.url, "ストリーム URL が保存されている（期限切れバグ再発）")
        self.assertIn("nhk.or.jp/radio/player", parsed.url)
        self.assertIn("M65G6QLKMY_01_4311868", parsed.url)

    def test_episode_player_url_format(self):
        """生成される URL が NHK プレイヤーの正しい形式になっている。"""
        info = {"id": "M65G6QLKMY_01_4311868", "url": self.STREAM_URL}
        parsed = core._parse_episode_info(info)
        expected = "https://www.nhk.or.jp/radio/player/ondemand.html?p=M65G6QLKMY_01_4311868"
        self.assertEqual(parsed.url, expected)

    def test_episode_id_not_duplicated_in_url(self):
        """ep_id が URL 内で二重になっていない（旧バグ: ?p=M65G6QLKMY_01_M65G6QLKMY_01_4311868）。"""
        info = {"id": "M65G6QLKMY_01_4311868", "url": self.STREAM_URL}
        parsed = core._parse_episode_info(info)
        self.assertNotIn(
            "M65G6QLKMY_01_M65G6QLKMY_01", parsed.url, "ep_id が二重になっている（テンプレートバグ再発）"
        )

    def test_fallback_to_webpage_url_when_no_ep_id(self):
        """ep_id がない場合は webpage_url にフォールバックする。"""
        info = {
            "url": self.STREAM_URL,
            "webpage_url": "https://www.nhk.or.jp/radio/player/ondemand.html?p=M65G6QLKMY_01",
        }
        parsed = core._parse_episode_info(info)
        self.assertEqual(parsed.url, "https://www.nhk.or.jp/radio/player/ondemand.html?p=M65G6QLKMY_01")

    def test_fallback_to_stream_url_when_no_ep_id_and_no_webpage_url(self):
        """ep_id も webpage_url もない場合は url にフォールバックする。"""
        info = {"url": self.STREAM_URL}
        parsed = core._parse_episode_info(info)
        self.assertEqual(parsed.url, self.STREAM_URL)

    def test_merge_program_genres_with_no_primary_label(self):
        """primary_label が未設定で primary_genre がある場合、_genre_label() で label を取得。"""
        from nhk_radio.text import _genre_label
        program = Program(
            title="Test", display_title="Test", display_date="2024-01-01",
            site_id="S", corner_id="C", url="", genre="education", genre_label="",  # label empty
            genres=(), genre_labels=()
        )
        merged = core._merge_program_genres(program)
        # primary_genre="education" → _genre_label("education") = "教養"
        self.assertEqual(merged.genre_label, _genre_label("education"))


class RetryHelpersTest(unittest.TestCase):
    """再試行の待ち時間を決める補助関数のテスト。"""

    def test_backoff_delay(self):
        self.assertEqual(core._backoff_delay(0), core.HTTP_RETRY_BASE_DELAY)
        self.assertEqual(core._backoff_delay(1), core.HTTP_RETRY_BASE_DELAY * 2)
        self.assertEqual(core._backoff_delay(2, 1.0), 4.0)
        # 上限を超えない
        self.assertEqual(core._backoff_delay(20), core.HTTP_RETRY_MAX_DELAY)

    def test_parse_retry_after(self):
        now = 1_000_000.0
        self.assertIsNone(core._parse_retry_after(None, now))
        self.assertIsNone(core._parse_retry_after("", now))
        self.assertEqual(core._parse_retry_after("3", now), 3.0)
        self.assertEqual(core._parse_retry_after("1.5", now), 1.5)
        # HTTP 日付は now からの残り秒数、過去の日付は 0 にする
        self.assertEqual(core._parse_retry_after(email.utils.formatdate(now + 7, usegmt=True), now), 7.0)
        self.assertEqual(core._parse_retry_after(email.utils.formatdate(now - 60, usegmt=True), now), 0.0)
        self.assertIsNone(core._parse_retry_after("invalid-date", now))

    def test_describe_ytdlp_error(self):
        self.assertIn("ffmpeg が見つからない", core._describe_ytdlp_error("ERROR: FFmpeg not found"))
        self.assertIn("ネットワーク接続", core._describe_ytdlp_error("Connection refused"))
        self.assertIn("ネットワーク接続", core._describe_ytdlp_error("Read TIMEOUT"))
        self.assertEqual(core._describe_ytdlp_error("bad data"), "番組情報の解析に失敗しました: bad data")


class CollectProgramsTest(unittest.TestCase):
    """API の応答から番組一覧を作る _collect_programs のテスト。"""

    A = {"series_site_id": "A", "corner_site_id": "01", "title": "番組A"}
    B = {"series_site_id": "B", "corner_site_id": "01", "title": "番組B"}
    C = {"series_site_id": "C", "corner_site_id": "01", "title": "番組C"}

    def test_program_key(self):
        self.assertEqual(core._program_key({"series_site_id": "S", "corner_site_id": "01"}), ("S", "01"))
        self.assertEqual(core._program_key({}), ("", ""))

    def test_duplicates_across_genres_are_merged_in_first_position(self):
        """複数のジャンルに出る番組は 1 件にまとめ、最初に現れた位置のままジャンルを足す。"""
        programs, had_failure = core._collect_programs(
            {"corners": [self.A, dict(self.A)]},
            [
                ("music", {"series": [self.B, self.A]}),
                ("hobby", {"series": [dict(self.B, genre_label="趣味"), self.C, self.A]}),
            ],
        )
        self.assertFalse(had_failure)
        self.assertEqual([p.site_id for p in programs], ["A", "B", "C"])
        program_a, program_b, program_c = programs
        # 最新追加の番組には、後から現れたジャンルが順に足される
        self.assertEqual(program_a.genre, "music")
        self.assertEqual(program_a.genres, ("music", "hobby"))
        self.assertEqual(program_a.genre_labels, ("音楽", "教養・趣味"))
        # ジャンル別で初めて現れた番組には、2 つ目のジャンルと API のジャンル名が足される
        self.assertEqual(program_b.genre, "music")
        self.assertEqual(program_b.genres, ("music", "hobby"))
        self.assertEqual(program_b.genre_labels, ("音楽", "趣味"))
        self.assertEqual(program_c.genres, ("hobby",))

    def test_non_dict_responses_mark_failure(self):
        """dict でない応答 (取得失敗の None を含む) は失敗として数え、ほかの応答の番組は残す。"""
        programs, had_failure = core._collect_programs(None, [("music", None), ("hobby", {"series": [self.A]})])
        self.assertTrue(had_failure)
        self.assertEqual([(p.site_id, p.genre) for p in programs], [("A", "hobby")])

        self.assertEqual(core._collect_programs({"corners": []}, [("music", [])]), ([], True))
        self.assertEqual(core._collect_programs([], []), ([], True))

    def test_all_dict_responses_have_no_failure(self):
        programs, had_failure = core._collect_programs({"corners": [self.A]}, [("music", {"series": []})])
        self.assertFalse(had_failure)
        self.assertEqual([p.site_id for p in programs], ["A"])
        self.assertIsNone(programs[0].genre)


class CoreErrorPathTest(unittest.TestCase):
    """API 取得、エピソード取得、キャッシュ更新の例外的な経路。"""

    def test_core_fetch_by_genre_unknown_error(self):
        # core.py: 223 (fetch_by_genre_async error log)
        with (
            patch("httpx.AsyncClient.get", side_effect=Exception("err")),
            patch("nhk_radio.core.logger") as mock_logger
        ):
            import asyncio
            res = asyncio.run(core._fetch_by_genre_with_status_async("unknown_genre"))
            self.assertEqual(res, ([], True))
            mock_logger.error.assert_called()

    def test_core_refresh_episode_list_exhausted(self):
        # core.py: 318, 321 (stale cache fail path)
        program = {"site_id": "S", "corner_id": "01", "title": "P", "url": "U"}
        with (
            patch.object(core, "fetch_episodes", side_effect=Exception("network-fail")),
            patch.object(core, "load_episode_cache", return_value=None),
            patch("time.sleep"), self.assertRaisesRegex(RuntimeError, "network-fail")
        ):
            core.refresh_episode_list(program)

    def test_http_get_json_async_executes_body(self):
        # core.py: 45-46 (http_get_json_async actual execution)
        import asyncio
        from unittest.mock import AsyncMock
        mock_resp = MagicMock()
        mock_resp.json = MagicMock(return_value={"k": "v"})
        mock_resp.raise_for_status = MagicMock()
        client = MagicMock()
        client.get = AsyncMock(return_value=mock_resp)
        result = asyncio.run(core.http_get_json_async(client, "https://e.com"))
        self.assertEqual(result, {"k": "v"})
        mock_resp.raise_for_status.assert_called_once()

    def test_fetch_all_with_status_async_merges_genre_over_new_corners(self):
        # core.py: 206-207 (genre補完パス: corner が new_arrivals と重複した時 genre を上書き)
        import asyncio
        from unittest.mock import AsyncMock
        new_corners = {
            "corners": [
                {"series_site_id": "A", "corner_site_id": "01", "title": "番組A"},
            ]
        }

        async def fake_http(client, url, timeout=15):
            if "corners/new_arrivals" in url:
                return new_corners
            if "language" in url:
                return {
                    "series": [
                        {"series_site_id": "A", "corner_site_id": "01", "title": "番組A"},
                    ]
                }
            return {"series": []}

        with patch.object(core, "http_get_json_async", new=AsyncMock(side_effect=fake_http)):
            programs, _had_failure = asyncio.run(core._fetch_all_with_status_async())
            self.assertTrue(any(p.site_id == "A" and p.genre == "language" for p in programs))

    def test_fetch_by_genre_with_status_async_non_dict_returns_empty(self):
        # core.py: 228 (data is not dict path)
        import asyncio
        from unittest.mock import AsyncMock
        with patch.object(core, "http_get_json_async", new=AsyncMock(return_value=[])):
            res = asyncio.run(core._fetch_by_genre_with_status_async("music"))
            self.assertEqual(res, ([], True))

    def test_fetch_episodes_returns_entries(self):
        from nhk_radio.types import Program
        program = Program(
            title="P", display_title="P", display_date="----",
            site_id="S", corner_id="01", url="https://example.com/p",
        )
        mock_info = {"entries": [{"id": "ep-1", "title": "第1回"}]}
        with patch("yt_dlp.YoutubeDL") as ydl_mock:
            instance = ydl_mock.return_value.__enter__.return_value
            instance.extract_info.return_value = mock_info
            episodes = core.fetch_episodes(program)
            self.assertEqual(len(episodes), 1)

    def test_refresh_episode_list_returns_fresh_even_when_save_cache_fails(self):
        # core.py: save_episode_cache 失敗時でも取得済みエピソードを返す
        from nhk_radio.types import Episode, Program
        program = Program(
            title="P", display_title="P", display_date="----",
            site_id="S", corner_id="01", url="U",
        )
        fresh = [Episode(
            id="ep1", title="E", display_title="E",
            date="20240415", display_date="2024-04-15",
            broadcast_time="", duration_str="", url="",
        )]
        with (
            patch.object(core, "fetch_episodes", return_value=fresh),
            patch.object(core, "save_episode_cache", side_effect=OSError("disk full")),
            patch("nhk_radio.core.logger") as logger_mock,
        ):
            episodes, source = core.refresh_episode_list(program)
        self.assertEqual((episodes, source), (fresh, "network"))
        logger_mock.warning.assert_called()

    def test_http_get_json_async_errors(self):
        # core.py: 50-54, 64-69, 78-80 (HTTP errors)
        import asyncio
        client = MagicMock(spec=httpx.AsyncClient)
        # 再試行の待機は実際には行わない (いずれも 2 回待ってから例外になる)
        sleep_patcher = patch("nhk_radio.core.asyncio.sleep", new_callable=AsyncMock)
        sleep_mock = sleep_patcher.start()
        self.addCleanup(sleep_patcher.stop)
        expected_delays = [call(core.HTTP_RETRY_BASE_DELAY), call(core.HTTP_RETRY_BASE_DELAY * 2)]

        # 1) HTTPStatusError
        resp = MagicMock(spec=httpx.Response)
        resp.status_code = 500
        resp.request = MagicMock()
        resp.raise_for_status.side_effect = httpx.HTTPStatusError("500", request=resp.request, response=resp)
        client.get = AsyncMock(return_value=resp)
        with self.assertRaises(httpx.HTTPStatusError):
            asyncio.run(core.http_get_json_async(client, "url"))
        self.assertEqual(sleep_mock.await_args_list, expected_delays)

        # 2) ConnectError
        sleep_mock.reset_mock()
        client.get = AsyncMock(side_effect=httpx.ConnectError("fail"))
        with self.assertRaises(httpx.ConnectError):
            asyncio.run(core.http_get_json_async(client, "url"))
        self.assertEqual(sleep_mock.await_args_list, expected_delays)

        # 3) RequestError
        sleep_mock.reset_mock()
        client.get = AsyncMock(side_effect=httpx.RequestError("fail"))
        with self.assertRaises(httpx.RequestError):
            asyncio.run(core.http_get_json_async(client, "url"))
        self.assertEqual(sleep_mock.await_args_list, expected_delays)

    def test_fetch_episodes_yt_dlp_error_classification(self):
        # core.py: 312-320 (yt-dlp error msg classification)
        program = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")

        # ffmpeg missing
        with patch("yt_dlp.YoutubeDL") as ydl:
            instance = ydl.return_value.__enter__.return_value
            instance.extract_info.side_effect = yt_dlp.utils.DownloadError("ffmpeg not found")
            with self.assertRaisesRegex(RuntimeError, "ffmpeg"):
                core.fetch_episodes(program)

            # Connection timeout
            instance.extract_info.side_effect = yt_dlp.utils.DownloadError("connection timeout")
            with self.assertRaisesRegex(RuntimeError, "ネットワーク接続"):
                core.fetch_episodes(program)

    def test_make_entry_with_none_genre(self):
        # core.py: 182-184 (if genre: false branch)
        from nhk_radio.core import _make_entry
        s = {"title": "Test Program", "site_id": "S", "corner_id": "C"}
        program = _make_entry(s, genre=None)
        self.assertIsNone(program.genre)
        self.assertEqual(program.genres, ())

    def test_http_get_json_async_retry_after_http_date(self):
        import asyncio
        client = MagicMock(spec=httpx.AsyncClient)
        resp_429 = MagicMock(spec=httpx.Response)
        resp_429.status_code = 429
        resp_429.request = MagicMock()
        # HTTP-date format
        resp_429.headers = {"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"}
        resp_429.raise_for_status.side_effect = httpx.HTTPStatusError("429", request=resp_429.request, response=resp_429)

        resp_200 = MagicMock(spec=httpx.Response)
        resp_200.status_code = 200
        resp_200.json.return_value = {"ok": True}
        resp_200.raise_for_status.return_value = None

        client.get = AsyncMock(side_effect=[resp_429, resp_200])
        with (
            patch("asyncio.sleep", new_callable=AsyncMock) as sleep_mock,
            patch("time.time", return_value=1792567670.0),
        ):
            res = asyncio.run(core.http_get_json_async(client, "http://test"))
            self.assertEqual(res, {"ok": True})
            sleep_mock.assert_called_once()

    def test_http_get_json_async_retry_after_invalid_date(self):
        import asyncio
        client = MagicMock(spec=httpx.AsyncClient)
        resp_429 = MagicMock(spec=httpx.Response)
        resp_429.status_code = 429
        resp_429.request = MagicMock()
        resp_429.headers = {"Retry-After": "invalid-date-string"}
        resp_429.raise_for_status.side_effect = httpx.HTTPStatusError("429", request=resp_429.request, response=resp_429)

        resp_200 = MagicMock(spec=httpx.Response)
        resp_200.status_code = 200
        resp_200.json.return_value = {"ok": True}
        resp_200.raise_for_status.return_value = None

        client.get = AsyncMock(side_effect=[resp_429, resp_200])
        with patch("asyncio.sleep", new_callable=AsyncMock) as sleep_mock:
            res = asyncio.run(core.http_get_json_async(client, "http://test"))
            self.assertEqual(res, {"ok": True})
            sleep_mock.assert_called_once()

    def test_fetch_program_list_async_partial_failure_warning(self):
        import asyncio

        p = Program(title="P", display_title="P", display_date="D", site_id="S", corner_id="C", url="U")
        with (
            patch("nhk_radio.core.load_program_cache", return_value=None),
            patch("nhk_radio.core._fetch_all_with_status_async", new_callable=AsyncMock, return_value=([p], True)),
            patch("nhk_radio.core.save_program_cache") as save_mock,
            patch("nhk_radio.core.logger.warning") as warn_mock,
        ):
            programs = asyncio.run(core.fetch_program_list_async())
            self.assertEqual(len(programs), 1)
            save_mock.assert_not_called()
            warn_mock.assert_called_once()

    def test_info_dict_to_episode_timestamp_fallback(self):
        info = {
            "id": "ep1",
            "title": "Ep 1",
            # 日付に変換できない範囲外の timestamp は、文字列のまま date にする
            "timestamp": 1e20,
        }
        ep = core._parse_episode_info(info)
        self.assertEqual(ep.date, str(int(1e20)))


# ── エピソード取得の例外の扱い ─────────────────

PROGRAM = Program(
    title="番組A", display_title="番組A", display_date="----",
    site_id="SITE", corner_id="01", url="https://example.com/program",
)

NO_INFO_MESSAGE = "番組情報の取得に失敗しました。番組が終了しているか、一時的にアクセスできない可能性があります。"


def test_fetch_episodes_no_info_raises_once_without_rewrap() -> None:
    """extract_info が None のとき、メッセージを包み直さず、エラーログも 1 回だけ出す。"""
    with patch("yt_dlp.YoutubeDL") as ydl_mock, patch.object(core, "logger") as logger_mock:
        ydl_mock.return_value.__enter__.return_value.extract_info.return_value = None
        with pytest.raises(RuntimeError) as exc_info:
            core.fetch_episodes(PROGRAM)

    assert str(exc_info.value) == NO_INFO_MESSAGE
    assert exc_info.value.__cause__ is None
    logger_mock.error.assert_called_once()


def test_fetch_episodes_unexpected_error_is_wrapped_once() -> None:
    """予期しない例外は従来どおり 1 回だけ包み、エラーログも 1 回だけ出す。"""
    with patch("yt_dlp.YoutubeDL") as ydl_mock, patch.object(core, "logger") as logger_mock:
        ydl_mock.return_value.__enter__.return_value.extract_info.side_effect = ValueError("boom")
        with pytest.raises(RuntimeError, match=r"^エピソード取得失敗: boom$"):
            core.fetch_episodes(PROGRAM)

    logger_mock.error.assert_called_once()


def test_fetch_episodes_does_not_pass_ineffective_retries_option() -> None:
    """一覧取得では効かない yt-dlp の retries オプションを渡さない。"""
    with patch("yt_dlp.YoutubeDL") as ydl_mock:
        ydl_mock.return_value.__enter__.return_value.extract_info.return_value = {"entries": []}
        core.fetch_episodes(PROGRAM)

    ydl_opts = ydl_mock.call_args.args[0]
    assert "retries" not in ydl_opts


def test_refresh_episode_list_returns_empty_stale_cache() -> None:
    """取得に失敗しても、空の stale キャッシュがあれば「キャッシュ無し」とみなさずに返す。"""
    with (
        patch.object(core, "fetch_episodes", side_effect=RuntimeError("network-fail")),
        patch.object(core, "load_episode_cache", return_value=[]),
        patch.object(core.time, "sleep"),
    ):
        assert core.refresh_episode_list(PROGRAM) == ([], "stale-cache")


def test_refresh_episode_list_raises_without_stale_cache() -> None:
    """stale キャッシュが無ければ、最後のエラーで失敗する。"""
    with (
        patch.object(core, "fetch_episodes", side_effect=RuntimeError("network-fail")),
        patch.object(core, "load_episode_cache", return_value=None),
        patch.object(core.time, "sleep"),
        pytest.raises(RuntimeError, match="network-fail"),
    ):
        core.refresh_episode_list(PROGRAM)


def test_refresh_episode_list_returns_nonempty_stale_cache() -> None:
    """中身のある stale キャッシュは従来どおり返す。"""
    stale = [Episode(id="s", title="s", display_title="s", date="20240415", display_date="2024-04-15",
                     broadcast_time="", duration_str="", url="")]
    with (
        patch.object(core, "fetch_episodes", side_effect=RuntimeError("network-fail")),
        patch.object(core, "load_episode_cache", return_value=stale),
        patch.object(core.time, "sleep"),
    ):
        assert core.refresh_episode_list(PROGRAM) == (stale, "stale-cache")
