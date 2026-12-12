#!/bin/bash
# サンプル本 book.pdf と、上限なしで章ごとに分割済みの chapters/ を用意する。
set -euo pipefail
python3 "$(dirname "${BASH_SOURCE[0]}")/../make_book.py" book.pdf
mkdir chapters
while IFS='|' read -r name range; do
  qpdf book.pdf --pages . "$range" -- "chapters/${name}_${range/-/_}.pdf"
done <<'CHAPTERS'
Front Matter|1-4
Chapter 1 Preparing the Soil|5-10
Chapter 2 Growing Vegetables|11-23
Chapter 3 Harvest and Storage|24-29
Index|30-31
CHAPTERS
