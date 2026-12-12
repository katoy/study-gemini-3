---
name: pdf-ocr
description: Use when a scanned or image-only PDF (Kindle のキャプチャ、自炊した本、スキャン文書など) needs a text layer so its text can be searched, copied or extracted, or when pdftotext returns nothing for a PDF. 「PDF を OCR して」「検索できる PDF にして」「PDF の文字をコピーできるようにして」
---

# PDF を OCR して検索できるようにする

NDLOCR-Lite で、ページの見た目を変えずに文字の層を加える。元の PDF は残し、同じフォルダに `<元の名前>_ocr.pdf` を作る。

必要なツール: [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite)、`uv`、`qpdf`、`pdftotext` / `pdftoppm`（poppler）。NDLOCR-Lite の場所は、環境変数 `NDLOCR_LITE_DIR` で指定する。

## 手順

作業用のファイルはスクラッチパッドに置く。

1. **文字の有無を調べる。** 文字が 10 字未満のページを一覧にする。

   ```bash
   pdftotext in.pdf - | awk 'BEGIN{RS="\f"} {gsub(/[ \t\n]/,""); if (length()<10) printf "%s ", NR} END{print "/ 全", NR}'
   ```

   - 該当するページがなければ OCR は不要なので、そう伝えて終わる。
   - 一部のページだけなら、「文字のあるページが混じる PDF」の手順で OCR する。
2. **しおりを調べる。** 全ページを OCR すると、しおりと題名は消える。`qpdf --json --json-key=outlines in.pdf` でしおりが見つかったら、消えてよいかをユーザーに確認する。
3. **OCR する。** 既存の出力ファイルは警告なしで上書きされる。先に `ls in_ocr.pdf` で出力先を確かめ、同じ名前のファイルがあればユーザーに確認する。`work` は空の作業用フォルダ。

   ```bash
   mkdir work
   uv run -q --no-project --python 3.12 --with-requirements "$NDLOCR_LITE_DIR/requirements.txt" \
     python "$NDLOCR_LITE_DIR/src/ocr.py" --sourcepdf in.pdf --pdf-output in_ocr.pdf --output work --json-only
   ```

   日本語の横書きと縦書きは自動で見分けるので、言語の指定はいらない。目安は 100 ページで約 1 分。100 ページを超える本はバックグラウンドで実行する。
4. **検証する。** 手順 1 のコマンドを `in_ocr.pdf` に実行して文字が取れなかったページを調べ、次のコマンドで破損、ページ数、見た目を確かめる。サイズの上限があれば、それも確かめる。

   ```bash
   qpdf --check in_ocr.pdf && qpdf --show-npages in.pdf && qpdf --show-npages in_ocr.pdf
   mkdir a b && pdftoppm -r 36 -gray in.pdf a/p && pdftoppm -r 36 -gray in_ocr.pdf b/p && diff -rq a b && echo 見た目は同じ
   ```

5. **認識の質を確かめる。** 本文のページを 2〜3 枚、`pdftoppm -f 12 -l 13 -r 80 -png in.pdf page` で画像にして Read で開き、`pdftotext -f 12 -l 13 in_ocr.pdf -` の結果と読み比べる。その本でよく出る語（書名、製品名、人名）がどう認識されたかも調べる。
6. **報告する。** 出力先、ページ数、サイズの変化、文字が取れなかったページ、実際に見つけた誤認識の例を伝える。誤認識された語は検索しても見つからないことも伝える。

## 文字のあるページが混じる PDF

そのまま OCR すると、文字のあるページの文字が二重になる。文字のないページだけを抜き出して OCR し、元の位置に戻す。元の文字としおりは残る。

```bash
# 全 11 ページのうち、3〜5 ページに文字がない例
qpdf in.pdf --pages . 3-5 -- scan.pdf
# 手順 3 のコマンドで scan.pdf を scan_ocr.pdf にする
qpdf in.pdf --pages . 1-2 scan_ocr.pdf 1-3 . 6-z -- in_ocr.pdf
```

## 認識の質

OCR の結果には誤りが残る。96 ppi の Kindle のキャプチャを 1 ページずつ測ると、本文の文字の誤りは日本語の横書きで 3.7%、縦書きで 0.3% だった。

- 「AI」はほとんど「Al」（小文字のエル）になる。検索するときは両方を試す
- 英単語の間の空白が抜けることがある（「ClaudeCode」）
- 図の中の文字は、丸ごと抜けることがある。本文でも、行の一部が抜けることがある
- 英語だけの本は、日本語の本より誤りが多い
- 装飾した見出しや、目次の点線は崩れやすい。章の分割には `pdf-chapter-splitter` を使い、目次は画像で読む

## うまくいかないとき

| 症状 | 対処 |
|---|---|
| `File not found: /requirements.txt` | `NDLOCR_LITE_DIR` が未設定。clone 先を `ls ~/tools/ndlocr-lite` などで探し、なければ入れ方を案内する: `git clone --depth 1 --branch 1.3.1 https://github.com/ndl-lab/ndlocr-lite.git ~/tools/ndlocr-lite` |
| 文字の層が加わってサイズの上限を超えた | `qpdf --recompress-flate --compression-level=9 --object-streams=generate in_ocr.pdf small.pdf` で画質を落とさずに圧縮し直し、手順 4 で確かめる。それでも超えるなら分割する |
| 誤りが多い | `pdfimages -list in.pdf` で解像度（ppi）を調べる。低ければ、高い解像度で取り込み直すのが最も効く |
