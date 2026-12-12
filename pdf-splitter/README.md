# PDF Splitter

書籍の PDF を扱うスキル集です。Claude Code、Gemini CLI、Codex で使えます。

| スキル | できること |
| --- | --- |
| `pdf-chapter-splitter` | 目次の章ごとに分割する |
| `pdf-ocr` | 画像だけの PDF を OCR して、文字を検索できるようにする |

## 目次

- [できること](#できること)
- [準備](#準備)
- [使い方](#使い方)
  - [章ごとに分割する](#章ごとに分割する)
  - [分割し直す](#分割し直す)
  - [OCR する](#ocr-する)
  - [Gemini CLI と Codex での実行の許可](#gemini-cli-と-codex-での実行の許可)
- [分割の対象](#分割の対象)
- [分割の出力](#分割の出力)
- [開発](#開発)
  - [テスト](#テスト)
  - [Claude による評価](#claude-による評価)
- [ライセンス](#ライセンス)

## できること

`pdf-chapter-splitter`:

- AI が目次と章の扉を画像で読み、章の境界を決めて分割します。
- サイズ上限を指定すると、上限を超える章だけを節の境界でさらに分割します。
- 分割後の全ファイルについて、破損、ページ数、内容の一致、サイズ上限を検証します。

`pdf-ocr`:

- ページの見た目を変えずに文字の層を加えます。[NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite) を使い、日本語の横書きと縦書きに対応します。
- 文字のないページだけを OCR します。元からある文字、しおり、題名、リンクは残ります。
- 破損、ページ数、元からある文字、全ページの見た目を検証します。
- 文字が取れなかったページと、誤認識の例を報告します。

どちらも元の PDF は変更しません。

## 準備

1. Python 3.10 以降、qpdf、poppler、ImageMagick をインストールします（macOS / Homebrew の例）。

   ~~~bash
   brew install python qpdf poppler imagemagick
   brew install uv  # pdf-ocr を使う場合
   ~~~

   `pdf-ocr` を使う場合は、NDLOCR-Lite も取得し、場所を環境変数で指定します。必要な Python とライブラリは、初回の実行時に `uv` が用意します。

   ~~~bash
   git clone --depth 1 --branch 1.3.1 https://github.com/ndl-lab/ndlocr-lite.git ~/tools/ndlocr-lite
   echo 'export NDLOCR_LITE_DIR="$HOME/tools/ndlocr-lite"' >> ~/.zshrc
   ~~~

2. リポジトリを取得し、スキルを個人用スキルのフォルダにリンクします。フォルダは使うツールによって異なります。

   ~~~bash
   git clone https://github.com/katoy/study-gemini-3.git
   cd study-gemini-3/pdf-splitter

   # Claude Code
   mkdir -p ~/.claude/skills
   ln -s "$PWD/skills/pdf-chapter-splitter" "$PWD/skills/pdf-ocr" ~/.claude/skills/

   # Gemini CLI と Codex（共通）
   mkdir -p ~/.agents/skills
   ln -s "$PWD/skills/pdf-chapter-splitter" "$PWD/skills/pdf-ocr" ~/.agents/skills/
   ~~~

3. 使うツールを起動し直します。

## 使い方

使うツールに日本語で頼みます。スキルを確実に使わせるには、次のように名前を指定します。

| ツール | 指定の仕方 | 例 |
| --- | --- | --- |
| Claude Code | 先頭に `/` を付ける | `/pdf-ocr /path/to/book.pdf を検索できるようにして` |
| Gemini CLI | 名前を文中に書く | `pdf-ocr スキルで /path/to/book.pdf を検索できるようにして` |
| Codex | 先頭に `$` を付ける | `$pdf-ocr /path/to/book.pdf を検索できるようにして` |

以下の例は Claude Code の書き方です。Gemini CLI と Codex では、スキル名の部分を読み替えてください。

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

### OCR する

~~~text
/pdf-ocr /path/to/book.pdf を検索できるようにして
~~~

元の PDF と同じフォルダに `book_ocr.pdf` を作ります。OCR の結果には誤りが残り、誤認識された語は検索しても見つかりません。96 ppi の Kindle のキャプチャを 1 ページずつ測ると、本文の文字の誤りは日本語の横書きで 3.7%、縦書きで 0.3% でした。英語だけの本では、誤りが増えます。縦書きの中に横向きで並ぶ 2 桁の数字（年号や日付など）も誤りやすく、奥付の 1 ページでは 9 個中 5 個が誤認識か抜けでした。

AI のツールを使わずに、スクリプトを直接実行することもできます。

~~~bash
uv run skills/pdf-ocr/scripts/ocr_pdf.py /path/to/book.pdf
~~~

章ごとに分割したファイルも検索したい場合は、先に OCR し、できた `book_ocr.pdf` を分割します。

### Gemini CLI と Codex での実行の許可

- **Gemini CLI:** スキルを使う前に確認が出るので、承認します。
- **Codex:** `pdf-chapter-splitter` のスクリプトは、標準の制限された環境で動きます。`pdf-ocr` は、`uv` がキャッシュへの書き込みと通信をできずに止まるため、制限された環境の外での実行を承認します。

Codex で毎回の承認を省く場合は、`~/.codex/config.toml` に次の設定を加えます。OCR 以外のコマンドにも通信を許すことになるので、注意してください。

~~~toml
[sandbox_workspace_write]
writable_roots = ["/Users/<ユーザー名>/.cache/uv"]  # uv cache dir で表示される場所
network_access = true
~~~

見本の PDF（OCR は 2 ページ、分割は 31 ページ）を使い、モデルに頼んで処理できるかを 1 回ずつ試した結果です。Codex の `pdf-ocr` は、上の設定を加えて試しました。

| ツール | `pdf-ocr` | `pdf-chapter-splitter` |
| --- | --- | --- |
| Codex 0.177.1 | 最後まで処理できた | 最後まで処理できた |
| Gemini CLI 0.72.0 | OCR した PDF の作成まで確認（その後の、認識の質の確認と報告は未確認） | 未確認 |

## 分割の対象

| PDF | 分割 | 補足 |
| --- | --- | --- |
| 目次があり、OCR 済み | できる | 内容の一致はテキストで確かめます |
| 目次があり、OCR していない | できる | 内容の一致は画像で確かめます。分割後も文字を検索できないので、検索が必要なら先に `pdf-ocr` で OCR してください |
| 目次がない | できない | |

## 分割の出力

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
| `skills/pdf-chapter-splitter/SKILL.md` | 分割の手順（AI 向け） |
| `skills/pdf-chapter-splitter/scripts/split_by_plan.py` | 分割と検証を行うスクリプト |
| `skills/pdf-ocr/SKILL.md` | OCR の手順（AI 向け） |
| `skills/pdf-ocr/scripts/ocr_pdf.py` | OCR と検証を行うスクリプト |
| `tests/` | スクリプトと、評価用サンプル本のテスト |
| `evals/` | Claude に分割させる評価 |

### テスト

テストと静的チェックには uv を使います。テストは実際の qpdf と poppler を呼び出します。NDLOCR-Lite は代役を使うので、なくても動きます。

~~~bash
uv run --python 3.15 --with pytest --with pypdf==6.4.0 pytest tests/ -q
uv run --with ruff ruff check skills/ tests/ evals/
uv run --python 3.15 --with mypy --with pypdf==6.4.0 mypy skills/pdf-chapter-splitter/scripts/ skills/pdf-ocr/scripts/ evals/
~~~

### Claude による評価

`claude plugin eval` で、Claude が `pdf-chapter-splitter` を使ってサンプル本を正しく分割できるかを採点します。`pdf-ocr` は、評価用の隔離された環境から NDLOCR-Lite を読めないため、対象外です。2 ケースを 1 回ずつ実行して約 0.7 ドルかかるため、CI では実行しません。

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
