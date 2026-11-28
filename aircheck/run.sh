#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

cd "$SCRIPT_DIR"

if ! command -v uv >/dev/null 2>&1; then
  echo "エラー: uv が見つかりません。https://docs.astral.sh/uv/ からインストールしてください。" >&2
  exit 1
fi

if [ ! -d ".venv" ] || [ ! -x ".venv/bin/aircheck" ] || [ "$(head -n 1 .venv/bin/aircheck)" != "#!$SCRIPT_DIR/.venv/bin/python" ]; then
  uv venv --clear --python 3.15
  uv sync --python 3.15
fi

# 引数なしで GUI、引数ありで CLI として起動する
exec uv run --no-sync aircheck "$@"
