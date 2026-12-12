---
name: pdf-chapter-splitter
description: Use when a PDF of a book (Kindle スキャン、OCR 済み PDF など) with a printed table of contents must be split into one file per chapter, or when chapter files exceed an upload size limit (20 MB など). 「目次を認識して章ごとに分割して」「章単位で PDF を分けて」「20MB を超える章は区切りの良い箇所でさらに分割して」
---

# PDF を目次の章単位で分割する

目次は**画像で読み**、章の扉ページも**画像で照合**してから分割する。OCR テキストは目次の場所を探すためだけに使う（章番号やページ番号の誤認識が多いため）。

**使わない場合:** 目次がなくページ数で等分するだけなら `pdf-splitter` スキル。テキスト層がなく OCR から必要なら、先に OCR する。

必要なツール: `qpdf`、`pdftotext` / `pdftoppm`（poppler）。一覧画像には ImageMagick の `montage`。

## 手順

作業用の画像と `plan.json` はスクラッチパッドに置く。

1. **目次を探す。** `qpdf --json --json-key=outlines in.pdf` でしおりを確認し、`pdftotext -f 1 -l 20 -layout in.pdf -` で目次のページを特定する。
2. **目次を画像で読む。** `pdftoppm -f 8 -l 10 -r 110 -png in.pdf toc` の出力を Read で開き、章名、章の開始ページ、章内の節の開始ページを書き出す。100 MB を超える PDF は Read で直接開けない。
3. **ページのずれを確認する。** 各章の開始ページとその直前、および巻末を 36 dpi で画像化し、1 枚にまとめて見る。

   ```bash
   for p in 10 11 54 55; do pdftoppm -f $p -l $p -r 36 -png in.pdf chk/c; done
   montage -font /System/Library/Fonts/Supplemental/Arial.ttf -label '%f' chk/c-*.png -tile 7x -geometry +4+4 montage.png
   ```

   扉が目次のページ番号と違う位置にあれば、その差を足した **PDF の物理ページ**を使う。差は途中で変わることがあるので、全章を確認する。
4. **`plan.json` を書く。** 終了ページは次の章の開始ページから決まるので書かない。

   ```json
   {"chapters": [
     {"name": "前付", "start": 1},
     {"name": "1日目 Claude Codeを知る・準備する", "start": 11, "sections": [32, 49]},
     {"name": "2日目 はじめてのアプリを作る", "start": 55, "sections": [77, 93]},
     {"name": "あとがき・索引", "start": 354}
   ]}
   ```

   - `name`: 目次の表記どおり（「1日目」「第1章」も含める）
   - `sections`: 章の途中で切ってよいページ。直前のページで前の節が終わり、そのページの先頭から次の節が始まることを、手順 3 と同じ方法で確認する
   - 前付と巻末も項目にする。最初の項目は必ず `start: 1`
5. **分割する。** サイズ上限の指定があるときだけ `--limit-mb` を付ける。

   ```bash
   python3 <このスキルのフォルダ>/scripts/split_by_plan.py in.pdf plan.json chapters/ --limit-mb 20
   ```

   出力名は `{章の名前}_{開始ページ}_{終了ページ}.pdf`。上限を超える章だけを、最少の個数で、最大のファイルが最も小さくなる節の境界で分ける。書き出した全ファイルの破損、ページ数、テキストの一致、上限も検証する。

   **分割済みのフォルダを分割し直すとき**（章ファイルが上限を超えていた、上限を下げたいなど）は、入力を章ファイルではなく**元の本の PDF** にし、同じ出力先に `--resplit` を付けて実行する。

   ```bash
   python3 <このスキルのフォルダ>/scripts/split_by_plan.py in.pdf plan.json chapters/ --limit-mb 20 --resplit
   ```

   新しいファイルがすべて検証を通ると、分割前の章ファイルは自動で削除される（ユーザーへの確認は不要）。分け方が変わらない章と元の本の PDF は残る。`plan.json` がなければ作り直し、`name` と `start` は既存のファイル名に合わせる。
6. **報告する。** ファイルの一覧（ページ範囲、サイズ）、削除した分割前のファイル、前付と巻末の扱い、上限に近いファイルを伝える。

## サイズの単位

1 MB = 1,000,000 バイトで数える。Finder と同じで、1 MiB = 1,048,576 バイトで数えるサービスの上限も満たせる。`ls -lh` は MiB 表示なので、19.8M と出ても実際は 20.7 MB のことがある。

## うまくいかないとき

| 症状 | 対処 |
|---|---|
| `節の境界だけでは上限以下にできません` | 表示された範囲の中から項（2-1、2-2 など）の開始ページを選び、`sections` に追加する |
| `出力先が空ではありません` | 同じ本の分割し直しなら `--resplit` を付ける。それ以外は別の出力先を指定する。分割前の章ファイル以外の削除や上書きは、ユーザーに確認してから行う |
| `残した (元の PDF の … と一致しない)` | 別の本のファイルか、元の PDF が変わっている。削除せず、ユーザーに伝える |
| テキストが `不一致` | その範囲を画像で確認する。原因が分かるまで完了と報告しない |
