"""HTTP ユーティリティのテスト."""

import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, call, patch

import httpx
import pytest

from nhk_radio.errors import HTTPError, NetworkError
from nhk_radio.http_utils import (
    HTTP_RETRY_MAX_DELAY,
    _backoff_delay,
    http_get_json_async,
)


class BackoffDelayTest(unittest.TestCase):
    def test_backoff_delay_exponential(self):
        # 指数バックオフの計算確認
        result0 = _backoff_delay(0, base_delay=1.0)
        self.assertEqual(result0, 1.0)

        result1 = _backoff_delay(1, base_delay=1.0)
        self.assertEqual(result1, 2.0)

        result2 = _backoff_delay(2, base_delay=1.0)
        self.assertEqual(result2, 4.0)

        result3 = _backoff_delay(3, base_delay=1.0)
        self.assertEqual(result3, 8.0)

    def test_backoff_delay_capped_at_max(self):
        # HTTP_RETRY_MAX_DELAY の上限に達したら capped
        result = _backoff_delay(100, base_delay=1.0)
        self.assertEqual(result, HTTP_RETRY_MAX_DELAY)

    def test_backoff_delay_with_custom_base(self):
        result = _backoff_delay(2, base_delay=0.5)
        self.assertEqual(result, 2.0)


class HTTPGetJsonAsyncTest(unittest.TestCase):
    def test_http_get_json_async_success(self):
        # 最初のリクエストで成功
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": "test"}
        mock_resp.raise_for_status.return_value = None

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)

        result = asyncio.run(
            http_get_json_async(mock_client, "https://example.com")
        )
        self.assertEqual(result, {"data": "test"})
        mock_client.get.assert_called_once()

    def test_http_get_json_async_client_error(self):
        # 4xx エラーは即座に失敗
        error_resp = MagicMock()
        error_resp.status_code = 404
        error_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "404", request=MagicMock(), response=error_resp
            )
        )

        with patch("nhk_radio.http_utils.logger"):
            with pytest.raises(HTTPError) as exc_info:
                asyncio.run(
                    http_get_json_async(mock_client, "https://example.com")
                )
        self.assertEqual(exc_info.value.status_code, 404)
        self.assertEqual(exc_info.value.url, "https://example.com")

    def test_http_get_json_async_429_max_retries(self):
        # 429 リトライ上限到達
        error_resp = MagicMock()
        error_resp.status_code = 429
        error_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "429", request=MagicMock(), response=error_resp
            )
        )

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ):
            with pytest.raises(HTTPError) as exc_info:
                asyncio.run(
                    http_get_json_async(
                        mock_client, "https://example.com", max_retries=2
                    )
                )
        self.assertEqual(exc_info.value.error_code, "HTTP_429_MAX_RETRIES")

    def test_http_get_json_async_429_with_retry_after(self):
        # 429 Retry-After ヘッダ対応
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = MagicMock()
        error_resp.status_code = 429
        error_resp.headers = {"Retry-After": "2.5"}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=[
                httpx.HTTPStatusError(
                    "429", request=MagicMock(), response=error_resp
                ),
                mock_resp,
            ]
        )

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ) as sleep_mock:
            result = asyncio.run(
                http_get_json_async(mock_client, "https://example.com")
            )

        self.assertEqual(result, {"ok": True})
        sleep_mock.assert_called_once_with(2.5)

    def test_http_get_json_async_server_error_retry(self):
        # 500 エラー → バックオフ → 成功
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = MagicMock()
        error_resp.status_code = 503
        error_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=[
                httpx.HTTPStatusError(
                    "503", request=MagicMock(), response=error_resp
                ),
                mock_resp,
            ]
        )

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ) as sleep_mock:
            result = asyncio.run(
                http_get_json_async(mock_client, "https://example.com")
            )

        self.assertEqual(result, {"ok": True})
        sleep_mock.assert_called_once()

    def test_http_get_json_async_network_error_retry(self):
        # ネットワークエラー → バックオフ → 成功
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=[
                httpx.RequestError("connection error"),
                mock_resp,
            ]
        )

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ) as sleep_mock:
            result = asyncio.run(
                http_get_json_async(mock_client, "https://example.com")
            )

        self.assertEqual(result, {"ok": True})
        sleep_mock.assert_called_once()

    def test_http_get_json_async_network_error_max_retries(self):
        # ネットワークエラー リトライ上限到達
        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=httpx.RequestError("connection failed")
        )

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ):
            with pytest.raises(NetworkError) as exc_info:
                asyncio.run(
                    http_get_json_async(
                        mock_client, "https://example.com", max_retries=2
                    )
                )
        self.assertEqual(exc_info.value.error_code, "NETWORK_ERROR")

    def test_http_get_json_async_on_retry_callback_429(self):
        # on_retry コールバック (429)
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = MagicMock()
        error_resp.status_code = 429
        error_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=[
                httpx.HTTPStatusError(
                    "429", request=MagicMock(), response=error_resp
                ),
                mock_resp,
            ]
        )

        callback = MagicMock()

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ):
            result = asyncio.run(
                http_get_json_async(
                    mock_client, "https://example.com", on_retry=callback
                )
            )

        self.assertEqual(result, {"ok": True})
        callback.assert_called_once()
        call_args = callback.call_args[0]
        self.assertEqual(call_args[0], 1)  # attempt
        self.assertIsInstance(call_args[1], float)  # delay

    def test_http_get_json_async_on_retry_callback_server_error(self):
        # on_retry コールバック (5xx)
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        error_resp = MagicMock()
        error_resp.status_code = 500
        error_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=[
                httpx.HTTPStatusError(
                    "500", request=MagicMock(), response=error_resp
                ),
                mock_resp,
            ]
        )

        callback = MagicMock()

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ):
            result = asyncio.run(
                http_get_json_async(
                    mock_client, "https://example.com", on_retry=callback
                )
            )

        self.assertEqual(result, {"ok": True})
        callback.assert_called_once()

    def test_http_get_json_async_on_retry_callback_network_error(self):
        # on_retry コールバック (ネットワークエラー)
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ok": True}
        mock_resp.raise_for_status.return_value = None

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=[
                httpx.RequestError("connection error"),
                mock_resp,
            ]
        )

        callback = MagicMock()

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ):
            result = asyncio.run(
                http_get_json_async(
                    mock_client, "https://example.com", on_retry=callback
                )
            )

        self.assertEqual(result, {"ok": True})
        callback.assert_called_once()

    def test_http_get_json_async_custom_timeout(self):
        # カスタム timeout パラメータ
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"data": "test"}
        mock_resp.raise_for_status.return_value = None

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(return_value=mock_resp)

        result = asyncio.run(
            http_get_json_async(
                mock_client, "https://example.com", timeout=60
            )
        )
        self.assertEqual(result, {"data": "test"})
        mock_client.get.assert_called_once_with(
            "https://example.com", timeout=60
        )

    def test_http_get_json_async_all_retries_fail_server_error(self):
        # 全リトライ失敗 (5xx エラー) - 最後の試行で502が出る
        error_resp = MagicMock()
        error_resp.status_code = 502
        error_resp.headers = {}

        mock_client = AsyncMock()
        mock_client.get = AsyncMock(
            side_effect=httpx.HTTPStatusError(
                "502", request=MagicMock(), response=error_resp
            )
        )

        with patch("nhk_radio.http_utils.logger"), patch(
            "nhk_radio.http_utils.asyncio.sleep", new_callable=AsyncMock
        ) as sleep_mock:
            # max_retries=1の場合、最初の試行で502が出て即座にHTTPErrorを発火
            with pytest.raises(HTTPError) as exc_info:
                asyncio.run(
                    http_get_json_async(
                        mock_client, "https://example.com", max_retries=1
                    )
                )
            self.assertEqual(exc_info.value.status_code, 502)
            # リトライなし
            sleep_mock.assert_not_called()
