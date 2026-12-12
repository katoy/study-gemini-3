---
name: pdf-ocr
description: Use when a scanned or image-only PDF (Kindle のキャプチャ、自炊した本、スキャン文書など) needs a text layer so its text can be searched, copied or extracted, or when pdftotext returns nothing for a PDF. 「PDF を OCR して」「検索できる PDF にして」「PDF の文字をコピーできるようにして」
---

# PDF を OCR して検索できるようにする

OCRmyPDF で、ページの見た目を変えずに文字の層を加える。元の PDF は残し、同じフォルダに `<元の名前>_ocr.pdf` を作る。

必要なツール: `ocrmypdf`、`qpdf`、`pdftotext` / `pdftoppm`（poppler）、Tesseract の言語データ（`brew install ocrmypdf tesseract-lang`）。`ocrmypdf --version` が asdf などの中継で失敗するときは、`$(brew --prefix)/bin/ocrmypdf` を使う。

## 手順

作業用のファイルはスクラッチパッドに置く。

1. **文字の有無を調べる。** 文字が 10 字未満のページを一覧にする。

   ```bash
   pdftotext in.pdf - | awk 'BEGIN{RS="\f"} {gsub(/[ \t\n]/,""); if (length()<10) printf "%s ", NR} END{print "/ 全", NR}'
   ```

   該当するページがなければ OCR は不要なので、そう伝えて終わる。
2. **言語を決める。** 本文のページを 2〜3 枚、`pdftoppm -f 12 -l 13 -r 80 -png in.pdf page` で画像にして Read で開き、文字の向きを見る。

   | 本文 | `-l` |
   |---|---|
   | 日本語の横書き | `jpn+eng` |
   | 日本語の縦書き | `jpn_vert`（英字や横書きの部分は崩れる） |
   | 英語だけ | `eng` |

3. **OCR する。** OCRmyPDF は既存の出力ファイルを警告なしで上書きする。先に出力先を確かめ、同じ名前のファイルがあればユーザーに確認する。

   ```bash
   ls in_ocr.pdf   # ないことを確かめる
   ocrmypdf --mode skip -l jpn+eng --output-type pdf in.pdf in_ocr.pdf
   ```

   - `--mode skip`: すでに文字があるページはそのまま残す
   - `--output-type pdf`: PDF/A への変換で画像が再圧縮されるのを防ぐ
   - 目安は 100 ページで約 10 秒。数百ページを超える本はバックグラウンドで実行する
4. **検証する。** 手順 1 のコマンドを `in_ocr.pdf` に実行して文字が取れなかったページを調べ、次のコマンドで破損、ページ数、見た目を確かめる。サイズの上限があれば、それも確かめる。

   ```bash
   qpdf --check in_ocr.pdf && qpdf --show-npages in.pdf && qpdf --show-npages in_ocr.pdf
   mkdir a b && pdftoppm -r 36 -gray in.pdf a/p && pdftoppm -r 36 -gray in_ocr.pdf b/p && diff -rq a b && echo 見た目は同じ
   ```

5. **認識の質を確かめる。** 手順 2 で見たページを `pdftotext -f 12 -l 13 in_ocr.pdf -` で取り出し、画像と読み比べる。その本でよく出る語（書名、製品名、人名）がどう認識されたかも調べる。
6. **報告する。** 出力先、ページ数、サイズの変化、文字が取れなかったページ、実際に見つけた誤認識の例を伝える。誤認識された語は検索しても見つからないことも伝える。

## 認識の質

OCR の結果には誤りが残る。96 ppi の Kindle のキャプチャを 1 ページずつ測ると、本文の文字の誤りは横書きで約 1 割、縦書きで約 2 割だった。

- 縦書きでは、ふりがなのある行が丸ごと抜けることがある。手順 5 では、画像の行が全部あるかも確かめる
- 「AI」はほとんど「Al」（小文字のエル）になる。検索するときは両方を試す
- 装飾した見出し、目次の点線、表は崩れやすい。章の分割には `pdf-chapter-splitter` を使い、目次は画像で読む
- `--oversample` は、上の横書きの例では誤りが約 2 倍に増えた。使うなら 5 ページほど切り出して比べてから決める

## うまくいかないとき

| 症状 | 対処 |
|---|---|
| `PriorOcrFoundError`（終了コード 6） | `--mode skip` を付ける |
| 文字の層が加わってサイズの上限を超えた | `qpdf --recompress-flate --compression-level=9 --object-streams=generate in_ocr.pdf small.pdf` で画質を落とさずに圧縮し直し、手順 4 で確かめる。それでも超えるなら分割する |
| 既存の文字が文字化けしている | ユーザーに確認してから `--mode redo` で文字の層を作り直す |
| 言語データがないというエラー | `tesseract --list-langs` で確かめ、`brew install tesseract-lang` を案内する |
| 結果がほとんど読めない | 縦書きに `jpn+eng` を使っていないか確かめる |
| 誤りが多い | `pdfimages -list in.pdf` で解像度（ppi）を調べる。低ければ、高い解像度で取り込み直すのが最も効く |
