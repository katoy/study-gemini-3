# Kindle App to PDF

Kindle デスクトップアプリに表示したページを PNG でキャプチャし、画像ベースの PDF にまとめるツールです。macOS と Windows に対応しています。PDF 作成には `img2pdf` を使い、キャプチャ画像を再エンコードせずに収録します。

## 目次

- [クイックスタート](#クイックスタート)
- [動作環境](#動作環境)
- [セットアップ](#セットアップ)
- [使い方](#使い方)
- [出力と再生成](#出力と再生成)
- [PDF 分割](#pdf-分割)
- [OCR と章分割](#ocr-と章分割)
- [テストと品質チェック](#テストと品質チェック)
- [トラブルシューティング](#トラブルシューティング)
- [ファイル構成](#ファイル構成)
- [利用上の注意](#利用上の注意)
- [ライセンス](#ライセンス)

## クイックスタート

1. [セットアップ](#セットアップ)を済ませ、Kindle アプリで書籍の開始ページを表示します。
2. macOS では `./run.sh`、Windows では `run.bat` を実行します。両スクリプトとも `uv` が必要です。
3. 画面の案内に従って Enter を押します。処理中は Kindle を操作せず、ほかのウィンドウを重ねないでください。
4. 完了した PDF は `output/<書籍名>.pdf` に保存されます。続けて別の本を処理するか、`q` で終了します。

```bash
# macOS
./run.sh
```

```cmd
:: Windows（コマンドプロンプト）
run.bat
```

PowerShell では `.\run.bat` を実行します。`uv` を使わずにセットアップした場合は、仮想環境を有効化して `python main.py` を実行してください。

## 動作環境

| | macOS | Windows |
| --- | --- | --- |
| OS | macOS 12 以降推奨 | Windows 10 / 11 |
| Python | 3.11 以上 | 3.11 以上 |
| Kindle | デスクトップアプリ | Kindle for PC |
| キャプチャ | 標準の `osascript` / `screencapture` | `pygetwindow` / `PIL.ImageGrab` |
| 事前確認 | ターミナルのアクセシビリティ・画面収録権限 | 高 DPI 環境では表示スケール 100% を推奨 |

`.python-version` は `uv` 向けに 3.15、`.tool-versions` は asdf / mise 向けに 3.15.2 を指定しています。

## セットアップ

リポジトリをダウンロードまたはクローンし、このディレクトリで実行します。

### macOS

`uv` をインストールしてから、依存関係を同期します。

```bash
brew install uv
uv sync
```

`setup.sh` も利用できます。これは `uv` があれば `uv venv` と `uv pip install -r requirements.txt`、なければ `python3 -m venv` と `pip install` を実行します。`uv` を使わない場合は `source .venv/bin/activate` の後に `python main.py` で起動します。

初回実行前に「システム設定 → プライバシーとセキュリティ」で、使用するターミナルに**アクセシビリティ**と**画面収録**の権限を与えてください。

### Windows

Python を用意し、`uv` をインストールしてから依存関係を同期します。`uv` の導入方法は [公式ドキュメント](https://docs.astral.sh/uv/getting-started/installation/)を参照してください。

```cmd
uv sync
```

`setup.bat`（コマンドプロンプト）または `setup.ps1`（PowerShell）も利用できます。これらは `uv` があれば `uv pip install -r requirements.txt`、なければ `pip install -r requirements.txt` を使います。PowerShell の実行ポリシーで `setup.ps1` がブロックされる場合は、コマンドプロンプトから `setup.bat` を実行してください。

`uv` を使わない場合は、仮想環境を有効化してから実行します。

```cmd
.venv\Scripts\activate.bat
python main.py
```

Windows でキャプチャ範囲やクリック位置がずれる場合は、Kindle を表示するディスプレイの表示スケールを 100% にしてください。

## 使い方

Kindle アプリで本を開き、最初に収録したいページを表示してから実行します。プログラムが Enter 入力を求めたら、準備ができた時点で Enter を押してください。終了するには `q` を入力します。

`run.sh` / `run.bat` の引数は `main.py` に渡されます。直接実行する場合は以下のように指定します。

```bash
uv run python main.py
uv run python main.py --direction right --page-delay 2.0
uv run python main.py --screenshots keep --max-pages 100
```

| オプション | 内容 |
| --- | --- |
| `--direction {space,right,left}` | ページ送りキー。既定は `space`。横書きで右矢印、縦書きで左矢印が必要なら指定します。 |
| `--page-delay SECONDS` | ページ送り後の待機時間。既定は 1.5 秒。0 以上の有限数を指定します。 |
| `--max-pages N` | 最大キャプチャページ数。既定は 2000。1 以上を指定します。 |
| `--title TITLE` | PDF の書籍名。ウィンドウタイトルを使いたくない場合に指定します。 |
| `--output-dir DIR` / `-o DIR` | PDF とキャプチャ画像の保存先。既定は `./output`。 |
| `--screenshots {delete,keep}` | PDF 生成後のキャプチャ PNG の扱い。既定は `delete`。 |
| `--images-dir DIR` | `page_*.png` から PDF を再生成し、Kindle のキャプチャを省略します。 |

同じ画面が連続して 3 回撮影された場合は終端として停止します。ページ送り後の表示が遅い本では `--page-delay` を増やしてください。

## 出力と再生成

- PDF は既定で `output/<書籍名>.pdf` に作成します。同名の PDF がある場合は `_2`、`_3` と連番を付け、既存ファイルを上書きしません。
- キャプチャ PNG は一時的に `output/<書籍名>/page_0001.png` などの名前で保存します。既定では PDF 生成後に削除し、`--screenshots keep` で残せます。
- キャプチャや PDF 生成に失敗した場合、取得済みの PNG は残ります。原因を修正してから、次のコマンドで PDF を再生成できます。

```bash
uv run python main.py --images-dir ./output/MyBook --title MyBook
```

`--images-dir` は `page_1.png`、`page_0001.png` などの連番 PNG を数値順に読み込みます。このモードでは元画像を削除せず、PDF を 1 冊生成して終了します。

## PDF 分割

PDF が大きい場合は、同梱の `split_pdf.py` で指定したサイズ以下に分割できます。既定の上限は 200 MiB（`--max-mb` の単位は 1,048,576 バイト）です。

```bash
uv run python split_pdf.py output/MyBook.pdf --max-mb 20 --output-dir output/parts
```

`MyBook_part01.pdf` などを作成します。1 ページだけで上限を超える場合、または同名の出力ファイルがある場合はエラーになります。章ごとに分割する別ツールは [`output/README.md`](output/README.md) を参照してください。

## OCR と章分割

このツールの出力は画像 PDF です。文字の選択や全文検索を行うには、別途 OCR でテキスト層を追加します。OCR の精度や読み順は書籍のレイアウトと使用するエンジンに依存します。

### NDLOCR-Lite

日本語の縦書き・横書きには [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite) を利用できます。NDLOCR-Lite は本ツールの依存関係には含まれません。インストール後、例えば以下のように画像 PDF から検索可能 PDF を作成します。

```bash
export NDLOCR_LITE_DIR="$HOME/tools/ndlocr-lite"
uv run --project "$NDLOCR_LITE_DIR" python "$NDLOCR_LITE_DIR/src/ocr.py" \
  --sourcepdf "output/MyBook.pdf" \
  --pdf-output "output/MyBook_ocr.pdf" \
  --output "output"
```

### ocrmypdf

[ocrmypdf](https://ocrmypdf.readthedocs.io/) と必要な Tesseract の言語データを別途インストールした場合は、次のように実行できます。

```bash
# 日本語の横書きと英語
ocrmypdf -l jpn+eng --skip-text output/MyBook.pdf output/MyBook_ocr.pdf

# 日本語の縦書き
ocrmypdf -l jpn_vert --skip-text output/MyBook.pdf output/MyBook_ocr.pdf
```

### OCR と章分割を一括で行う

兄弟ディレクトリ `../pdf-splitter` がある場合は、[PDF Splitter & OCR Chapter Pipeline](../pdf-splitter/README.md) で OCR と章の検出・分割を一括実行できます。既定の OCR エンジンは NDLOCR-Lite です。必要な外部ツールのセットアップはリンク先を参照してください。

```bash
cd ../pdf-splitter
uv run scripts/pdf_chapter_pipeline.py ../kindle_app_to_pdf/output/MyBook.pdf
```

## テストと品質チェック

開発用の依存関係を入れる場合は `uv sync --all-extras --dev` を実行します。

```bash
# Kindle 実機と外部 OCR ツールを使わないテスト
uv run pytest -m "not e2e" --ignore=tests/test_ocr_and_pipeline.py

# Ruff と Mypy
uv run ruff check .
uv run mypy .
```

`uv run pytest tests/test_e2e_kindle.py -m e2e -s` は起動中の Kindle アプリを操作し、PDF を `output/` に保存します。`uv run pytest tests/test_ocr_and_pipeline.py -v -s` は利用できる OCR ツールと、隣の `pdf-splitter` を使います。外部ツールがない場合、該当テストはスキップされます。テストの収集先はルートの `tests/` と `output/tests/` です。

## トラブルシューティング

| 症状 | 確認すること |
| --- | --- |
| 1 ページで終了する、ページが送られない | Kindle の本文をクリックしてフォーカスを当てる。`--direction right`、`--direction left`、`--direction space` を書籍に合わせて試す。 |
| 同じページが続く、早く終了する | ページ送りの完了前に撮影されている可能性があります。`--page-delay 2.0` など待機時間を延ばす。 |
| macOS で操作または撮影できない | 使用しているターミナルのアクセシビリティ権限と画面収録権限を確認する。 |
| Windows でクリック位置や撮影範囲がずれる | Kindle を表示するディスプレイの表示スケールを 100% にする。Kindle とターミナルを同じ権限レベルで実行する。 |
| PDF が生成されない | エラーログと出力先の書き込み権限を確認する。残った PNG があれば `--images-dir` で再生成する。 |

## ファイル構成

| パス | 役割 |
| --- | --- |
| `main.py` | CLI とキャプチャ・PDF 作成の実行フロー |
| `kindle_capture.py` | Kindle ウィンドウの検出、撮影、ページ送り、終端判定 |
| `pdf_maker.py` | PNG を再エンコードせず PDF に収録 |
| `split_pdf.py` | PDF を指定サイズ以下に分割 |
| `run.sh` / `run.bat` | `uv` を使った起動スクリプト |
| `setup.sh` / `setup.bat` / `setup.ps1` | OS 別の環境構築スクリプト |
| `pyproject.toml` / `uv.lock` | Python 依存関係と開発ツールの設定 |
| `tests/` | キャプチャ、PDF 作成、CLI、OCR、実機のテスト |
| `output/` | PDF の既定の保存先と、独立した章分割ツール |

## 利用上の注意

本ツールは個人での利用を想定しています。利用する書籍の権利と利用条件を確認し、生成した PDF や OCR テキストを配布・公開しないでください。

高解像度の画面では PDF が大きくなることがあります。必要に応じて [PDF 分割](#pdf-分割)を利用してください。

## ライセンス

MIT
