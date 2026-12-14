"""テスト全体で共有するフィクスチャ。"""

import os
import sys
from collections.abc import Iterator

import pytest

from nhk_radio.downloads import filesystem

# init プロセス (pid 1) のプロセスグループ ID 以下は送信対象にしない
_MIN_SAFE_PGID = 1


@pytest.fixture(autouse=True)
def _guard_killpg(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """MagicMock の pid (整数化すると 1) 経由でテストランナー自身を killpg しないよう防ぐ。

    Popen をモックしたテストでは process.pid が MagicMock になり、os.getpgid(1) の結果に
    SIGTERM が送られて CI ジョブごと停止することがあるため、危険な pgid への送信を拒否する。
    """
    if sys.platform == "win32":
        yield
        return
    real_killpg = os.killpg
    own_pgid = os.getpgrp()

    def _safe_killpg(pgid: int, sig: int) -> None:
        if pgid <= _MIN_SAFE_PGID or pgid == own_pgid:
            raise PermissionError(f"テスト中は pgid {pgid} への killpg を禁止しています")
        real_killpg(pgid, sig)

    monkeypatch.setattr(os, "killpg", _safe_killpg)
    yield


@pytest.fixture(autouse=True)
def _isolate_user_dirs(monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory) -> None:
    """キャッシュと設定の置き場所を、テストごとの一時フォルダに向ける。

    既定ではプロジェクト直下の .cache と .config (Git 管理の ui_settings.json を含む) を
    読み書きしてしまうため、環境変数で差し替える。tmp_path は各テストが自由に使えるよう、
    別の一時フォルダを tmp_path_factory で作る。
    """
    user_dirs = tmp_path_factory.mktemp("user_dirs")
    monkeypatch.setenv("NHK_RADIO_CACHE_DIR", str(user_dirs / "cache"))
    monkeypatch.setenv("NHK_RADIO_CONFIG_DIR", str(user_dirs / "config"))


@pytest.fixture(autouse=True)
def _clear_sanitized_title_cache() -> None:
    """yt-dlp で無害化したタイトルのキャッシュを、テストごとに空にする。

    sanitize_filename を差し替えたテストの結果が、ほかのテストへ持ち越されないようにする。
    """
    filesystem._yt_dlp_sanitized_title.cache_clear()
