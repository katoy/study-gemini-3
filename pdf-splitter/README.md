# PDF Splitter

書籍の PDF を、目次の章ごとに分割する Claude Code スキル `pdf-chapter-splitter` です。

## 目次

- [できること](#できること)
- [準備](#準備)
- [使い方](#使い方)
  - [章ごとに分割する](#章ごとに分割する)
  - [分割し直す](#分割し直す)
- [対象の PDF](#対象の-pdf)
- [出力](#出力)
- [開発](#開発)
- [ライセンス](#ライセンス)

## できること

- Claude が目次と章の扉を画像で読み、章の境界を決めて分割します。
- サイズ上限を指定すると、上限を超える章だけを節の境界でさらに分割します。
- 分割後の全ファイルについて、破損、ページ数、テキストの一致、サイズ上限を検証します。

## 準備

1. Python 3.10 以降と、次のコマンドをインストールします（macOS / Homebrew の例）。

   ~~~bash
   brew install qpdf poppler imagemagick
   ~~~

2. この README があるフォルダで、個人用スキルのフォルダにシンボリックリンクを作ります。

   ~~~bash
   mkdir -p ~/.claude/skills
   ln -s "$PWD/skills/pdf-chapter-splitter" ~/.claude/skills/
   ~~~

3. Claude Code を起動し直します。

## 使い方

Claude Code に日本語で頼みます。先頭に `/pdf-chapter-splitter` を付けると、スキルを明示できます。

### 章ごとに分割する

~~~text
/pdf-chapter-splitter /path/to/book.pdf を 20MB 以下で章ごとに分割して
~~~

サイズ上限を指定しなければ、章の数だけ分割します。1 MB は 1,000,000 バイトで数えます。

### 分割し直す

上限を下げたいときなどは、元の本の PDF と分割済みのフォルダを伝えます。

~~~text
/pdf-chapter-splitter /path/to/book.pdf を分割した /path/to/chapters を、10MB 以下に分割し直して
~~~

新しいファイルがすべて検証を通ると、分割前の章ファイルを削除します。元の本の PDF と、分け方が変わらない章のファイルは残ります。

## 対象の PDF

| PDF | 分割 | 補足 |
| --- | --- | --- |
| 目次があり、OCR 済み | できる | |
| 目次があり、OCR していない | できる | 分割後も文字を検索できません。検索が必要なら、先に OCR してください |
| 目次がない | できない | |

## 出力

ファイル名は `章の名前_開始ページ_終了ページ.pdf` です。ページは、本に印字された番号ではなく PDF の物理ページです。上限を超えた章は、同じ章の名前で複数のファイルになります。

~~~text
chapters/
├── 前付_1_10.pdf
├── 第1章 はじめに_11_31.pdf
├── 第1章 はじめに_32_54.pdf
├── 第2章 基本の操作_55_90.pdf
└── あとがき・索引_91_98.pdf
~~~

出力先は、新規または空のフォルダに限ります。分割し直す場合だけは、分割済みのフォルダに出力します。

## 開発

| パス | 内容 |
| --- | --- |
| `skills/pdf-chapter-splitter/SKILL.md` | Claude への手順 |
| `skills/pdf-chapter-splitter/scripts/split_by_plan.py` | 分割と検証を行うスクリプト |
| `skills/pdf-chapter-splitter/tests/` | スクリプトのテスト |

テストと静的チェックには uv を使います。テストは実際の qpdf と poppler を呼び出します。

~~~bash
uv run --python 3.15 --with pytest pytest skills/ -q
uv run --with ruff ruff check skills/
uv run --python 3.15 --with mypy mypy skills/pdf-chapter-splitter/scripts/
~~~

## ライセンス

[MIT License](LICENSE)
