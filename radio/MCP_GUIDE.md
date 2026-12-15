# MCP サーバー実装ガイド

## 概要

このプロジェクトは **Model Context Protocol (MCP)** サーバーとして実装されており、AI アシスタント（Claude など）から NHK ラジオダウンローダーの機能を利用できます。

## セットアップ

### 1. MCP ライブラリのインストール

```bash
pip install mcp
```

### 2. Claude クライアント設定

Claude Desktop や他の MCP クライアント設定に以下を追加します：

```json
{
  "mcpServers": {
    "nhk-radio": {
      "command": "python",
      "args": ["-m", "nhk_radio.mcp"],
      "description": "NHK ラジオダウンローダー MCP サーバー"
    }
  }
}
```

**Claude Desktop の場合:**
- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`

## 利用可能なツール

### 1. `list_programs`

利用可能な全ての番組を一覧表示します。

**入力:**
- `service` (optional): サービス指定 (`all`, `g1`, `g2`, `fm`) - デフォルト: `all`

**出力:**
- 利用可能な番組のリスト（JSON 形式）

**例:**
```
Claude: 「g1 サービスの全番組を表示して」
→ list_programs を service: "g1" で実行
```

### 2. `search_programs`

キーワードで番組を検索します。

**入力:**
- `query` (required): 検索キーワード
- `service` (optional): サービス指定 - デフォルト: `all`

**出力:**
- マッチした番組のリスト

**例:**
```
Claude: 「『朝ドラ』を検索して」
→ search_programs を query: "朝ドラ" で実行
```

### 3. `get_program_info`

特定の番組の詳細情報を取得します。

**入力:**
- `program_id` (required): 番組 ID

**出力:**
- 番組の詳細情報（タイトル、説明、放送日など）

**例:**
```
Claude: 「番組 abc123 の詳細情報をください」
→ get_program_info を program_id: "abc123" で実行
```

### 4. `download_program`

番組をダウンロードします。

**入力:**
- `program_id` (required): 番組 ID
- `output_dir` (optional): 出力ディレクトリ - デフォルト: `downloads`

**出力:**
- ダウンロード開始の確認

**例:**
```
Claude: 「番組 abc123 をダウンロードして」
→ download_program を program_id: "abc123" で実行
```

## 実装の詳細

### MCP サーバーの構造

```
nhk_radio/
├── mcp.py           # MCP サーバー実装
├── cli.py           # CLI コマンド（MCP と共通使用）
├── core.py          # コア機能
└── ...
```

### NHKRadioMCPServer クラス

- **`setup_tools()`**: MCP ツールを登録
- **`handle_*`**: 各ツールのハンドラー実装
- **`run()`**: サーバーの実行ループ

### ツール実行フロー

```
AI Client (Claude)
      ↓
  MCP Server
      ↓
  Tool Handler
      ↓
  NHKRadioClient
      ↓
  NHK Radio API
```

## 開発とテスト

### サーバーの手動起動

```bash
python -m nhk_radio.mcp
```

### MCP インスペクタを使用した検証

```bash
# MCP Inspector のインストール
npm install -g @modelcontextprotocol/inspector

# サーバーをインスペクタで起動
mcp-inspector python -m nhk_radio.mcp
```

## トラブルシューティング

### サーバーが起動しない

1. `mcp` ライブラリがインストールされているか確認
   ```bash
   pip list | grep mcp
   ```

2. Python バージョンを確認（3.13 以上推奨）
   ```bash
   python --version
   ```

### ツールが呼び出されない

1. Claude Desktop/クライアントの設定ファイルが正しいか確認
2. サーバーログを確認
   ```bash
   # サーバーを詳細ログで起動
   LOGLEVEL=DEBUG python -m nhk_radio.mcp
   ```

3. MCP インスペクタでツール登録を確認

## セキュリティに関する注意

- MCP サーバーはローカルシステムでのみ実行してください
- NHK サイトへのアクセスは利用規約を遵守してください
- ダウンロードデータの著作権については、NHK の利用規約に従ってください

## 拡張機能

今後の拡張計画：

- [ ] ダウンロード進捗のリアルタイム通知
- [ ] スケジュール設定機能
- [ ] フィルタリング・カテゴリー分類
- [ ] クラウドストレージ連携
- [ ] 字幕データの取得

## 参考資料

- [MCP 公式ドキュメント](https://modelcontextprotocol.io/)
- [Claude Desktop 設定ガイド](https://claude.ai/resources/claude-desktop)
- [NHK ラジオ聞き逃し API ドキュメント](https://www.nhk.or.jp/)
