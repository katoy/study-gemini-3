# /// script
# requires-python = ">=3.12"
# dependencies = ["pypdf==6.4.0"]
# ///
"""PDF の画像だけのページを NDLOCR-Lite で OCR し、文字を検索できる <元の名前>_ocr.pdf を作る。"""

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject

BYTES_PER_MB = 1_000_000
# qpdf は警告だけのとき 3 を返す。出力自体は正常に作られる。
QPDF_OK_CODES = (0, 3)
# 文字がこれより少ないページは、画像だけのページとみなす。
MIN_TEXT_CHARS = 10
NDLOCR_DIR_ENV = "NDLOCR_LITE_DIR"
# NDLOCR-Lite が固定している依存ライブラリに合わせる。
NDLOCR_PYTHON = "3.12"
# 見た目の比較に使う解像度
COMPARE_DPI = 36


class OcrError(Exception):
    """OCR の条件、または結果に問題がある。"""


def run(*args: str | Path) -> str:
    """コマンドを実行して標準出力を返す。

    Raises:
        OcrError: コマンドが失敗した場合。
    """
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, check=False)
    ok_codes = QPDF_OK_CODES if args[0] == "qpdf" else (0,)
    if result.returncode not in ok_codes:
        raise OcrError(f"{args[0]} が失敗しました: {result.stderr.strip()}")
    return result.stdout


def page_texts(pdf: Path) -> list[str]:
    """各ページの文字を、空白を除いて返す。"""
    return ["".join(text.split()) for text in run("pdftotext", pdf, "-").split("\f")[:-1]]


def pages_without_text(pdf: Path) -> list[int]:
    """文字がほとんどないページの番号 (1 始まり) を返す。"""
    return [number for number, text in enumerate(page_texts(pdf), start=1) if len(text) < MIN_TEXT_CHARS]


def find_ndlocr() -> Path:
    """NDLOCR-Lite の clone 先を返す。

    Raises:
        OcrError: 環境変数が未設定か、その場所に NDLOCR-Lite がない場合。
    """
    value = os.environ.get(NDLOCR_DIR_ENV)
    if not value or not (Path(value) / "src/ocr.py").is_file():
        raise OcrError(f"環境変数 {NDLOCR_DIR_ENV} に NDLOCR-Lite の場所を指定してください (今の値: {value})")
    return Path(value)


def run_ndlocr(ndlocr: Path, src: Path, dest: Path, work: Path) -> None:
    """src の全ページを OCR し、文字の層を加えた PDF を dest に書き出す。"""
    work.mkdir()
    command = ["uv", "run", "-q", "--no-project", "--python", NDLOCR_PYTHON]
    command += ["--with-requirements", str(ndlocr / "requirements.txt"), "python", str(ndlocr / "src/ocr.py")]
    run(*command, "--sourcepdf", src, "--pdf-output", dest, "--output", work, "--json-only")
    if not dest.exists():
        raise OcrError("NDLOCR-Lite が PDF を作りませんでした")


def add_text_layer(src: Path, ocr_pdf: Path, pages: list[int], dest: Path) -> None:
    """src の指定ページの中身を、ocr_pdf のページの中身に差し替えて dest に書き出す。

    ページの実体は src のものを使うので、しおり、題名、リンクは残る。
    """
    writer = PdfWriter(clone_from=src)
    for number, done in zip(pages, PdfReader(ocr_pdf).pages, strict=True):
        for key in ("/Contents", "/Resources"):
            # done[key] は参照先の実体を返す。実体を直に埋め込むと壊れるので、参照のまま複製する。
            writer.pages[number - 1][NameObject(key)] = done.raw_get(key).clone(writer)
    raw = dest.with_suffix(".raw.pdf")
    writer.write(raw)
    # 差し替え前の画像を取り除き、画質を落とさずに圧縮し直す。
    run("qpdf", "--recompress-flate", "--compression-level=9", "--object-streams=generate", raw, dest)


def verify(src: Path, dest: Path, ocr_pages: list[int], work: Path) -> None:
    """dest の破損、元からある文字、全ページの見た目を src と比べる。

    Raises:
        OcrError: 問題が見つかった場合。
    """
    run("qpdf", "--check", dest)
    before, after = page_texts(src), page_texts(dest)
    if len(before) != len(after):
        raise OcrError(f"ページ数が変わりました: {len(before)} → {len(after)}")
    for number, (old, new) in enumerate(zip(before, after, strict=True), start=1):
        if number not in ocr_pages and old != new:
            raise OcrError(f"{number} ページに元からある文字が変わりました")
    images = []
    for name, pdf in (("before", src), ("after", dest)):
        (work / name).mkdir()
        run("pdftoppm", "-r", str(COMPARE_DPI), "-gray", pdf, work / name / "p")
        images.append(sorted((work / name).iterdir()))
    for number, (old_image, new_image) in enumerate(zip(*images, strict=True), start=1):
        if old_image.read_bytes() != new_image.read_bytes():
            raise OcrError(f"{number} ページの見た目が変わりました")


def main(argv: list[str] | None = None) -> int:
    """コマンドラインから OCR を実行し、終了コードを返す。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="OCR する PDF (変更しない)")
    src: Path = parser.parse_args(argv).pdf
    dest = src.with_name(f"{src.stem}_ocr.pdf")

    try:
        pages = pages_without_text(src)
        if not pages:
            print("全ページに文字があるので、OCR は不要です")
            return 0
        if dest.exists():
            raise OcrError(f"出力先が既にあります: {dest}")
        ndlocr = find_ndlocr()
        print(f"OCR するページ: {len(pages)} / 全 {len(page_texts(src))} ページ", flush=True)
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            run("qpdf", src, "--pages", ".", ",".join(map(str, pages)), "--", work / "scan.pdf")
            run_ndlocr(ndlocr, work / "scan.pdf", work / "scan_ocr.pdf", work / "ndlocr")
            add_text_layer(src, work / "scan_ocr.pdf", pages, work / "result.pdf")
            verify(src, work / "result.pdf", pages, work)
            # 検証を通るまで、出力先には何も書かない。
            shutil.move(work / "result.pdf", dest)
    except OcrError as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 1
    print(f"検証済み (破損なし、元からある文字と全ページの見た目は同じ): {dest}")
    print(f"サイズ: {src.stat().st_size / BYTES_PER_MB:.1f} MB → {dest.stat().st_size / BYTES_PER_MB:.1f} MB")
    print(f"文字が取れなかったページ: {', '.join(map(str, pages_without_text(dest))) or 'なし'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
