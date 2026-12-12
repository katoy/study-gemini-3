---
name: pdf-ocr
description: Use when a scanned or image-only PDF (Kindle のキャプチャ、自炊した本、スキャン文書など) needs a text layer so its text can be searched, copied or extracted, or when pdftotext returns nothing for a PDF. 「PDF を OCR して」「検索できる PDF にして」「PDF の文字をコピーできるようにして」
---

# PDF を OCR して検索できるようにする

NDLOCR-Lite で、ページの見た目を変えずに文字の層を加える。元の PDF は残し、同じフォルダに `<元の名前>_ocr.pdf` を作る。

必要なツール: [NDLOCR-Lite](https://github.com/ndl-lab/ndlocr-lite)、`uv`、`qpdf`、`pdftotext` / `pdftoppm`（poppler）。NDLOCR-Lite の場所は、環境変数 `NDLOCR_LITE_DIR` で指定する。

## 手順

1. **OCR する。**

   ```bash
   uv run -q <このスキルのフォルダ>/scripts/ocr_pdf.py in.pdf
   ```

   文字のないページだけを OCR する。元からある文字、しおり、題名、リンクは残る。日本語の横書きと縦書きは自動で見分けるので、言語の指定はいらない。破損、ページ数、元からある文字、全ページの見た目を検証し、問題があれば出力を残さずに止まる。

   目安は 100 ページで約 1 分。100 ページを超える本はバックグラウンドで実行する。
2. **認識の質を確かめる。** 本文のページを 2〜3 枚、`pdftoppm -f 12 -l 13 -r 80 -png in.pdf page` でスクラッチパッドに画像として書き出して Read で開き、`pdftotext -f 12 -l 13 in_ocr.pdf -` の結果と読み比べる。その本でよく出る語（書名、製品名、人名）がどう認識されたかも調べる。
3. **報告する。** 出力先、ページ数、サイズの変化、文字が取れなかったページ、実際に見つけた誤認識の例を伝える。誤認識された語は検索しても見つからないことも伝える。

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
| `環境変数 NDLOCR_LITE_DIR に…` | clone 先を `ls ~/tools/ndlocr-lite` などで探し、なければ入れ方を案内する: `git clone --depth 1 --branch 1.3.1 https://github.com/ndl-lab/ndlocr-lite.git ~/tools/ndlocr-lite` |
| `出力先が既にあります` | 上書きや削除は、ユーザーに確認してから行う |
| `見た目が変わりました`、`元からある文字が…` | 元の PDF の該当ページを画像で確かめ、原因をユーザーに伝える |
| 既存の文字が文字化けしている | 文字のあるページは OCR の対象にならない。そのことをユーザーに伝える |
| 誤りが多い | `pdfimages -list in.pdf` で解像度（ppi）を調べる。低ければ、高い解像度で取り込み直すのが最も効く |
