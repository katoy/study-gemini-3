"""カスタム例外クラスと共通エラーハンドリング."""

import logging

logger = logging.getLogger(__name__)


class NHKRadioError(Exception):
    """NHK ラジオダウンローダーの基底例外クラス."""

    def __init__(
        self,
        message: str,
        error_code: str | None = None,
        cause: Exception | None = None,
    ):
        """
        Args:
            message: エラーメッセージ
            error_code: エラーコード（エラー分類用）
            cause: 元の例外
        """
        super().__init__(message)
        self.message = message
        self.error_code = error_code
        self.cause = cause


class NetworkError(NHKRadioError):
    """ネットワーク関連のエラー."""

    pass


class HTTPError(NetworkError):
    """HTTP リクエスト関連のエラー."""

    def __init__(
        self,
        message: str,
        status_code: int | None = None,
        url: str | None = None,
        **kwargs,
    ):
        super().__init__(message, **kwargs)
        self.status_code = status_code
        self.url = url


class CacheError(NHKRadioError):
    """キャッシュ関連のエラー."""

    pass


class DataFetchError(NHKRadioError):
    """データ取得関連のエラー."""

    pass


class DownloadError(NHKRadioError):
    """ダウンロード関連のエラー."""

    pass


def log_exception(e: Exception, context: str, level: str = "error") -> None:
    """例外をログに記録する共通処理.

    Args:
        e: 例外
        context: エラーの文脈（例：「番組一覧の取得」）
        level: ログレベル（debug, info, warning, error）
    """
    log_method = getattr(logger, level)
    if isinstance(e, NHKRadioError) and e.error_code:
        log_method(f"{context} [{e.error_code}]: {e.message}")
    else:
        log_method(f"{context}: {type(e).__name__}: {e}")
