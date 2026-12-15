"""エラー処理とログのテスト."""

import logging
import unittest

from nhk_radio.errors import (
    CacheError,
    DataFetchError,
    DownloadError,
    HTTPError,
    NHKRadioError,
    NetworkError,
    log_exception,
)


class NHKRadioErrorTest(unittest.TestCase):
    def test_nhk_radio_error_basic(self):
        err = NHKRadioError("test message")
        self.assertEqual(err.message, "test message")
        self.assertIsNone(err.error_code)
        self.assertIsNone(err.cause)
        self.assertEqual(str(err), "test message")

    def test_nhk_radio_error_with_code_and_cause(self):
        cause = ValueError("original")
        err = NHKRadioError("test", error_code="ERR001", cause=cause)
        self.assertEqual(err.message, "test")
        self.assertEqual(err.error_code, "ERR001")
        self.assertIs(err.cause, cause)

    def test_http_error_basic(self):
        err = HTTPError("HTTP failed")
        self.assertEqual(err.message, "HTTP failed")
        self.assertIsNone(err.status_code)
        self.assertIsNone(err.url)

    def test_http_error_with_details(self):
        cause = RuntimeError("conn fail")
        err = HTTPError(
            "HTTP 500",
            status_code=500,
            url="https://example.com",
            error_code="HTTP_500",
            cause=cause,
        )
        self.assertEqual(err.status_code, 500)
        self.assertEqual(err.url, "https://example.com")
        self.assertEqual(err.error_code, "HTTP_500")
        self.assertIs(err.cause, cause)

    def test_network_error(self):
        err = NetworkError("network down")
        self.assertIsInstance(err, NHKRadioError)

    def test_cache_error(self):
        err = CacheError("cache corrupt")
        self.assertIsInstance(err, NHKRadioError)

    def test_data_fetch_error(self):
        err = DataFetchError("parse failed")
        self.assertIsInstance(err, NHKRadioError)

    def test_download_error(self):
        err = DownloadError("disk full")
        self.assertIsInstance(err, NHKRadioError)


class LogExceptionTest(unittest.TestCase):
    def setUp(self):
        self.logger_patcher = unittest.mock.patch("nhk_radio.errors.logger")
        self.mock_logger = self.logger_patcher.start()

    def tearDown(self):
        self.logger_patcher.stop()

    def test_log_exception_with_nhk_radio_error_and_code(self):
        err = NHKRadioError("test error", error_code="ERR001")
        log_exception(err, "test context", level="error")
        self.mock_logger.error.assert_called_once_with(
            "test context [ERR001]: test error"
        )

    def test_log_exception_with_nhk_radio_error_no_code(self):
        err = NHKRadioError("test error")
        log_exception(err, "test context", level="warning")
        self.mock_logger.warning.assert_called_once()
        call_args = self.mock_logger.warning.call_args[0][0]
        self.assertIn("test context:", call_args)
        self.assertIn("NHKRadioError", call_args)

    def test_log_exception_with_other_exception(self):
        err = ValueError("value problem")
        log_exception(err, "test context", level="info")
        self.mock_logger.info.assert_called_once()
        call_args = self.mock_logger.info.call_args[0][0]
        self.assertIn("test context:", call_args)
        self.assertIn("ValueError", call_args)
        self.assertIn("value problem", call_args)

    def test_log_exception_with_debug_level(self):
        err = RuntimeError("runtime issue")
        log_exception(err, "debug context", level="debug")
        self.mock_logger.debug.assert_called_once()
