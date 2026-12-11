# PDF Splitter コード全体レビュー（2026-12-12）

対象: `pdf-splitter/` の追跡対象コード、テスト、起動スクリプト、エージェント設定、README。基準コミット: `6d5aa0c`。OCR の実行経路、章境界の推定、サイズ制限、再実行時の挙動、ベンチマーク集計を確認した。`data/` の PDF と OCR モデルを使う長時間の結合実行は行っていない。

## 対応状況（2026-12-12）

下記の9件に対処した。OCR は一時ファイルを検証してから置き換え、入力内容・エンジン・言語・出力内容でキャッシュを照合する。両分割経路とも実際の出力サイズで再分割し、1ページでも上限超過なら失敗を通知する。目次ページをキーワード検出とオフセット探索から除外し、オフセットには過半数の票を要求する。再実行時は前回レポートにある不要な章 PDF を削除し、フォルダ処理の部分失敗は終了コード1にする。サイズ引数を事前検証し、ベンチマークの正解章ページはサンプルセット別のデータに移した。

修正後の検証: `pytest tests/ -q` は **53 passed**、Ruff は **All checks passed**。外部 OCR エンジンを動かす長時間の結合実行は未実施。

## 検証結果

- `uv run --python 3.15 --with pytest --with pypdf pytest tests/ -q`: **37 passed**。
- `uv run ruff check scripts bench tests --output-format concise`: **All checks passed**。
- `uv run bench/compare.py` と縦書きセット（`--samples bench/samples_vert --results bench/results_vert`）は実行できた。
- OCR 失敗後の不完全な出力の再利用、目次ページの誤検出、オフセットの少数票採用は、外部 OCR を使わない小さな再現ケースで確認した。

## 指摘事項（優先度順）

### P1-1. OCR 失敗後の不完全な PDF が次回は成功扱いになる

場所: [`scripts/pdf_utils.py`](../scripts/pdf_utils.py#L80) 80–109 行。影響経路: [`pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L562) と [`split_pdf.py`](../scripts/split_pdf.py#L138) の両方。

`subprocess.run` が出力ファイルを一部作成してから失敗・タイムアウトした場合、そのファイルを削除しない。一方、次回の `run_ocr` は存在だけで `True` を返す。再現では初回が `False`、次回が `True` となり、キャッシュされた内容は `b'partial'` だった。後続の PDF 読み込みが失敗するか、不完全な成果物を処理する。

対処: 一時パスに OCR 出力を作り、成功後に PDF として読み取れることを確認して最終パスへ移動する。例外時は一時ファイルを消す。既存キャッシュも読み取り可能性を確認する。

### P1-2. 「20 MB 以下」のサイズ上限を保証できない

場所: [`scripts/split_pdf.py`](../scripts/split_pdf.py#L37) 37–83 行、[`scripts/pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L323) 323–324 行と [494–529 行](../scripts/pdf_chapter_pipeline.py#L494)。仕様: [`README.md`](../README.md#L28) 28–29 行、[`skills/pdf-splitter/SKILL.md`](../skills/pdf-splitter/SKILL.md#L2) 2–8 行。

単純分割と均等フォールバックは元 PDF の総容量からページ数を均等に割るだけで、出力容量を上限と照合しない。ページごとの容量が偏る PDF では 20 MB を超えたまま成功する。既存の [`test_split_pdf.py`](../tests/test_split_pdf.py#L101) 101–119 行も、50 MB・2 ページから **25 MB の出力を 2 個**作る想定で成功を検証している。章分割側の再帰分割も `end - start < 2` で 2 ページの時点で止まり、各ページが上限内でも 2 ページ合計の超過を解消しない。深さ 4 の上限でも超過を残し得る。

対処: 書き出した各ファイルの実サイズで再分割し、1 ページ自体が上限超過なら明示的に失敗または未達として報告する。最終出力をすべて検査する。

### P1-3. ページ番号のない目次を「第1章の開始」と誤認する

場所: [`scripts/pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L630) 630–640 行、[435–466 行](../scripts/pdf_chapter_pipeline.py#L435)。

目次は検出できても印字ページ番号がなく `parse_toc_entries` が空の場合、キーワード検出は目次ページを除外せず PDF の先頭から走査する。再現ケースのページ列「目次（第1章・第2章を列挙）→序文→実際の第1章→本文→第2章」では、`toc_page_indices=[0]`、`entries=0`、検出境界は **第1章=1 ページ、第2章=5 ページ**になった。実際の第1章扉（3 ページ）は、同一章の柱として抑制される。章分割が誤る。

対処: キーワード検出へ検出済み目次ページを渡して除外する。目次が見つからなかった場合も、章見出しの反復や本文位置を使って目次行と章扉を区別する。

### P2-1. 章オフセットを少数票や同数票で確定する

場所: [`scripts/pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L162) 162–169 行。

docstring は「過半数合意」とするが、必要票数は `len(chapter_entries) // 2` のため、3 件中 1 件または 4 件中 2 件で採用する。3 件中 1 件だけ一致する再現ではオフセット `4` を返した。同数票では `min(..., key=(-票数, オフセット))` により最小のオフセットが選ばれる。OCR の偶然の見出し一致や目次本文への一致で、すべての章境界をずらし得る。

対処: 成功票数の過半数を必須にし、同数なら推定失敗としてタイトル検索へ回す。目次ページはオフセット探索から除外する。

### P2-2. 再実行後も古い章 PDF が出力フォルダに残る

場所: [`scripts/pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L223) 223–240 行、[649–668 行](../scripts/pdf_chapter_pipeline.py#L649)。

`chapters/` は既存なら再利用し、今回生成した名前だけを書き直す。`--chapters-json` の境界、タイトル、`--max-size-mb` を変えて再実行すると、旧ファイル名の章 PDF が残る。`report.json` の `outputs` と実際のフォルダ内容が食い違い、古い章を現在の成果物と取り違える。

対処: 今回の出力を別の一時ディレクトリに完成させてから置換するか、前回のレポートが列挙した生成物だけを安全に除去する。

### P2-3. フォルダ処理が一部失敗しても終了コード 0 と「処理完了」を返す

場所: [`scripts/split_pdf.py`](../scripts/split_pdf.py#L85) 85–87 行、[132–161 行](../scripts/split_pdf.py#L132)。

`split_pdf` は例外を捕まえて `[]` を返し、OCR 失敗もスキップされる。`process_folder` は失敗件数を持たず、最後に常に「✅ 処理完了」を表示して正常終了する。バッチ実行やエージェントからは対象 PDF の欠落を終了コードで検知できない。

対処: ファイルごとの失敗を集計し、1 件でも失敗したら非ゼロで終了する。成功件数と失敗ファイルを別に表示する。

### P2-4. OCR キャッシュが入力の更新・エンジン変更を反映しない

場所: [`scripts/pdf_utils.py`](../scripts/pdf_utils.py#L80) 80–85 行、[`scripts/pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L557) 557–563 行。

キャッシュ名は PDF の stem のみで、元ファイルの更新時刻・内容、OCR エンジン、Tesseract の `--lang` を区別しない。例えば `--ocr-engine tesseract` へ切り替えても、同じ場所に NDLOCR の出力があれば再利用される。入力 PDF を置き換えた場合も古い本文に基づいて章分割する。`--force-ocr` で手動回避できるが、指定変更だけで再処理されるとは分からない。

対処: 入力識別子と OCR 設定をキャッシュメタデータに保存して照合する。少なくとも入力更新時刻とエンジン・言語の変更で再 OCR する。

### P3-1. `--max-size-mb` のゼロ・負値が検証されない

場所: [`scripts/pdf_chapter_pipeline.py`](../scripts/pdf_chapter_pipeline.py#L535) 535 行、[262 行](../scripts/pdf_chapter_pipeline.py#L262)、[504 行](../scripts/pdf_chapter_pipeline.py#L504)。

`0` は OCR 後にゼロ除算となり、負値では分割数やサイズ判定が不正になる。OCR 開始前に有限の正数を検証し、CLI エラーとして返すのがよい。

### P3-2. 縦書きベンチの章検出指標は比較対象を持たない

場所: [`bench/compare.py`](../bench/compare.py#L35) 35–36 行、[89–100 行](../bench/compare.py#L89)。

正解の章ページが横書きサンプルの `k13_*` に固定されている。`bench/samples_vert` は `k4_*` と `k16_*` なので、縦書き用コマンドの実出力では全エンジンの「章検出」が `-`、「誤検出」が `0` になった。縦書き OCR の章検出精度はこの表から評価できない。

対処: サンプルセットごとに正解章ページをデータファイルで持ち、正解データがないときは誤検出も `-` と表示する。

## テストで追加したいケース

優先順は、(1) OCR が部分ファイルを残して失敗した後の再実行、(2) ページ容量が偏る PDF と 2 ページの超過、(3) ページ番号のない目次からのフォールバック、(4) オフセット 3 件中 1 件一致・同数、(5) 設定変更後の再実行と旧ファイル除去、(6) フォルダ処理の部分失敗時の終了コード。既存テストは成功経路のモックが中心で、出力 PDF の実サイズと再実行時のディレクトリ状態をほぼ検証していない。
