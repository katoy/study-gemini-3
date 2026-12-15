"""HTTP リクエストと リトライロジックの共通処理."""

import asyncio
import logging
from collections.abc import Callable
from typing import TypeVar

import httpx

from .constants import HTTP_RETRY_BASE_DELAY, HTTP_RETRY_COUNT
from .errors import HTTPError, NetworkError

logger = logging.getLogger(__name__)

T = TypeVar("T")

# 定数
HTTP_TIMEOUT_SECONDS = 30
HTTP_RETRY_MAX_DELAY = 60.0


def _backoff_delay(attempt: int, base_delay: float = HTTP_RETRY_BASE_DELAY) -> float:
    """指数バックオフの遅延秒数を計算する.

    Args:
        attempt: リトライ回数（0始まり）
        base_delay: 基本遅延秒数

    Returns:
        待ち秒数（最大 HTTP_RETRY_MAX_DELAY）
    """
    delay = base_delay * (2**attempt)
    return min(delay, HTTP_RETRY_MAX_DELAY)


async def http_get_json_async(
    client: httpx.AsyncClient,
    url: str,
    timeout: int = HTTP_TIMEOUT_SECONDS,
    max_retries: int = HTTP_RETRY_COUNT,
    base_delay: float = HTTP_RETRY_BASE_DELAY,
    on_retry: Callable[[int, float, str], None] | None = None,
) -> dict | list:
    """HTTP GET リクエストで JSON を取得し、リトライ機能付き.

    Args:
        client: httpx の AsyncClient
        url: リクエスト URL
        timeout: タイムアウト秒数
        max_retries: 最大リトライ回数
        base_delay: 基本遅延秒数
        on_retry: リトライ時のコールバック(試行回数, 待機秒数, メッセージ)

    Returns:
        JSON レスポンス

    Raises:
        HTTPError: HTTP エラー
        NetworkError: ネットワークエラー
    """
    for attempt in range(max_retries):
        try:
            resp = await client.get(url, timeout=timeout)
            resp.raise_for_status()
            return resp.json()

        except httpx.HTTPStatusError as e:
            status = e.response.status_code

            if status == 429:  # Too Many Requests
                if attempt >= max_retries - 1:
                    logger.error(f"HTTPエラー 429 (リトライ上限到達): {url}")
                    raise HTTPError(
                        "Too Many Requests (上限に達しました)",
                        status_code=status,
                        url=url,
                        error_code="HTTP_429_MAX_RETRIES",
                        cause=e,
                    ) from e

                retry_after = e.response.headers.get("Retry-After")
                delay = (
                    float(retry_after)
                    if retry_after
                    else _backoff_delay(attempt, base_delay)
                )
                delay = min(delay, HTTP_RETRY_MAX_DELAY)

                msg = f"429 Too Many Requests: {delay:.1f}s 待機"
                if on_retry:
                    on_retry(attempt + 1, delay, msg)
                else:
                    logger.warning(
                        f"{msg} (attempt {attempt + 1}/{max_retries}): {url}"
                    )

                await asyncio.sleep(delay)
                continue

            if status >= 500 and attempt < max_retries - 1:  # Server error
                delay = _backoff_delay(attempt, base_delay)
                msg = f"HTTPエラー {status}: {delay:.1f}s 待機"
                if on_retry:
                    on_retry(attempt + 1, delay, msg)
                else:
                    logger.warning(
                        f"{msg} (attempt {attempt + 1}/{max_retries}): {url}"
                    )

                await asyncio.sleep(delay)
                continue

            # クライアントエラーは即座に失敗
            logger.error(f"HTTPエラー {status}: {url}")
            raise HTTPError(
                f"HTTP {status} エラー",
                status_code=status,
                url=url,
                error_code=f"HTTP_{status}",
                cause=e,
            ) from e

        except httpx.RequestError as e:
            if attempt < max_retries - 1:
                delay = _backoff_delay(attempt, base_delay)
                msg = f"ネットワークエラー: {delay:.1f}s 待機"
                if on_retry:
                    on_retry(attempt + 1, delay, msg)
                else:
                    logger.warning(
                        f"{msg} (attempt {attempt + 1}/{max_retries}): {url}"
                    )

                await asyncio.sleep(delay)
                continue

            logger.error(f"ネットワークエラー: {url}")
            raise NetworkError(
                f"ネットワークエラー: {e}",
                error_code="NETWORK_ERROR",
                cause=e,
            ) from e

