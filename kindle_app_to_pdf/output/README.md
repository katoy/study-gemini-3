# Kindle PDF to Chapters Splitter

Kindle からエクスポートされた PDF を、章ごとのページ範囲に基づいて分割・整理するためのツールです。1 ファイルあたりのサイズ上限（デフォルト 20MB）を超える章は、自動で複数パートに均等分割されます。

## 目次
- [概要](#概要)
- [システム要件](#システム要件)
- [インストール](#インストール)
- [使い方](#使い方)
- [スクリプトの詳細](#スクリプトの詳細)
- [テスト](#テスト)
- [プロジェクト構成](#プロジェクト構成)

## 概要
このプロジェクトは、大きな PDF ファイル（例：Kindle の技術書）を指定したページ範囲ごとに分割し、上限サイズ以下に収まるよう管理しやすくするための Python スクリプトを提供します。

## システム要件
- Python 3.9 以上
- `pypdf` ライブラリ（`>=4.0.0`）

## インストール
必要なライブラリをインストールします。

```bash
pip install pypdf
```

`uv` を利用する場合は、`pyproject.toml` を参照して実行できます。

## 使い方
CLI 引数で入力 PDF・出力先・章構成を指定して実行します。

### 1. コマンドライン引数で章を直接指定する場合
```bash
python3 pdf-chapter-splitter/split_pdf.py \
  --input ./Kindle.pdf \
  --output ./output/Kindle/chapters \
  --chapter 00:1-12 \
  --chapter 01:13-22 \
  --max-size-mb 20
```

### 2. JSON ファイルで章構成を指定する場合
配列形式（`[[章名, 開始ページ, 終了ページ], ...]`）またはオブジェクト形式（`[{"name": ..., "start": ..., "end": ...}, ...]`）の JSON ファイルを用意します。

```json
[
  ["00", 1, 12],
  ["01", 13, 22],
  ["02", 23, 38]
]
```

```bash
python3 pdf-chapter-splitter/split_pdf.py \
  --input ./Kindle.pdf \
  --output ./output/Kindle/chapters \
  --chapters ./chapters.json
```

## スクリプトの詳細
### `pdf-chapter-splitter/split_pdf.py` の機能
- **20MB 上限による自動パート分割**: 各章が `MAX_PDF_SIZE_BYTES`（デフォルト 20MB）を超える場合、ページ数がなるべく均等になるように分割し、`<章名>_part01.pdf`、`<章名>_part02.pdf` の形式で出力します。
- **既存ファイルの保全**: 出力ディレクトリは `mkdir(parents=True, exist_ok=True)` で作成し、既存ファイルを一括削除しません。なお、同一出力先へ再実行してパート数が減少した場合は、古い `_part*.pdf` が残る可能性があるため必要に応じて手動で整理してください。
- **入力バリデーション**: 1 ベースのページ番号が PDF の総ページ数内（`1 <= start_page <= end_page <= 総ページ数`）であること、チャプター名の重複やパストラバーサルがないこと、`max_size_bytes > 0` であることを実行前に検証します。

## テスト
ユニットテストを実行するには以下を実行します。

```bash
pytest -v
# または uv を利用する場合:
uv run --no-project --with pypdf --with pytest pytest -v
```

## プロジェクト構成
```text
.
├── pdf-chapter-splitter/
│   └── split_pdf.py      # PDF分割メインスクリプト（CLI対応）
├── tests/
│   └── test_split_pdf.py # ユニットテスト
├── docs/                 # レビュー・設計・計画ドキュメント
├── .gitignore            # キャッシュ・生成物の除外設定
├── pyproject.toml        # Python 要件・依存関係・pytest/coverage 設定
└── README.md             # このファイル
```
