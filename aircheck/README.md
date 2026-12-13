# AirCheck

<img src="src/aircheck/resources/app_icon.png" width="128" alt="AirCheck アイコン">

radiko と NHK らじる★らじるを聴いたり録音（エアチェック）したりできる macOS 用デスクトップアプリです（PySide6 + httpx + ffmpeg）。

> **免責事項**: AirCheck は株式会社radiko・日本放送協会とは関係のない非公式ツールです。
> 各サービスの利用規約の範囲内で、個人的な用途に限ってご利用ください。録音した番組を再配布しないでください。

## 目次

- [主な機能](#主な機能)
- [必要環境](#必要環境)
- [セットアップと起動](#セットアップと起動)
- [録音一覧ファイル（Excel / Google スプレッドシート）](#録音一覧ファイルexcel--google-スプレッドシート)
- [MCP サーバー（AI 連携）](#mcp-サーバーai-連携)
- [ファイル一覧](#ファイル一覧)
- [テスト](#テスト)
- [ログ](#ログ)
- [ライセンス](#ライセンス)

## 主な機能

- **radiko（ラジコ）**: エリア自動判定・47 都道府県エリア切替、全国 109 局の一覧（「全国」エリア）、日別番組表、ライブ聴取・録音、タイムフリー聴取・高速録音、プレミアム会員ログイン（エリアフリー対応）
- **NHK らじる★らじる**: 8 エリア（札幌・仙台・東京・名古屋・大阪・広島・松山・福岡）の R1 / FM ライブ聴取・録音（ラジオ第 2 は 2026 年 3 月で放送終了のため非対応）、番組表、聴き逃し（新着・語学番組）一覧・エピソード聴取・高速録音
- **高音質・高速録音**: VOD 番組（タイムフリー・聴き逃し）の HLS セグメント並列プリフェッチによる高速取得、無劣化 M4A（AAC ストリームコピー）および最高品質 MP3（320kbps）出力に対応
- **録音一覧の自動生成・再構築マクロ**: 録音完了ごとに「一覧（すべて）」＋ラジオ局ごとのシートを新しい順で自動作成・更新（ローカル保存時は VBA マクロ＆実行ボタン付き Excel `.xlsm`、Google Drive 保存時は Google スプレッドシート＋Apps Script マクロ `.gs`）
- **デスクトップ GUI（PySide6）**: マイラジオ・ラジオ局を選ぶ・ラジオ局（番組表／聴き逃し）・設定（ローカル保存／rclone 経由の Google Drive 直接アップロード）の 4 タブ構成＋録音進捗ダイアログ＋ヘルプダイアログ
- **CLI（`aircheck <サブコマンド>`）**: ターミナルからの局一覧・番組表・再生・録音（引数なしの `aircheck` は GUI を起動）
- **MCP サーバー（`aircheck mcp` / `aircheck-mcp`）**: Claude Desktop・Claude Code・Cursor などの AI クライアントから番組検索・お気に入り参照・再生・高速録音を実行可能

## 必要環境

- Python 3.12+ / `uv`
- このリポジトリの `.python-version` は Python 3.15.3 を指定します。`uv sync` は `uv.lock` に記録された検証済みのライブラリを使用します。
- `ffmpeg` および `ffplay`（`brew install ffmpeg`）
- （任意）`VLC` / `IINA` / `mpv`（外部プレイヤーを `VLC → IINA → mpv → ffplay` の順で自動検出して再生）
- （任意）`rclone`（`brew install rclone` — Google Drive 直接アップロード機能を使う場合のみ）

## セットアップと起動

```bash
cd aircheck  # リポジトリを clone したディレクトリ
uv sync --extra dev

# GUI 起動（run.sh）
./run.sh

# CLI 起動（引数を付けると CLI として動作）
./run.sh --help
./run.sh stations --service radiru
```

## 録音一覧ファイル（Excel / Google スプレッドシート）

録音完了時、保存先フォルダ直下に「一覧（すべて）」＋ラジオ局ごとのシート（録音日時の新しい順）で構成された録音一覧ファイルが自動で作成・更新されます。手動でファイルを整理・削除したあとでも、一覧ファイル側からフォルダの現在内容で作り直せます。

### ローカル保存時（マクロ付き Excel: `AirCheck_録音一覧.xlsm`）

- フォルダ内容を再帰走査して全シートを作り直す VBA マクロ（`CatalogMacro.RebuildCatalog`、macOS / Windows 両対応）が組み込まれています。
- 先頭シート（`一覧（すべて）`）右上の **「一覧を再構築」** ボタンを押すと、現在のフォルダ内容から一覧を再生成できます（初回は Excel で「マクロを有効にする」を選択してください）。

### Google Drive 保存時（Google スプレッドシート + Apps Script）

- Google Drive の指定フォルダ直下に、ネイティブの **Google スプレッドシート（`AirCheck_録音一覧`）** と、Google スプレッドシート用の Apps Script マクロ **`AirCheck_録音一覧_GAS.gs`** が自動で作成・更新されます。
- **初回のみマクロ登録手順**:
  1. Google Drive 上の `AirCheck_録音一覧` スプレッドシートを開く
  2. 上部メニュー **「拡張機能」→「Apps Script」** を開き、同じフォルダの `AirCheck_録音一覧_GAS.gs` の内容を貼り付けて保存する
  3. スプレッドシートを再読み込みすると、メニュー **「AirCheck」→「フォルダから一覧を再構築」** から Google Drive フォルダの現在内容で全シートを再構築できます（先頭シートに「挿入」→「図形描画」でボタンを配置し、`rebuildCatalog` を割り当てることも可能です）

## MCP サーバー（AI 連携）

stdio ベースの MCP サーバーを内蔵しています。AI クライアントの MCP 設定に以下を追加してください：

```json
{
  "mcpServers": {
    "aircheck": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/aircheck", "aircheck", "mcp"]
    }
  }
}
```

主な公開ツール: `list_areas`, `list_stations`, `get_programs`, `list_ondemand_series`, `list_ondemand_episodes`, `list_favorites`, `record_live`, `record_timefree`, `record_ondemand`, `list_recordings`, `stop_recording`, `play_live`, `stop_playback`

録音ツールは開始するとすぐに `job_id` を返します。完了状況は `list_recordings` で確認し、途中で止める場合は `stop_recording` に `job_id` を渡してください。`record_ondemand` に渡す `stream_url` は、同じ MCP セッションで先に `list_ondemand_episodes` から取得した URL に限ります。`wait=true` は使用できません。

GUI・CLI・MCP の録音は設定された保存先に保存され、録音一覧も更新されます。自動生成した名前が既存ファイルと重なる場合は別名で保存します。CLI の `--output` と MCP の `output_path` で指定したファイルが既にある場合は上書きせずエラーにします。CLI の明示出力先が通常の保存フォルダの外なら、その出力先フォルダにローカル一覧を作成します。Google Drive 保存時は明示出力先もアップロードし、「ローカルに残す」が無効ならアップロード後に削除します。

## ファイル一覧

```text
.
├── .github/workflows/ci.yml              # GitHub Actions CI（ruff / mypy / pytest）
├── pyproject.toml                        # パッケージ定義・依存関係・pytest/ruff 設定
├── uv.lock                               # 依存関係ロックファイル
├── run.sh                                # 起動スクリプト（GUI / CLI）
├── README.md                             # 本ドキュメント
├── LICENSE                               # MIT ライセンス
├── THIRD_PARTY_NOTICES.md                # サードパーティライセンス表記
├── src/aircheck/
│   ├── __init__.py                       # アプリ名・バージョン定義
│   ├── app.py                            # エントリポイント（GUI / CLI ディスパッチ）
│   ├── cli.py                            # CLI サブコマンド実装
│   ├── mcp_server.py                     # JSON-RPC 2.0 over stdio MCP サーバー
│   ├── core/
│   │   ├── catalog.py                    # 録音一覧（Excel .xlsm / Google スプレッドシート用 .xlsx）作成・更新
│   │   ├── vba_builder.py                # MS-OVBA (vbaProject.bin) およびボタン VML 生成
│   │   ├── config.py                     # 設定・お気に入り永続化、keyring 連携
│   │   ├── filename.py                   # 録音ファイル名のサニタイズ・重複回避
│   │   ├── logging_setup.py              # ローテーション付きファイルログ設定
│   │   ├── models.py                     # データモデル（Station / Program / RecordingJob 等）
│   │   └── timeutil.py                   # JST 基準の現在時刻・日付ユーティリティ
│   ├── services/
│   │   ├── gdrive.py                     # rclone 経由の Google Drive 直接アップロード
│   │   ├── radiko.py                     # radiko API クライアント（認証・局・番組表・TimeFree）
│   │   └── radiru.py                     # NHK らじる★らじる API クライアント（ライブ・番組表・聴き逃し）
│   ├── media/
│   │   ├── player.py                     # 外部プレイヤー自動検出・再生制御
│   │   ├── recorder.py                   # ffmpeg 録音プロセス管理・進捗パース
│   │   └── hls_prefetch.py               # VOD HLS セグメント並列プリフェッチ
│   ├── gui/
│   │   ├── main_window.py                # メインウィンドウ（4 タブ統合・非同期実行）
│   │   ├── recording_dialog.py           # 録音進捗・停止ダイアログ
│   │   ├── help_dialog.py                # Markdown ヘルプ表示ダイアログ
│   │   ├── workers.py                    # バックグラウンド実行ワーカー（QRunnable）
│   │   ├── tabs/
│   │   │   ├── my_radio_tab.py           # マイラジオ（お気に入り）タブ
│   │   │   ├── search_tab.py             # ラジオ局を選ぶタブ
│   │   │   ├── station_detail_tab.py     # ラジオ局詳細（番組表・聴き逃し）タブ
│   │   │   └── settings_tab.py           # 設定タブ（保存先・プレミアム会員設定）
│   │   └── widgets/
│   │       ├── image_cache.py            # 非同期画像取得＋メモリ/ディスクキャッシュ
│   │       ├── mac_controls.py           # macOS 風スタイル・共通 UI パーツ
│   │       ├── path_bar.py               # パスバーウィジェット
│   │       └── station_grid.py           # 放送局カード・フローレイアウトグリッド
│   └── resources/
│       ├── app_icon.svg                  # アプリアイコン元データ（SVG）
│       ├── app_icon.png                  # アプリアイコン（PNG）
│       ├── AppIcon.icns                  # macOS アプリアイコン（ICNS）
│       ├── help_howto.md                 # ヘルプ：操作説明
│       ├── help_faq.md                   # ヘルプ：FAQ
│       ├── catalog_macro.bas             # 録音一覧 Excel 埋め込み用 VBA マクロ
│       └── catalog_macro.gs              # 録音一覧 Google スプレッドシート用 Apps Script マクロ
└── tests/
    ├── test_catalog.py                   # 録音一覧（Excel マクロ・ボタン / Google シート / GAS）のテスト
    ├── test_cli_and_app.py               # CLI・アプリエントリポイントのテスト
    ├── test_config.py                    # 設定・ファイル名・モデル周りのテスト
    ├── test_e2e_live.py                  # 実ネットワーク接続ライブ E2E テスト（-m live）
    ├── test_e2e_offline.py               # オフライン E2E テスト
    ├── test_gdrive.py                    # Google Drive（rclone / スプレッドシート / GAS）のテスト
    ├── test_gui.py                       # GUI タブ・ウィジェット・ダイアログのテスト
    ├── test_hardening.py                 # 堅牢性（ログ・JST・再接続・破損設定退避）テスト
    ├── test_hls_prefetch.py              # HLS 並列プリフェッチのテスト
    ├── test_mcp_server.py                # MCP サーバーのテスト
    ├── test_radiko.py                    # radiko クライアントのテスト
    ├── test_radiru.py                    # らじる★らじるクライアントのテスト
    ├── test_recorder.py                  # 録音・再生制御のテスト
    └── test_security_and_errors.py       # セキュリティ・異常系ハンドリングのテスト
```

## テスト

```bash
uv run pytest -v
uv run ruff check src tests
uv run mypy src

# 実ネットワークに接続するライブ E2E テスト（radiko は国内 IP が必要）
uv run pytest -m live -o addopts=""
```

## ログ

設定ディレクトリ配下の `logs/aircheck.log` に出力されます（macOS では `~/Library/Application Support/AirCheck/logs/`、1 MB × 5 世代でローテーション）。

## ライセンス

[MIT License](LICENSE)。依存ソフトウェアのライセンスは [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照してください。
アイコンの元データは `src/aircheck/resources/app_icon.svg` です（`rsvg-convert` と `iconutil` で PNG / icns を生成）。
