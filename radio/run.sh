#!/bin/bash

# NHK ラジオダウンローダーを起動するスクリプト

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

# 依存関係をインストール（初回実行時など）
if [ "$1" = "--install" ] || [ "$1" = "-i" ]; then
    echo "依存関係をインストール中..."
    uv sync
    shift
fi

# 依存関係がインストールされているか確認
if [ ! -d ".venv" ]; then
    echo "依存関係をインストール中..."
    uv sync
fi

# 仮想環境を有効化
source .venv/bin/activate

# GUI モードで起動（デフォルト）
# URL を指定した場合はダウンロードモード、省略時は GUI
if [ $# -eq 0 ]; then
    echo "GUI モードで起動..."
    # ログファイルへのリダイレクト
    LOG_FILE="${HOME}/.nhk_radio/logs/app.log"
    mkdir -p "$(dirname "$LOG_FILE")"
    
    # ログファイルをクリア（前回実行時のログを削除）
    > "$LOG_FILE"
    
    # バックグラウンドで実行してログをファイルに出力
    PYTHONUNBUFFERED=1 nhk-radio >> "$LOG_FILE" 2>&1 &
    APP_PID=$!
    
    # ログファイルをリアルタイム監視
    sleep 0.5
    tail -f "$LOG_FILE" &
    TAIL_PID=$!
    
    # Ctrl+C でアプリとtailを終了
    trap "kill $APP_PID $TAIL_PID 2>/dev/null; exit 0" INT TERM
    
    # アプリが終了するまで待機（待機中は ログ監視を継続）
    wait $APP_PID
    
    # tail プロセスを終了
    kill $TAIL_PID 2>/dev/null
    wait $TAIL_PID 2>/dev/null || true
else
    nhk-radio "$@"
fi
