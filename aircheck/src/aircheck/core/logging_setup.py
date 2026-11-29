"""アプリ全体のファイルログ設定。"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from aircheck.core.config import default_config_dir

LOG_FILE_NAME = "aircheck.log"
MAX_LOG_BYTES = 1_000_000
LOG_BACKUP_COUNT = 5
NOISY_LOGGERS = ("httpx", "httpcore")
LOG_FORMAT = "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s"


def setup_logging(log_dir: Path | None = None) -> Path:
    """ローテーション付きのファイルログをルートロガーに設定する。

    同じファイルへのハンドラが既にある場合は追加しない（多重呼び出しに安全）。

    Args:
        log_dir: ログ出力先ディレクトリ。省略時は設定ディレクトリ配下の logs。

    Returns:
        ログファイルのパス。
    """
    directory = log_dir or (default_config_dir() / "logs")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.chmod(directory, 0o700)
    except OSError:
        pass
    log_file = directory / LOG_FILE_NAME

    root = logging.getLogger()
    for handler in root.handlers:
        if isinstance(handler, RotatingFileHandler) and Path(handler.baseFilename) == log_file:
            return log_file

    handler = RotatingFileHandler(
        log_file, maxBytes=MAX_LOG_BYTES, backupCount=LOG_BACKUP_COUNT, encoding="utf-8"
    )
    try:
        os.chmod(log_file, 0o600)
    except OSError:
        pass
    handler.setFormatter(logging.Formatter(LOG_FORMAT))
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    # httpx はリクエストごとに INFO を出してログが埋まるため WARNING 以上に絞る
    for noisy in NOISY_LOGGERS:
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return log_file
