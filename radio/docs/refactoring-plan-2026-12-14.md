# radio リファクタリング計画（2026-12-14）

実装（約 8,200 行）とテスト（41 ファイル、約 10,300 行）の全体を見直す。
設計の見直しも行うが、利用者から見える動作は変えない。

- 変えないもの: CLI のオプションと出力、画面とキー操作、ファイル名、`.downloaded.json`・キャッシュ・設定ファイルの形式と置き場所
- 動作が変わる候補は §7 に分けて挙げ、今回は手を付けない

## 1. 進め方

- 段階ごとに、`uv run ruff check .`、`uv run mypy .`、`uv run pytest` を通す（カバレッジは 100% を保つ）
- CI の「Non-GUI Coverage」と同じ確認（`scripts/check_non_gui_coverage.py`）も通す
- 第 1 段階でテストの安全網を固めてから、実装に手を入れる
- 第 2 段階と第 3 段階は扱うファイルがほぼ重ならないので、並行して進める
- GUI（第 4 段階）は、第 2・3 段階で変わる設定やダウンロードの API に合わせるため、その後に進める
- テストファイルの移動（第 5 段階）は差分が大きいので最後に回す

## 2. 第 1 段階: テストの安全網

| # | 内容 |
|---|---|
| T1 | `conftest.py` に autouse の fixture を置き、`NHK_RADIO_CACHE_DIR` と `NHK_RADIO_CONFIG_DIR` を一時フォルダにする。いまは GUI のテストが、Git で管理している `radio/.config/ui_settings.json` を読み書きしている |
| T2 | 効いていない patch を消す。`DataManager` などを定義元で差し替えても、browser は名前を取り込み済みなので効かない。あわせて、出力先 `/tmp` を `tmp_path` にし、本物の後片付けスレッドが `/tmp` を走査しないようにする |
| T3 | 再試行の待ち時間を 0 にする fixture を作り、約 8 秒かかっている待ちをなくす |
| D2 | 効いていない patch と、もう無い分岐を確かめているテストを直す（`test_coverage_gap.py`、`test_gui_smoke.py`） |
| T8 | 時間待ち（`sleep`）でタイミングを合わせているテストを、Event での同期に変える。通る行が実行ごとに変わり、100% の判定が揺れる原因になる |
| C1 | `.coveragerc` が全体で除外している `except OSError`、`if sys.platform`、`except KeyboardInterrupt`、`except ImportError` をやめる。外すと未カバーは 12 行なので、テストを足す。本当に OS に依存する箇所だけ個別に `pragma: no cover` を付ける |
| C2 | 実行される行に付いた `pragma: no cover` を外す（core 2、types 1、cli 1、manifest 10、runner 3、help_markdown 1）。足りない分岐のテストを足す |

## 3. 第 2 段階: 中核と CLI（core、cli、config、cache、text、types）

| # | 内容 |
|---|---|
| R10 | 使われていないコードを消す（`_fetch_all_async`、`_fetch_by_genre_async`、`_display_width`、`_char_width`、core の古い docstring） |
| R2 | `http_get_json_async` を整理する。3 回出てくる待ち時間の計算式を `_backoff_delay()` に、`Retry-After` の解析を `_parse_retry_after()` に切り出し、タイムアウト 60 を定数にする |
| R9 | エピソード取得を整理する。エラー文言の分類を `_describe_ytdlp_error()` に切り出し、待ち時間の計算を R2 と共通にする。再試行の間隔は変えない |
| R1 | `_fetch_all_with_status_async`（80 行）を、HTTP の部分と、純粋関数 `_collect_programs()` に分ける。`programs.index` による O(n²) の検索をなくし、ジャンルを統合する経路をテストする。捕まえる例外の範囲は変えない |
| R7 | cache の読み込みの重複を `_load_dataclass_list()` にまとめる。設定の後片付け `clear_ui_settings` を config へ移す |
| R4 | GUI が呼んでいる設定の私的関数（`_load_ui_settings` など）を、公開 API（`load_ui_settings`、`save_ui_settings` など）にする。`UiSettings` 型を作り、文字サイズの既定値を int にする。ファイル形式は変えない |
| R11 | キャッシュと設定の置き場所を決める処理の重複をまとめる |
| R5 | CLI の終了処理を整理する。関数の途中の `sys.exit` をやめ、終了コードを戻り値で返す（終了コード自体は変えない）。型注釈を付けて mypy の検査対象にする |
| R12 | CLI の小さな整理（集計の文言の重複、番号入力の解析を純粋関数に切り出す、downloads の私的関数への依存をなくす） |

## 4. 第 3 段階: ダウンロード（downloads/）

| # | 内容 |
|---|---|
| D4 | 拡張子・退避ファイルの接尾辞・`.downloaded.json` の名前を、filesystem.py の定数にまとめる |
| D5 | 不要な遅延 import（「循環回避」と書かれているが循環しない）をやめ、依存の向きを `filesystem ← {manifest, cleanup, runner}` にそろえる |
| D3, D12 | マニフェストの記録パスの判定と、保存後にキャッシュを消す処理の重複をまとめる |
| D6 | `_yt_dlp_command` の冗長な引数 `no_playlist` をやめ、CLI 向けに公開名の関数を用意する。生成するコマンドは変えない |
| D7, D8 | タイトルの表記ゆれを作る処理の重複をまとめ、エピソードごとに 1 回だけ作る。保存済み判定で、エピソード数 × ファイル数回 stat していたのを、フォルダごとに 1 回にする。例外を握りつぶしている 2 か所は debug ログを出す |
| D9 | `run_yt_dlp_subprocess`（約 110 行）を分ける。停止処理の重複をまとめ、マジックナンバーを定数にする。キャンセルの動作は変えない |
| D11, D13 | cleanup の重複をまとめる。ファイル走査のキャッシュがロックを持ったまま走査している点を直す |
| D10 | `__init__` が非公開名を 25 個再エクスポートしているのを、本番で使う名前の公開 API に絞る（`episode_key` など）。テストはサブモジュールから直接 import する |

## 5. 第 4 段階: GUI（gui/）

| # | 内容 |
|---|---|
| G12 | 使われていないメソッドと属性を消す（`_downloaded_cell_text`、`_clear_episode_filter` など十数個） |
| G13 | after の遅延値などのマジックナンバーを定数にする。`except Exception: pass` は debug ログを出す |
| G1 | mixin の型検査を効かせる。いまは `self: GuiBrowserProtocol` の宣言が効いておらず、検査を外すと 190 件のエラーが出る。Protocol を実装に合わせ、pyproject の mypy の例外設定を外す |
| G3 | 番組とエピソードの絞り込み・並べ替えを純粋関数（`gui/list_queries.py`）に移してテストする。番組の同一性の判定 3 通りを 1 つにする |
| G4, G5 | ダウンロード開始処理の重複（3 か所）と、保存済みファイルの操作の重複（6 か所）をまとめる |
| G2 | ヘルプ画面を `HelpDialog`（`gui/help_dialog.py`）に切り出す。browser.py が約 230 行減る |
| G6 | ツールチップ（`Tooltip`）と選択セル（`CellSelection`）を部品にし、mixin 間の暗黙の依存と hasattr のガードをなくす |
| G7 | 保存済みエピソードの非同期判定を `SavedKeysTracker` にまとめる |
| G9 | テーマと文字サイズの状態（4 か所に分かれている）を `UiSettingsModel` にまとめる |
| G10 | キー操作（`KeyRouter`）と一覧の取得を browser.py から分ける。名前と中身が合っていない `download_panel.py` の名前を変える |
| G8 | ビューが browser の私的メソッドを呼んでいる形（60 か所以上）を、公開名の callback を入れた dataclass を渡す形に変える |
| G11 | browser の 23 個のウィジェット別名と hasattr のガードを、生成順の整理で減らす |

## 6. 第 5 段階: テストの整理

| # | 内容 |
|---|---|
| T5 | テストデータを作る関数を `tests/factories.py` にまとめる（いまは `_episode` が 7 ファイル、`_program` 系が 6 ファイルで別々に定義されている） |
| T4 | GUI テストの準備（Tk の起動、差し替え、browser の生成）を `tests/gui/conftest.py` にまとめる。Tk が使えないときの扱いを、空振りで通すのではなく skip にそろえる |
| T9 | `is not None` や型だけを確かめているテスト、アサーションの無いテスト、重複したテストを直す |
| T12 | 不要な `tests/_support.py` の sys.path の調整をやめる |
| T6 | テストファイルを、検査対象ごとの名前に並べ替える（`test_coverage_gap*.py`、`test_cli_l6.py` など、指摘の回の名前で分かれているものをなくす）。移すときに pytest 形式にする |
| T7 | GUI のテストを `tests/gui/` に集め、CI の「Non-GUI Coverage」を、ファイルを列挙する形から `--ignore=tests/gui` に変える |

実施時に計画から変えた点:

- T6: 丸ごと移しただけのファイルと、別のファイルへ移しただけのメソッドは、`unittest.TestCase` のまま残した（約 500 件を書き換える差分を避けるため）。pytest 形式にしたのは、書き直したテスト（旧 `test_gui_smoke.py` の残すテスト、`test_types.py` など）だけ
- T6: 配置は対象のモジュールに合わせて調整した。ブラウザ全体のテストは `tests/gui/test_browser_*.py`（programs・episodes・fetching・downloads・settings・lifecycle・keyboard・state・saved_state・consistency）に分け、`help_markdown`・`shortcuts`・`data_manager`・`operations`（一覧の操作の安全性）は別のファイルにした
- T4: `wait_until` と `BrowserTestCase` は、TestCase からも使えるよう `tests/gui/helpers.py` に置いた。`tests/gui/conftest.py` のフィクスチャ（`tk_root`・`gui_patches`・`make_browser`）も、この関数を使う
- T5: `tests/factories.py` には、3 ファイルで同じだった保存系の番組と回（`DOWNLOAD_PROGRAM`・`DOWNLOAD_EPISODE`）、マニフェストとシンボリックリンクの準備（`write_download_manifest`・`make_symlinked_output_dir`）も置いた。`tests/gui/test_list_queries.py` の `_program`・`_episode` は、表示用の値を空にして代わりの値を確かめる専用の作り方なので残した
- T12: uv が `src/` を編集可能な形で入れるため、`pythonpath = ["src"]` は足さなかった

## 7. 今回は手を付けないもの（動作が変わる、または方針の判断が要る）

- `save_program_cache` がキャッシュ保存時に表示日付を作り直し、`started_at` を捨てている。キャッシュから読むと、表示日付が新しく取得したときとずれるおそれがある（不具合の候補）
- `_episode_output_candidates` の並べ替えが UTC の日付で始まるファイル名を優先する。JST の 0〜9 時に放送された回では、新しい形式のファイル名が優先されない（不具合の候補）
- エピソード取得の再試行の間隔が、CLI（1.0 秒）と GUI（0.5 秒）で違う
- 捕まえる例外を狭めること（ジャンル別取得の `except Exception`、CLI が GUI 起動失敗として `RuntimeError` をすべて捕まえていること）
- ログの f-string を % 形式に変えること（いまのプロジェクトの慣例は f-string）
- `core.py` をパッケージに分けること（第 2 段階の後は約 400 行になるので不要と判断した）
