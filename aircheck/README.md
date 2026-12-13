# AirCheck

<img src="src/aircheck/resources/app_icon.png" width="128" alt="AirCheck アイコン">

AirCheck は、radiko と NHK らじる★らじるの番組を聴取・録音する macOS 用デスクトップアプリです。GUI のほか、CLI と AI クライアント向けの MCP サーバーを利用できます。

> **免責事項**: AirCheck は株式会社 radiko・日本放送協会とは関係のない非公式ツールです。各サービスの利用規約の範囲内で、個人的な用途に限ってご利用ください。録音した番組を再配布しないでください。

## 目次

- [主な機能](#主な機能)
- [動作環境](#動作環境)
- [セットアップ](#セットアップ)
- [使い方](#使い方)
  - [GUI](#gui)
  - [CLI](#cli)
  - [MCP サーバー](#mcp-サーバー)
- [録音ファイルと一覧](#録音ファイルと一覧)
  - [ローカル保存](#ローカル保存)
  - [Google Drive 保存](#google-drive-保存)
- [開発とテスト](#開発とテスト)
- [ディレクトリ構成](#ディレクトリ構成)
- [ログ](#ログ)
- [ライセンス](#ライセンス)

## 主な機能

| 対象 | できること |
| --- | --- |
| radiko | エリアの自動判定・切り替え、放送局と番組表の表示、ライブ聴取・録音、タイムフリー聴取・録音、プレミアム会員ログイン |
| NHK らじる★らじる | 対応エリアの R1 / FM のライブ聴取・録音、番組表、聴き逃し・語学番組の一覧、エピソードの聴取・録音 |
| 録音 | M4A（AAC ストリームコピー）または MP3（320 kbps）で保存。タイムフリー・聴き逃しでは HLS セグメントの並列取得に対応 |
| 録音一覧 | 録音完了時に全件と放送局別の一覧を更新。ローカルでは Excel、Google Drive ではスプレッドシートを利用 |

GUI は「マイラジオ」「ラジオ局を選ぶ」「ラジオ局の詳細」「設定」の 4 タブで構成されています。設定から保存先や radiko プレミアム会員の情報を管理できます。

## 動作環境

- macOS、Python 3.12 以降、`uv`。このリポジトリの `.python-version` は Python 3.15.3 を指定しています。
- 録音には `ffmpeg`、再生には VLC / IINA / mpv / `ffplay` のいずれかが必要です。外部プレイヤーはこの順に自動検出します。`brew install ffmpeg` で `ffmpeg` と `ffplay` を導入できます。
- Google Drive へ直接保存する場合のみ `rclone` が必要です（`brew install rclone`）。

## セットアップ

リポジトリを取得したあと、AirCheck のディレクトリで依存関係をインストールします。`uv sync` は `uv.lock` に記録されたバージョンを使用します。

```bash
cd aircheck
uv sync
./run.sh
```

`run.sh` は引数なしで GUI を起動します。引数を付けると CLI として動作します。開発ツールも使う場合は `uv sync --extra dev` を実行してください。

## 使い方

### GUI

```bash
./run.sh
```

画面の「設定」で録音先を選び、「ラジオ局を選ぶ」から局を開いて再生・録音します。よく聴く局は「マイラジオ」に登録できます。

### CLI

```bash
./run.sh --help
./run.sh stations --service radiru
./run.sh programs --service radiko --station TBS
./run.sh record --service radiko --station TBS --duration 60
```

`stations`、`programs`、`play`、`record`、`record-timefree`、`ondemand` を利用できます。各コマンドの引数は `./run.sh <コマンド> --help` で確認してください。

`record` と `record-timefree` では `--output` で保存ファイルを指定できます。指定先にファイルが存在する場合は上書きせずエラーにします。省略した場合は保存先に名前を自動生成し、同名のファイルがあれば別名で保存します。

### MCP サーバー

stdio 方式の MCP サーバーを内蔵しています。AI クライアントの MCP 設定に次を追加し、`/path/to/aircheck` を実際のディレクトリに置き換えてください。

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

`aircheck-mcp` でも起動できます。主なツールは `list_stations`、`get_programs`、`list_ondemand_episodes`、`list_favorites`、`record_live`、`record_timefree`、`record_ondemand`、`list_recordings`、`stop_recording`、`play_live` です。

録音ツールは開始後すぐに `job_id` を返します。進捗は `list_recordings` で確認し、停止するときは `stop_recording` に `job_id` を渡します。`record_ondemand` の `stream_url` には、同じ MCP セッションで先に `list_ondemand_episodes` から取得した URL を指定してください。`wait=true` は使用できません。

## 録音ファイルと一覧

録音が完了すると、保存先に「一覧（すべて）」と放送局別のシートを持つ録音一覧が作成・更新されます。手動で録音ファイルを移動・削除した場合は、一覧の再構築機能で現在のフォルダ内容を反映できます。

GUI・CLI・MCP の録音は設定された保存先に保存されます。CLI の `--output` または MCP の `output_path` で別の場所を指定した場合、ローカル保存では指定先フォルダに一覧を作成します。Google Drive 保存時は明示した出力ファイルもアップロードし、「ローカルに残す」が無効ならアップロード後にローカルのファイルを削除します。

### ローカル保存

`AirCheck_録音一覧.xlsm` を作成します。Excel の先頭シートにある「一覧を再構築」ボタンで、保存先を再帰的に調べて一覧を更新できます。初回は Excel でマクロを有効にしてください。

### Google Drive 保存

指定フォルダに Google スプレッドシート `AirCheck_録音一覧` と Apps Script ファイル `AirCheck_録音一覧_GAS.gs` を作成します。再構築マクロの登録は初回のみ必要です。

1. Google Drive 上の `AirCheck_録音一覧` を開きます。
2. 「拡張機能」→「Apps Script」を開き、同じフォルダの `AirCheck_録音一覧_GAS.gs` の内容を貼り付けて保存します。
3. スプレッドシートを再読み込みし、「AirCheck」→「フォルダから一覧を再構築」を選びます。

## 開発とテスト

```bash
uv sync --extra dev
uv run ruff check src tests
uv run mypy src
uv run pytest --cov=aircheck --cov-fail-under=100
```

通常のテストでは実ネットワークを使う `live` テストを除外します。実サービスへの接続を確認する場合は `uv run pytest -m live -o addopts=""` を実行してください（radiko は国内 IP が必要です）。

GitHub Actions の [AirCheck CI](../.github/workflows/aircheck-ci.yml) も Ruff、mypy、オフラインテストと行カバレッジ 100% を確認します。

## ディレクトリ構成

| パス | 内容 |
| --- | --- |
| [`src/aircheck/app.py`](src/aircheck/app.py)、[`cli.py`](src/aircheck/cli.py)、[`mcp_server.py`](src/aircheck/mcp_server.py) | GUI / CLI の起動、CLI コマンド、MCP サーバー |
| [`src/aircheck/core/`](src/aircheck/core/) | 設定、データモデル、ファイル名、録音一覧の生成 |
| [`src/aircheck/services/`](src/aircheck/services/) | radiko、NHK らじる★らじる、Google Drive との連携 |
| [`src/aircheck/media/`](src/aircheck/media/) | 再生、録音、HLS 取得 |
| [`src/aircheck/gui/`](src/aircheck/gui/) | タブ、ダイアログ、ウィジェット |
| [`src/aircheck/resources/`](src/aircheck/resources/) | アイコン、ヘルプ、一覧のマクロ |
| [`tests/`](tests/) | 単体テストと E2E テスト |
| [`docs/`](docs/) | コードレビューと依存関係更新の記録 |

## ログ

設定ディレクトリの `logs/aircheck.log` に出力します。macOS の標準設定では `~/Library/Application Support/AirCheck/logs/` です。ログは 1 MB ごとに切り替え、5 世代を保持します。

## ライセンス

[MIT License](LICENSE)。依存ソフトウェアのライセンスは [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) を参照してください。アイコンの元データは [`app_icon.svg`](src/aircheck/resources/app_icon.svg) です。
