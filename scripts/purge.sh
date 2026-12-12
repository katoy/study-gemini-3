#!/usr/bin/env bash
# リポジトリ全体のキャッシュ、ログ、テスト実行の成果物を削除する。
#
# 下の一覧に名前が一致し、git が無視していて、追跡中のファイルを含まないものだけを対象にする。
# git clean -X は、一致するものを含みうる無視フォルダ (downloads/ など) まで丸ごと消すため使わない。
set -euo pipefail

usage() {
  cat <<'USAGE'
使い方: scripts/purge.sh [--yes]

  (引数なし)  削除対象とサイズを表示する。削除はしない
  -y, --yes   実際に削除する
  -h, --help  この説明を表示する
USAGE
}

delete=false
case "${1:-}" in
  "") ;;
  -y | --yes) delete=true ;;
  -h | --help) usage; exit 0 ;;
  *) usage >&2; exit 2 ;;
esac

cd "$(git -C "$(dirname "${BASH_SOURCE[0]}")" rev-parse --show-toplevel)"

# 名前が一致するものを NUL 区切りで出力する。依存パッケージの中は探さない。
find_candidates() {
  find . \( -name .git -o -name .venv -o -name node_modules \) -prune -o \( \
    -type d \( \
      -name __pycache__ -o -name .pytest_cache -o -name .mypy_cache -o -name .ruff_cache -o -name .vite -o -name .cache \
      -o -name htmlcov -o -name coverage -o -name test-results -o -name playwright-report \
      -o -path ./paper_to_pdf/tests/reports -o -path ./pdf-splitter/evals/results \
    \) -o -type f \( \
      -name '*.log' -o -name .coverage -o -name '.coverage.*' -o -name .eslintcache -o -name .DS_Store \
    \) \
  \) -prune -print0
}

targets=()
while IFS= read -r -d '' path; do
  if git check-ignore -q -- "$path" && [[ -z "$(git ls-files -- "$path")" ]]; then
    targets+=("$path")
  fi
done < <(find_candidates)

if [[ ${#targets[@]} -eq 0 ]]; then
  echo "削除対象はありません。"
  exit 0
fi

# サイズの大きい順に表示し、最後に合計を出す。
printf '%s\0' "${targets[@]}" | xargs -0 du -sk | sort -rn |
  awk -F'\t' '{ printf "%9.1f MB  %s\n", $1 / 1024, $2; total += $1 }
              END { printf "%9.1f MB  合計 (%d 件)\n", total / 1024, NR }'

if "$delete"; then
  printf '%s\0' "${targets[@]}" | xargs -0 rm -rf --
  echo "削除しました。"
else
  echo "まだ削除していません。削除するには --yes を付けて実行してください。"
fi
