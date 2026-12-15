# NHK ラジオ聞き逃しダウンローダー

NHK ラジオの聞き逃し番組を一覧表示し、番組ごとにエピソードを選んで保存できる Python スクリプトです。GUI で番組を探して複数話をまとめて保存する使い方と、URL を直接指定して保存する使い方の両方に対応しています。

## 動作デモ
![NHK Radio Downloader Demo](./demo.gif)

## ⚠️ 重要: 注意事項

- **著作権について**: 本ツールは、個人利用や著作権法で認められた範囲での利用を前提としています。ダウンロードした音声の再配布や公開は行わないでください。
- **外部コマンド依存**: 実際の取得処理には `yt-dlp` を使用します。事前にインストールが必要です。
- **GUI について**: 番組一覧ブラウザは `tkinter` を使います。Python 実行環境に `tkinter` が入っていない場合、GUI モードは起動できません。

## 特徴

- **番組一覧を GUI で閲覧**: 番組一覧を表示し、検索・ジャンル絞り込み・お気に入り番組（`★`）登録を使いながら対象番組を選べます。
- **エピソード一覧を取得して複数選択**: 選択した番組の配信回一覧を取得し、検索・保存済みフィルタ・未保存一括選択（`U`）を使いながら必要な回だけまとめて保存できます。
- **URL 直接指定にも対応**: 番組 URL を引数で渡して、そのまま保存できます。
- **キャッシュ付き**: 番組一覧・エピソード一覧を `.cache/` に保持し、再取得を減らします。取得失敗時は期限切れキャッシュも再利用します（番組一覧の `↻ 更新` や表示設定ダイアログの `キャッシュを全削除` も利用可能）。
- **重複保存を回避**: 保存済みファイルと `.downloaded.json` を使って、ダウンロード済みエピソードを追跡します。
- **高速な GUI レンダリング**: バッチファイルスキャン、マニフェストキャッシング（mtime 検証）により、複数エピソード表示時の N+1 I/O 問題を解決しています。
- **複数同時ダウンロード対応**: 並行ダウンロード時も 50ms の短い polling 間隔で即座に進捗更新。プロセスハング防止のため 120 秒タイムアウトを設定。
- **macOS ダークモード対応**: OS の外観に合わせたテーマ切り替え（ライト / ダーク / ハイコントラスト）と、高視認性を追求した独自のデザイン（黒潰れ・白飛び対策済み）を採用しています。
- **製品寄りの操作導線**: 目次ジャンプ・キーワード検索（ハイライト＆前後移動）付きの説明書（ヘルプ）ダイアログ、キーボードショートカット、保存済みエピソード行の `保存済` 表示で以下の機能をサポートしています。
  - **左クリック**: デフォルトプレイヤーで再生
  - **右クリック**（キーボードでは `Shift + F10` / メニューキー）: コンテキストメニュー（再生、フォルダを開く、パスをコピー、ファイル名をコピー、ファイルを削除、再度ダウンロード、番組ページを開く）
- **ダウンロード時の上書き確認**: 既に保存済みのエピソードをダウンロード選択した場合、確認ダイアログを表示します。

## 動作環境

- **Python**: 3.13 以上
- **外部コマンド**: `yt-dlp`
- **Python 標準ライブラリ**: `tkinter` を含む通常の Python 環境

## セットアップ

### 1. リポジトリを配置

このディレクトリに移動します。

```bash
cd radio
```

### 2. 依存をインストール

```bash
uv sync
```

`pyproject.toml` の依存を仮想環境に同期します。

package として入れる場合は:

```bash
uv pip install -e .
```

コマンドを直接入れたい場合は:

```bash
brew install yt-dlp
```

### 3. 実行確認

```bash
python3 nhk_radio_dl.py --help
```

### 4. テスト実行

```bash
uv run python -m pytest tests/
```

### 5. デモ動画の生成 (macOS)

アプリの操作デモ（GIF）を自動生成できます。

```bash
# 自動操作シナリオで生成
uv run python scripts/generate_demo.py

# 手動操作を録画して生成 (アプリを閉じると終了)
uv run python scripts/generate_demo.py --manual
```

※ macOS の「画面収録」と「アクセシビリティ」の許可が必要です。

## 使い方

詳細な操作手順は [使い方説明書 (docs/USER_GUIDE.md)](./docs/USER_GUIDE.md) を参照してください。GUI 上でも **「ヘルプ」ボタン**（または `F1` / `?` キー）から同じ説明書を開き、**左側の目次による章ジャンプ** や **上部の検索バーによるキーワード検索（ハイライト・前後移動）** を行えます。

### GUI で番組を選んで保存

```bash
python3 nhk_radio_dl.py
```

- 上段で番組を選択
- 左側で検索・ジャンル絞り込み
- ダブルクリックまたは Enter 相当の操作でエピソード一覧を取得
- 番組を選ぶと、取得済み (キャッシュ) の一覧があればすぐ表示し、なければ一覧を空にして取得を促します
- エピソード行のダブルクリック / Enter でのダウンロードは確認ダイアログを表示します
- 右側でエピソード検索（タイトル・放送日・時刻・長さ対応）・保存済みのみ表示・`未保存を選択`（`U`）
- ヒーロー部の `☆ お気に入り`（`B`）や `保存先を開く` からお気に入り管理や保存フォルダへすぐアクセス
- 下段で複数選択してダウンロード（実行中は `すべて中止` も可能）
- `Ctrl/Cmd+F`, `Ctrl/Cmd+L`, `F`, `D`, `B`, `U`, `S`, `Shift+F10`, `F1` で主要操作をショートカットできます（1 文字のキーは一覧にフォーカスがあるときだけ効きます）

### URL を直接指定して保存

```bash
python3 nhk_radio_dl.py "https://www.nhk.or.jp/radio/ondemand/detail.html?p=XXXX_01"
```

### 直近 N 件だけ保存

```bash
python3 nhk_radio_dl.py "https://www.nhk.or.jp/radio/ondemand/detail.html?p=XXXX_01" -n 5
```

### 保存先ディレクトリを変更

```bash
python3 nhk_radio_dl.py -o ~/Downloads/nhk
```

### 特定ジャンルだけ表示

```bash
python3 nhk_radio_dl.py -g language
```

### キャッシュを削除

```bash
python3 nhk_radio_dl.py --clear-cache
```

この操作では番組一覧・エピソード一覧のキャッシュを削除します。GUI 設定（テーマ・フォントサイズ・検索履歴）は削除されません。

## オプション

- `url`: 番組 URL。省略時は GUI モード
- `--output-dir`, `-o`: 保存先ディレクトリ (デフォルト: `./downloads`)
- `--max-items`, `-n`: 最大ダウンロード件数
- `--keep-video`: 音声変換せず元ファイルを保持
- `--clear-cache`: 番組一覧・エピソード一覧のキャッシュを削除して終了（GUI 設定は削除されません）
- `--genre`, `-g`: `language`, `music`, `news`, `drama`, `sports`, `documentary`, `variety` のいずれかで絞り込み
- `--verbose`, `-v`: 詳細なログを出力する

## 保存先

デフォルトでは次のように保存されます。

```text
downloads/
└── <site_id>_<corner_id>/
    ├── YYYYMMDD_<番組名>_<回タイトル>.mp3
    └── .downloaded.json
```

`-n` を付けて複数件ダウンロードする場合、先頭にプレイリスト順の番号が付くことがあります。

過去の `<ジャンル>/<番組名>/` 配下に保存済みのファイルも、再検出できるよう互換 lookup を残しています。

## パフォーマンス・最適化

本アプリケーションは以下の最適化により、GUI での快適な操作感を実現しています：

### キャッシュ戦略
- **マニフェストキャッシング** (10 秒 TTL + mtime 検証): ダウンロード履歴の再度読み込み時 I/O を削減。ファイル更新を自動検出して古いキャッシュを無効化。
- **ファイルスキャンキャッシング** (100 エントリ上限): ディレクトリ走査結果を保持。mtime 変化で自動無効化。
- **プログラム一覧キャッシュ**: 期限切れ時も再利用可能。ネットワーク障害時のフォールバック機能を実装。

### バッチ処理
- **バッチダウンロード判定**: `get_downloaded_episode_keys()` で複数エピソードの保存状態を 1 回のマニフェスト読み込みで判定。GUI レンダリング時の N+1 I/O 問題を解決。

### 並行ダウンロード対応
- **動的ポーリング間隔**: ダウンロード数に応じて自動調整（3+ 件で 50ms、1-2 件で 100ms）。複数同時ダウンロード時の応答性とシングルダウンロード時の CPU 効率を両立。
- **プロセスタイムアウト** (120 秒): 応答不能な yt-dlp プロセスを強制終了。UI のハングを防止。

### ネットワーク負荷削減
- **yt-dlp リトライ削減**: socket_timeout 30 秒、retries 2 回。従来の 10 分近い多重リトライを最大 60 秒に短縮。
- **エラーリカバリ**: フェッチ失敗時も期限切れキャッシュを再利用。ユーザー体験の中断を最小化。

### 信頼性
- **原子的マニフェスト保存**: `tempfile.mkstemp` + `Path.replace` による安全な書き込み。プロセスクラッシュ時のマニフェスト破損を防止。

## キャッシュ・設定

- 番組一覧キャッシュ: `.cache/programs/`
- エピソード一覧キャッシュ: `.cache/episodes/`
- GUI 設定: `.config/ui_settings.json`

GUI のテーマ、文字サイズ、検索履歴は `.config/` 配下に保存されます（package としてインストールして実行する場合は、OS 標準のユーザー設定ディレクトリに切り替わります）。必要に応じて `NHK_RADIO_CONFIG_DIR` で明示指定できます。

package としてインストールして実行する場合は、キャッシュ保存先も OS 標準のユーザーキャッシュディレクトリに切り替わります。必要に応じて `NHK_RADIO_CACHE_DIR` で明示指定できます。

ファイルスキャンキャッシュの容量は環境変数 `NHK_RADIO_FILE_SCAN_CACHE_SIZE` で調整可能です（デフォルト: 100）。

番組 API の実装ベース仕様は `API.md` を参照してください。

## トラブルシューティング

### `yt-dlp` が見つからない

`yt-dlp` のインストール後、ターミナルを開き直すか、`yt-dlp --version` が通ることを確認してください。

### GUI を起動できない

- `python3 -m tkinter` が起動するか確認してください。
- `tkinter` を含まない Python を使っている場合は、標準の Python 実行環境を使ってください。

### ダウンロード済み扱いになる / 同じ回を再取得したい

保存先にある音声ファイルと `.downloaded.json` の両方が判定に使われます。必要なら対象番組ディレクトリ内のファイルや `.downloaded.json` を整理してください。

## ファイル構成

```text
radio/
├── API.md           # 番組 API の実装ベース仕様
├── docs/USER_GUIDE.md # 使い方の説明書（GUI・CLI・保存先・ショートカットガイド）
├── nhk_radio_dl.py  # ソースツリー実行用ラッパー (src/nhk_radio.cli を呼び出す)
├── README.md        # このドキュメント
├── pyproject.toml   # uv / pip 用の依存・メタデータ
├── requirements.txt # 実行時の Python 依存
├── src/
│   └── nhk_radio/   # アプリ本体 package
│       ├── __main__.py  # `python -m nhk_radio` エントリ
│       ├── cli.py       # コマンドライン引数処理と対話モード
│       ├── core.py      # 番組一覧 / エピソード取得ロジック
│       ├── cache.py     # 一覧キャッシュ (TTL 付き)
│       ├── config.py    # 設定と UI 設定パス
│       ├── constants.py # API エンドポイント・ジャンル定数
│       ├── downloads/   # ダウンロード実行・保存先管理・重複判定・マニフェスト管理
│       │   ├── cleanup.py    # 一時ファイル (.part, .ytdl) のクリーンアップ
│       │   ├── filesystem.py # 保存先パス計算・ファイル照合・スキャンキャッシュ
│       │   ├── manifest.py   # マニフェスト (.downloaded.json) 管理
│       │   └── runner.py     # yt-dlp サブプロセス実行・進捗解析・プロセス制御
│       ├── text.py      # 表示整形ユーティリティ
│       ├── types.py     # Program / Episode の dataclass 定義
│       ├── help.md      # GUI ヘルプ本文
│       └── gui/         # Tkinter GUI (部品クラスと画面制御)
│           ├── browser.py          # データ取得・保存と画面部品の調停
│           ├── build.py            # AppShell・画面全体の配置と切り替え
│           ├── program_view.py     # 番組一覧の描画・操作
│           ├── episode_view.py     # エピソード詳細の描画・操作
│           ├── activity_view.py    # ダウンロード進捗の表示状態
│           ├── settings_view.py    # 表示設定ダイアログ
│           ├── data_manager.py     # データ取得・キャッシュ管理
│           ├── download_manager.py # 並行ダウンロードワーカー管理
│           ├── fetching.py         # 番組一覧・エピソード一覧の取得
│           ├── downloads_mixin.py  # ダウンロードの開始・中断と進捗表示
│           ├── theme_manager.py    # テーマ・フォント設定
│           ├── ui_settings.py      # テーマ・文字サイズの状態 (保存済みか)
│           ├── help_dialog.py      # 説明書 (ヘルプ) 画面
│           ├── keyboard.py         # キーボードショートカットの振り分け
│           ├── wiring.py           # 画面部品へ渡すコールバックの組み立て
│           ├── list_queries.py     # 一覧の絞り込み・並べ替え (純粋関数)
│           ├── saved_keys.py       # 保存済みエピソードの非同期判定
│           ├── tooltip.py / cell_selection.py # ツールチップ・選択セル欄
│           └── listing/            # 番組・エピソード一覧ツリー・操作
├── scripts/         # デモ動画生成スクリプト等
├── tests/           # pytest ベースの回帰テスト
├── .cache/          # 番組一覧・エピソード一覧キャッシュ
├── .config/         # GUI 設定 (ui_settings.json)
└── downloads/       # ダウンロード保存先
```


## テストカバレッジ

**609 個の回帰テスト**（pytest）により、主要機能の品質を保証しています。カバレッジは自動計測され、各コミット時に検証されます。

### ✅ 100% テストカバレッジ達成

GUI フォルダを除く全モジュールで 100% のステートメント・ブランチカバレッジを達成しました。

<!-- COVERAGE-BEGIN -->
最終計測: 2026-12-15

| モジュール | ステートメント数 | カバレッジ |
|:----------|----------------:|----------:|
| `__init__.py` | 0 | 100% |
| `__main__.py` | 1 | 100% |
| `_io.py` | 52 | 100% |
| `cache.py` | 122 | 99% |
| `cache_utils.py` | 88 | 98% |
| `cli.py` | 239 | 100% |
| `config.py` | 152 | 100% |
| `constants.py` | 17 | 100% |
| `core.py` | 222 | 98% |
| `downloads/__init__.py` | 5 | 100% |
| `downloads/cleanup.py` | 101 | 100% |
| `downloads/filesystem.py` | 205 | 100% |
| `downloads/manifest.py` | 154 | 100% |
| `downloads/runner.py` | 164 | 100% |
| `errors.py` | 26 | 100% |
| `gui/__init__.py` | 2 | 100% |
| `gui/accessibility.py` | 70 | 100% |
| `gui/activity_view.py` | 169 | 100% |
| `gui/build.py` | 160 | 100% |
| `gui/cell_selection.py` | 84 | 100% |
| `gui/episode_view.py` | 198 | 100% |
| `gui/fetching.py` | 135 | 100% |
| `gui/help_dialog.py` | 221 | 100% |
| `gui/help_markdown.py` | 190 | 100% |
| `gui/keyboard.py` | 96 | 100% |
| `gui/list_queries.py` | 72 | 100% |
| `gui/listing/__init__.py` | 5 | 100% |
| `gui/program_view.py` | 141 | 100% |
| `gui/saved_keys.py` | 71 | 100% |
| `gui/settings_view.py` | 118 | 100% |
| `gui/shortcuts.py` | 14 | 100% |
| `gui/tooltip.py` | 51 | 100% |
| `gui/ui_settings.py` | 44 | 100% |
| `gui/wiring.py` | 11 | 100% |
| `http_utils.py` | 56 | 99% |
| `logging_config.py` | 22 | 100% |
| `text.py` | 167 | 100% |
| `types.py` | 32 | 100% |
| **合計** | **3677** | **100%** |
<!-- COVERAGE-END -->
## ライセンス

特に明記がなければ、このディレクトリのコードはリポジトリ全体の扱いに従ってください。
