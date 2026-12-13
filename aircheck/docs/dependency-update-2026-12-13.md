# Python・依存ライブラリ更新（2026-12-13）

`.python-version` を Python 3.15.3 に固定し、`uv lock --upgrade` で `pyproject.toml` の制約を満たす最新版を `uv.lock` に反映した。プロジェクトの対応下限 `requires-python = ">=3.12"` は維持している。

| 区分 | パッケージ | ロックされた版 |
| --- | --- | --- |
| 実行時 | PySide6 | 6.12.1 |
| 実行時 | httpx | 0.28.1 |
| 実行時 | keyring | 25.7.0 |
| 実行時 | openpyxl | 3.1.5 |
| 開発 | pytest | 9.2.0 |
| 開発 | pytest-cov | 7.1.0 |
| 開発 | pytest-httpx | 0.36.2 |
| 開発 | ruff | 0.17.7 |
| 開発 | mypy | 2.4.1 |

推移的な依存関係も更新した。主な変更は coverage 7.17.5 → 7.18.0、cryptography 50.0.2 → 51.0.1、idna 3.20 → 3.22。Python 3.15.3 は [Python.org のリリース一覧](https://www.python.org/doc/versions/)で確認した。依存関係の更新には [uv の `lock --upgrade`](https://docs.astral.sh/uv/concepts/projects/sync/#upgrading-locked-package-versions)を使用した。

確認結果: Python 3.15.3 の仮想環境で `uv run pytest --cov=aircheck --cov-fail-under=100` が **124 passed、7 deselected、行カバレッジ 100%**。`ruff check src tests` と `mypy src` も成功した。実ネットワークを使う `live` テスト 7 件と実サービス接続は未実行。

端末の標準 `uv` / `uvx` も pipx 管理の 0.13.15 に更新した。pipx 既存環境の Python 3.9 と共有 pip 3.15 の不整合で `pipx upgrade` が失敗したため、Homebrew 版 uv で対象の仮想環境へ直接インストールし、pipx の管理情報も実際の版に合わせた。
