# AirCheck

<img src="src/aircheck/resources/app_icon.png" width="128" alt="AirCheck アイコン">

radiko と NHK らじる★らじるを聴いたり録音（エアチェック）したりできる macOS 用デスクトップアプリです（PySide6 + httpx + ffmpeg）。

> **免責事項**: AirCheck は株式会社radiko・日本放送協会とは関係のない非公式ツールです。
> 各サービスの利用規約の範囲内で、個人的な用途に限ってご利用ください。録音した番組を再配布しないでください。

## 主な機能

- **radiko（ラジコ）**: エリア自動判定・47都道府県エリア切替、全国 109 局の一覧（「全国」エリア）、日別番組表、ライブ聴取・録音、タイムフリー聴取・録音、プレミアム会員ログイン（エリアフリー対応）
- **NHK らじる★らじる**: 8エリア（札幌・仙台・東京・名古屋・大阪・広島・松山・福岡）の R1 / FM ライブ聴取・録音（ラジオ第 2 は 2026 年 3 月で放送終了のため非対応）、番組表、聞き逃し（新着・語学番組）一覧・エピソード聴取・録音
- **デスクトップ GUI（PySide6）**: マイラジオ（お気に入り）・放送局を探す・放送局詳細（番組表／聞き逃し）・設定の4タブ構成＋下部ミニプレイヤーバー＋録音マネージャダイアログ
- **CLI（`aircheck <サブコマンド>`）**: ターミナルからの局一覧・番組表・再生・録音（引数なしの `aircheck` は GUI を起動）
- **MCP サーバー（`aircheck mcp` / `aircheck-mcp`）**: Claude Desktop・Claude Code・Cursor などの AI クライアントから番組検索・お気に入り参照・再生・高速録音を実行可能

## MCP サーバー（AI 連携）

stdio ベースの MCP サーバーを内蔵しています。AI クライアントの MCP 設定に以下を追加してください：

```json
{
  "mcpServers": {
    "aircheck": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/radrec", "aircheck", "mcp"]
    }
  }
}
```

主な公開ツール: `list_areas`, `list_stations`, `get_programs`, `list_ondemand_series`, `list_ondemand_episodes`, `list_favorites`, `record_live`, `record_timefree`, `record_ondemand`, `list_recordings`, `stop_recording`, `play_live`, `stop_playback`

## 必要環境

- Python 3.12+ / `uv`
- `ffmpeg` および `ffplay`（`brew install ffmpeg`）
- （任意）`vlc`（外部プレイヤー連携を使う場合）

## セットアップ & 起動

```bash
cd radrec  # リポジトリを clone したディレクトリ
uv sync --extra dev

# GUI 起動（run.sh）
./run.sh

# CLI 起動（引数を付けると CLI として動作）
./run.sh --help
./run.sh stations --service radiru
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
