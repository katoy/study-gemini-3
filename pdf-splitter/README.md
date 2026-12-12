# PDF Splitter

スキャン PDF を OCR して検索可能にし、章ごと、またはフォルダ内の PDF をページ単位で分割するツールです。章分割には目次や見出しを使い、各出力ファイルのサイズを確認します。

## 目次

- [できること](#できること)
- [準備](#準備)
- [実行方法](#実行方法)
- [スキルの使い方](#スキルの使い方)
- [出力](#出力)
- [章境界の決定](#章境界の決定)
- [OCRとキャッシュ](#ocrとキャッシュ)
- [サイズ上限とエラー](#サイズ上限とエラー)
- [プラグインと開発](#プラグインと開発)

## できること

| 用途 | コマンド | 処理 |
| --- | --- | --- |
| 1冊を章ごとに分割 | `./run.sh book.pdf` | OCR → 目次・見出しの解析 → 章分割 |
| フォルダ内の PDF を一括分割 | `uv run scripts/split_pdf.py /path/to/folder` | 各 PDF を OCR → おおむね均等なページ数で分割 |

両方とも既定の OCR エンジンは NDLOCR-Lite です。章分割は既定で **20 MB**、フォルダ一括分割は **20 MB 固定**です。この文書の MB は 1 MB = 1,048,576 バイトを指します。

## 準備

リポジトリのルート（この README があるディレクトリ）でコマンドを実行してください。

1. [uv](https://docs.astral.sh/uv/getting-started/installation/) をインストールします。macOS / Linux の例:

   ~~~bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ~~~

   `.python-version` は Python 3.15 を指定します。各実行スクリプトの Python パッケージは `uv run` が解決します。

2. 既定の OCR を使う場合は、[NDLOCR-Lite 1.3.1](https://github.com/ndl-lab/ndlocr-lite/tree/1.3.1) を clone し、場所を指定します。このツールは clone 内の `src/ocr.py` と `requirements.txt` を使います。

   ~~~bash
   git clone --depth 1 --branch 1.3.1 https://github.com/ndl-lab/ndlocr-lite "$HOME/tools/ndlocr-lite"
   export NDLOCR_LITE_DIR="$HOME/tools/ndlocr-lite"
   ~~~

   次回以降も使う場合は `NDLOCR_LITE_DIR` の設定をシェルの設定ファイルに保存してください。OCR 実行時は NDLOCR-Lite 用に Python 3.12 の一時環境を使います。

3. Tesseract を選ぶ場合は [OCRmyPDF](https://ocrmypdf.readthedocs.io/en/latest/installation.html) をインストールします。macOS / Homebrew の例:

   ~~~bash
   brew install ocrmypdf
   brew install tesseract-lang  # jpn など英語以外の言語データを使う場合
   ~~~

`uv`、NDLOCR-Lite、OCRmyPDF はこのツールから自動インストールしません。選んだ OCR エンジンが見つからない場合はエラーになります。

## 実行方法

### 章ごとに分割

~~~bash
./run.sh /path/to/book.pdf
# または
uv run scripts/pdf_chapter_pipeline.py /path/to/book.pdf
~~~

`./run.sh -h` で全オプションを確認できます。主要なオプションは次のとおりです。

| オプション | 内容 |
| --- | --- |
| `--max-size-mb 20` | 出力 PDF のサイズ上限。有限の正数を指定 |
| `--ocr-engine` | `ndlocr` または `tesseract` を選択 |
| `--lang jpn+eng` | Tesseract の言語。NDLOCR-Lite では使わない |
| `--force-ocr` | 有効な OCR キャッシュがあっても再実行 |
| `--chapters-json chapters.json` | 章の開始ページを手動で指定 |

Tesseract を使う例:

~~~bash
./run.sh /path/to/book.pdf --ocr-engine tesseract --lang jpn+eng
~~~

章境界を手動で指定する場合、`page` は PDF の **1 から始まる物理ページ番号**です。タイトルと開始ページを持つ JSON 配列を渡します。

~~~json
[
  {"title": "まえがき", "page": 4},
  {"title": "第1章", "page": 18},
  {"title": "第2章", "page": 49},
  {"title": "付録", "page": 291}
]
~~~

~~~bash
./run.sh /path/to/book.pdf --chapters-json chapters.json
~~~

### フォルダ内を一括分割

~~~bash
uv run scripts/split_pdf.py /path/to/folder
uv run scripts/split_pdf.py /path/to/folder --ocr-engine tesseract
~~~

対象は指定フォルダ直下の `*.pdf` です。出力用サブフォルダは走査しません。このコマンドで指定できるオプションは `--ocr-engine` のみです。

## スキルの使い方

`skills/` のスキルを登録すると、Claude Code に日本語で頼むだけで分割できます。

| スキル | 用途 | 入力 | 1 MB |
| --- | --- | --- | --- |
| `pdf-chapter-splitter` | 目次を画像で読み、章ごとに分割。上限を超える章は節の境界でさらに分割 | 目次のある OCR 済み PDF 1 冊 | 1,000,000 バイト |
| `pdf-splitter` | フォルダ内の PDF を OCR し、20 MB を超えるものをページ数で等分 | PDF の入ったフォルダ | 1,048,576 バイト |

`./run.sh` は OCR テキストから章を自動検出します。`pdf-chapter-splitter` は Claude が目次と章の扉を画像で照合するため、OCR の誤認識で章の境界がずれる本に向いています。

### 登録

リポジトリのルートで、個人用スキルのフォルダにシンボリックリンクを作ります。登録後に Claude Code を起動し直してください。

~~~bash
mkdir -p ~/.claude/skills
ln -s "$PWD/skills/pdf-chapter-splitter" ~/.claude/skills/
ln -s "$PWD/skills/pdf-splitter" ~/.claude/skills/
~~~

スキルごとに必要なもの:

- `pdf-chapter-splitter`: Python 3.10 以降と、次のコマンド（macOS / Homebrew の例）

  ~~~bash
  brew install qpdf poppler imagemagick
  ~~~

- `pdf-splitter`: [準備](#準備) の uv と OCR エンジン。このリポジトリの `scripts/split_pdf.py` を使うため、Claude Code はリポジトリのルートで起動します。

### 依頼の例

~~~text
/path/to/book.pdf を目次の章ごとに分割して。20MB を超える章は区切りの良い箇所でさらに分割して
/path/to/folder の PDF をすべて 20MB 以下に分割して
~~~

スキルを明示する場合は、先頭にスキル名を付けます。

~~~text
/pdf-chapter-splitter /path/to/book.pdf を 20MB 以下で章ごとに分割して
~~~

`pdf-chapter-splitter` は `第1章 はじめに_11_54.pdf` のように、章の名前と PDF の物理ページ範囲をファイル名にします。出力先は新規または空のフォルダに限ります。OCR していない PDF は、先に `./run.sh` を実行し、できた `output/<元の名前>/<元の名前>_ocr.pdf` を渡してください。

## 出力

`/books/book.pdf` を章分割した場合:

~~~text
/books/
├── book.pdf
└── output/book/
    ├── book_ocr.pdf
    ├── book_ocr.pdf.meta.json
    ├── report.json
    └── chapters/
        └── *.pdf
~~~

`report.json` に入力・OCR 出力のパス、検出した目次ページ、章境界、フォールバック方法、生成した各 PDF のページ範囲とサイズを記録します。`fallback_type` は `toc_title_detection`、`keyword_detection`、`uniform_split`、`explicit_json`、または `null` です。

フォルダ一括分割では `<指定フォルダ>/split_output/` に、元の名前または `_part1.pdf` などの名前で保存します。OCR 中間 PDF は処理後に削除します。

再実行時、章分割は前回の `report.json` に載った古い章 PDF のうち、今回生成しなかったものを削除します。フォルダ一括分割も同じ入力の古い分割ファイルを整理します。

## 章境界の決定

自動検出は次の順で試します。

1. 冒頭の目次ページと印字ページ番号を読み、本文の見出しと照合して物理ページへのオフセットを推定します。オフセットは照合した章の過半数が一致した場合だけ使います。
2. オフセットが決まらなければ、目次から得た章タイトルを本文ページで探します。
3. 章タイトルでも決まらなければ、「第1章」「CHAPTER 1」「はじめに」などの見出しを探します。検出済みの目次ページは候補から除外します。
4. 章を十分に検出できなければ、ページ数を基準に均等分割します。この場合、区切りは章境界とは限りません。

OCR のレイアウトや文字認識が原因で境界がずれる場合は、`report.json` を確認し、`--chapters-json` で物理ページを指定してください。

## OCRとキャッシュ

| エンジン | 指定方法 | 備考 |
| --- | --- | --- |
| NDLOCR-Lite 1.3.1（既定） | `--ocr-engine ndlocr` | 日本語の縦書き・横書き向け |
| OCRmyPDF / Tesseract | `--ocr-engine tesseract` | `--lang` で認識言語を指定 |

章分割の OCR 出力は、入力 PDF の内容、エンジン、Tesseract の言語設定、出力 PDF の内容と有効性が一致する場合に再利用します。旧版が作成したメタデータのない出力は、最初の再実行時に OCR し直します。

OCR は一時ファイルに出力し、有効な PDF と確認してから確定します。失敗・タイムアウトで残った不完全な PDF は次回のキャッシュとして使いません。OCR のタイムアウトは 30 分です。

フォルダ一括分割では一時的な OCR 出力を毎回作り直します。

## サイズ上限とエラー

分割後の **実際のファイルサイズ** を確認し、上限を超える複数ページの PDF はさらに分割します。1 ページだけで上限を超える場合は分割できず、エラーになります。元 PDF の画像を圧縮するか、章分割なら `--max-size-mb` を上げてください。

フォルダ一括分割は、対象のうち 1 件でも OCR または分割に失敗すると、失敗したファイルを表示して終了コード 1 を返します。章分割の結果は `report.json` の `outputs` で確認できます。

## プラグインと開発

`plugin.json` がプラグイン名を定義し、`agents/` に章分割・フォルダ分割のエージェント指示、`skills/pdf-splitter/`（ページ数で等分）と `skills/pdf-chapter-splitter/`（目次の章・節で分割）にスキル定義があります。CLI と `run.sh` はプラグイン登録なしでも使えます。利用するクライアントへの登録方法は、そのクライアントの設定に従ってください。

テストと静的チェック:

~~~bash
uv run --python 3.15 --with pytest --with pypdf pytest tests/ -q
uv run ruff check scripts bench tests --output-format concise
~~~

OCR エンジンの比較結果は [評価レポート](docs/myocr_evaluation.md) を参照してください。`bench/compare.py` はローカルのサンプルと OCR 結果を集計します。章検出の正解ページはサンプルセット内の `chapter_pages.json` で指定します。正解データがないセットでは章検出指標を表示しません。
