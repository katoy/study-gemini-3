"""ログ設定の統一管理."""

import logging
import sys

# ログレベルの定義
LOG_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}

# ログメッセージテンプレート
LOG_TEMPLATES = {
    # HTTP 関連
    "http.fetching": "HTTP リクエスト開始: {url}",
    "http.success": "HTTP リクエスト成功: {count} 件取得",
    "http.retry": "HTTPエラー {status}: {delay:.1f}s 待機 (attempt {attempt}/{max_attempts})",
    "http.timeout": "HTTPタイムアウト: {url} ({timeout}s)",
    "http.error": "HTTPエラー {status}: {url}",
    # キャッシュ関連
    "cache.load": "キャッシュから読み込み: {count} 件",
    "cache.save": "キャッシュを保存: {count} 件",
    "cache.miss": "キャッシュミス: {reason}",
    "cache.clear": "キャッシュをクリア: {removed} 件",
    # データ取得関連
    "fetch.start": "{label}を取得中",
    "fetch.success": "{label}を取得しました: {count} 件",
    "fetch.error": "{label}の取得に失敗: {reason}",
    "fetch.retry": "{label}の取得に失敗。再試行します: attempt {attempt}/{max_attempts}",
    # ダウンロード関連
    "download.start": "ダウンロード開始: {title}",
    "download.progress": "ダウンロード中: {progress}% ({current}/{total})",
    "download.success": "ダウンロード完了: {title}",
    "download.error": "ダウンロード失敗: {title} ({reason})",
    "download.timeout": "ダウンロードタイムアウト: {title} ({timeout}s)",
}


def setup_logging(debug: bool = False) -> None:
    """ロギングを設定する.

    Args:
        debug: デバッグモード（True なら DEBUG レベル、False なら INFO）
    """
    log_level = logging.DEBUG if debug else logging.INFO

    # 既存のハンドラーをクリア
    for handler in logging.root.handlers[:]:
        logging.root.removeHandler(handler)

    # StreamHandler を作成してバッファリングなし
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(log_level)

    # フォーマット
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    handler.setFormatter(formatter)

    # ロガーに設定
    logging.root.addHandler(handler)
    logging.root.setLevel(log_level)


def get_logger(name: str) -> logging.Logger:
    """ロガーを取得する.

    Args:
        name: ロガー名（通常は __name__）

    Returns:
        ロガーインスタンス
    """
    return logging.getLogger(name)


def log_template(
    logger: logging.Logger, level: str, template_key: str, **kwargs
) -> None:
    """テンプレートベースでログを出力する.

    Args:
        logger: ロガー
        level: ログレベル（'debug', 'info', 'warning', 'error'）
        template_key: テンプレートキー
        **kwargs: テンプレートに渡す値
    """
    if template_key not in LOG_TEMPLATES:
        raise ValueError(f"未知のテンプレートキー: {template_key}")

    message = LOG_TEMPLATES[template_key].format(**kwargs)
    log_method = getattr(logger, level.lower(), logger.info)
    log_method(message)
