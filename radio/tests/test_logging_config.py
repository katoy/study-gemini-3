"""ロギング設定のテスト。"""

import logging
import unittest
from unittest.mock import MagicMock

from nhk_radio.logging_config import get_logger, log_template, setup_logging


class LoggingConfigTest(unittest.TestCase):
    """ロギング設定のテストケース。"""

    def test_setup_logging_debug_mode(self):
        """デバッグモードでロギングを設定する。"""
        setup_logging(debug=True)
        self.assertEqual(logging.root.level, logging.DEBUG)

    def test_setup_logging_info_mode(self):
        """情報モードでロギングを設定する。"""
        setup_logging(debug=False)
        self.assertEqual(logging.root.level, logging.INFO)

    def test_get_logger(self):
        """ロガーを取得する。"""
        logger = get_logger("test_module")
        self.assertIsInstance(logger, logging.Logger)
        self.assertEqual(logger.name, "test_module")

    def test_log_template_success(self):
        """テンプレートキーを使用してログを出力する。"""
        logger = MagicMock(spec=logging.Logger)
        log_template(
            logger,
            "info",
            "http.fetching",
            url="https://example.com",
        )
        logger.info.assert_called_once()
        call_args = logger.info.call_args[0][0]
        self.assertIn("https://example.com", call_args)

    def test_log_template_invalid_key(self):
        """無効なテンプレートキーの場合、ValueError が発生する。"""
        logger = MagicMock(spec=logging.Logger)
        with self.assertRaisesRegex(ValueError, "未知のテンプレートキー"):
            log_template(logger, "info", "invalid.key")

    def test_log_template_different_levels(self):
        """異なるログレベルでテンプレートを使用できる。"""
        logger = MagicMock(spec=logging.Logger)
        for level in ["debug", "info", "warning", "error"]:
            logger.reset_mock()
            log_template(logger, level, "cache.load", count=5)
            method = getattr(logger, level)
            method.assert_called_once()
