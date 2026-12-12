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
  - [テスト](#テスト)
  - [Claude に分割させる評価](#claude-に分割させる評価)
- [ライセンス](#ライセンス)

## できること

- Claude が目次と章の扉を画像で読み、章の境界を決めて分割します。
- サイズ上限を指定すると、上限を超える章だけを節の境界でさらに分割します。
- 分割後の全ファイルについて、破損、ページ数、内容の一致、サイズ上限を検証します。
- 元の PDF は変更しません。

## 準備

1. Python 3.10 以降、qpdf、poppler、ImageMagick をインストールします（macOS / Homebrew の例）。

   ~~~bash
   brew install python qpdf poppler imagemagick
   ~~~

2. リポジトリを取得し、スキルを個人用スキルのフォルダにリンクします。

   ~~~bash
   git clone https://github.com/katoy/study-gemini-3.git
   cd study-gemini-3/pdf-splitter
   mkdir -p ~/.claude/skills
   ln -s "$PWD/skills/pdf-chapter-splitter" ~/.claude/skills/
   ~~~

3. Claude Code を起動し直します。

## 使い方

Claude Code に日本語で頼みます。先頭に `/pdf-chapter-splitter` を付けると、スキルを明示できます。

### 章ごとに分割する

~~~text
/pdf-chapter-splitter /path/to/book.pdf を 20MB 以下で章ごとに分割して、/path/to/chapters に保存して
~~~

保存先は、新規または空のフォルダにします。サイズ上限を指定しなければ、章の数だけ分割します。1 MB は 1,000,000 バイトで数えます。

### 分割し直す

上限を下げたいときなどは、元の本の PDF と分割済みのフォルダを伝えます。

~~~text
/pdf-chapter-splitter /path/to/book.pdf を分割した /path/to/chapters を、10MB 以下に分割し直して
~~~

新しいファイルは、分割済みのフォルダに保存します。すべて検証を通ると、分割前の章ファイルを削除します。分け方が変わらない章のファイルは残ります。

## 対象の PDF

| PDF | 分割 | 補足 |
| --- | --- | --- |
| 目次があり、OCR 済み | できる | 内容の一致はテキストで確かめます |
| 目次があり、OCR していない | できる | 内容の一致は画像で確かめます。分割後も文字を検索できないので、検索が必要なら先に OCR してください |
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

## 開発

| パス | 内容 |
| --- | --- |
| `skills/pdf-chapter-splitter/SKILL.md` | Claude への手順 |
| `skills/pdf-chapter-splitter/scripts/split_by_plan.py` | 分割と検証を行うスクリプト |
| `tests/` | スクリプトと、評価用サンプル本のテスト |
| `evals/` | Claude に分割させる評価 |

### テスト

テストと静的チェックには uv を使います。テストは実際の qpdf と poppler を呼び出します。

~~~bash
uv run --python 3.15 --with pytest pytest tests/ -q
uv run --with ruff ruff check skills/ tests/ evals/
uv run --python 3.15 --with mypy mypy skills/pdf-chapter-splitter/scripts/ evals/
~~~

### Claude に分割させる評価

`claude plugin eval` で、Claude がスキルを使ってサンプル本を正しく分割できるかを採点します。2 ケースを 1 回ずつ実行して約 0.7 ドルかかるため、CI では実行しません。

~~~bash
PATH="$(brew --prefix)/bin:$PATH" claude plugin eval . \
  --scaffold --allow-tools Bash Write \
  --runs 1 --ablation none \
  --no-publish --max-cost-usd 1
~~~

| ケース | 確かめること |
| --- | --- |
| `split-by-toc` | 目次から章の境界を決め、1 MB を超える第 2 章だけを節の境界で分割する |
| `resplit` | 分割済みのフォルダを分割し直し、分割前の章ファイルを削除する |

サンプル本は、実行のたびに `evals/make_book.py` が作る架空の 31 ページの本です。目次のページ番号と PDF の物理ページの差が途中で変わるため、章の扉を画像で確かめないと正しく分割できません。

| 指定 | 意味 |
| --- | --- |
| `PATH=...` | Homebrew の Python を優先する。asdf や uv の Python は、評価用の隔離された環境では動かない |
| `--scaffold` | サンプル本を作る（必須） |
| `--runs 1` | 各ケースの実行回数。`3` にするとばらつきがわかるが、約 2 ドルかかる |
| `--max-cost-usd 1` | 費用の上限。各ケースの開始前に確認するので、実行中のケースの分だけ超えることがある |
| `--no-publish` | レポートを claude.ai に公開せず、`evals/results/` だけに保存する |
| `--case split-by-toc` | 1 つのケースだけを実行する（追加で指定） |

## ライセンス

[MIT License](LICENSE)
