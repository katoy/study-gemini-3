#!/bin/bash
# サンプル本 book.pdf だけがあるフォルダを用意する。
set -euo pipefail
python3 "$(dirname "${BASH_SOURCE[0]}")/../make_book.py" book.pdf
