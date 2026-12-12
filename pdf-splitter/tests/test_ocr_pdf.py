"""ocr_pdf.py のテスト。qpdf と poppler は実物を、NDLOCR-Lite は代役を使う。"""

import sys
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

sys.path.insert(0, str(Path(__file__).parent.parent / "skills/pdf-ocr/scripts"))
import ocr_pdf

# 全ページに見えない文字を重ねる NDLOCR-Lite の代役。動作は環境変数 FAKE_MODE で変える。
FAKE_NDLOCR = '''
import argparse, os, subprocess, sys
parser = argparse.ArgumentParser()
for name in ("--sourcepdf", "--pdf-output", "--output"):
    parser.add_argument(name, required=True)
parser.add_argument("--json-only", action="store_true")
args = parser.parse_args()
mode = os.environ.get("FAKE_MODE", "")
if mode == "fail":
    sys.exit("model not found")
if mode == "no-output":
    sys.exit(0)
count = int(subprocess.check_output(["qpdf", "--show-npages", args.sourcepdf]))
objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
kids = []
for number in range(1, count + 1):
    text = "" if mode == "no-text" else f"Recognized text {number}"
    content = f"BT {0 if mode == 'visible' else 3} Tr /F1 24 Tf 72 700 Td ({text}) Tj ET"
    kids.append(f"{len(objects) + 1} 0 R")
    objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects) + 2} 0 R"
                   " /Resources << /Font << /F1 3 0 R >> >> >>")
    objects.append(f"<< /Length {len(content)} >>\\nstream\\n{content}\\nendstream")
objects[1] = f"<< /Type /Pages /Count {count} /Kids [{' '.join(kids)}] >>"
body = "".join(f"{i} 0 obj\\n{o}\\nendobj\\n" for i, o in enumerate(objects, 1))
layer = args.output + "/layer.pdf"
open(layer, "w").write(f"%PDF-1.4\\n{body}trailer\\n<< /Size {len(objects) + 1} /Root 1 0 R >>\\n%%EOF\\n")
code = subprocess.run(["qpdf", args.sourcepdf, "--overlay", layer, "--", args.pdf_output]).returncode
sys.exit(0 if code in (0, 3) else code)
'''


@pytest.fixture(autouse=True)
def ndlocr(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """NDLOCR-Lite の代役を用意し、環境変数で指定する。"""
    folder = tmp_path / "ndlocr-lite"
    (folder / "src").mkdir(parents=True)
    (folder / "requirements.txt").touch()
    (folder / "src/ocr.py").write_text(FAKE_NDLOCR, encoding="utf-8")
    monkeypatch.setenv("NDLOCR_LITE_DIR", str(folder))
    return folder


def make_pdf(path: Path, texts: list[str]) -> Path:
    """ページごとに異なる図形を描いた PDF を作る。文字が空のページは図形だけになる。"""
    writer = PdfWriter()
    font = DictionaryObject(
        {NameObject(k): NameObject(v) for k, v in (("/Type", "/Font"), ("/Subtype", "/Type1"), ("/BaseFont", "/Helvetica"))}
    )
    for number, text in enumerate(texts, start=1):
        page = writer.add_blank_page(612, 792)
        stream = DecodedStreamObject()
        stream.set_data(f"72 72 {number * 40} 200 re f BT /F1 24 Tf 72 600 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        writer.add_outline_item(f"Bookmark {number}", number - 1)
    writer.add_metadata({"/Title": "Sample"})
    writer.write(path)
    return path


def texts_of(pdf: Path) -> list[str]:
    """各ページの文字を返す。"""
    return ocr_pdf.page_texts(pdf)


def test_main_image_only(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """画像だけの PDF の全ページに文字が入り、元の PDF は変わらない。"""
    src = make_pdf(tmp_path / "book.pdf", ["", "", ""])
    before = src.read_bytes()
    assert ocr_pdf.main([str(src)]) == 0
    assert texts_of(tmp_path / "book_ocr.pdf") == [f"Recognizedtext{n}" for n in (1, 2, 3)]
    assert src.read_bytes() == before
    assert "文字が取れなかったページ: なし" in capsys.readouterr().out


def test_main_mixed(tmp_path: Path) -> None:
    """文字のあるページはそのまま残り、しおりの行き先と題名も変わらない。"""
    src = make_pdf(tmp_path / "book.pdf", ["Original text one", "", "Original text three", ""])
    assert ocr_pdf.main([str(src)]) == 0
    dest = tmp_path / "book_ocr.pdf"
    assert texts_of(dest) == ["Originaltextone", "Recognizedtext1", "Originaltextthree", "Recognizedtext2"]
    reader = PdfReader(dest)
    assert [reader.get_destination_page_number(item) for item in reader.outline] == [0, 1, 2, 3]
    assert reader.metadata is not None and reader.metadata.title == "Sample"


def test_main_all_text(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """全ページに文字があれば、何も作らずに終わる。"""
    src = make_pdf(tmp_path / "book.pdf", ["Original text one", "Original text two"])
    assert ocr_pdf.main([str(src)]) == 0
    assert "OCR は不要" in capsys.readouterr().out
    assert not (tmp_path / "book_ocr.pdf").exists()


def test_main_existing_output(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """出力先に同じ名前のファイルがあれば、上書きせずに止まる。"""
    src = make_pdf(tmp_path / "book.pdf", [""])
    (tmp_path / "book_ocr.pdf").write_text("keep", encoding="utf-8")
    assert ocr_pdf.main([str(src)]) == 1
    assert "出力先が既にあります" in capsys.readouterr().err
    assert (tmp_path / "book_ocr.pdf").read_text(encoding="utf-8") == "keep"


def test_main_no_text_found(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    """OCR しても文字が取れなかったページを知らせる。"""
    monkeypatch.setenv("FAKE_MODE", "no-text")
    src = make_pdf(tmp_path / "book.pdf", ["Original text one", "", ""])
    assert ocr_pdf.main([str(src)]) == 0
    assert "文字が取れなかったページ: 2, 3" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("mode", "message"),
    [
        ("visible", "1 ページの見た目が変わりました"),
        ("fail", "model not found"),
        ("no-output", "PDF を作りませんでした"),
    ],
)
def test_main_ocr_problem(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mode: str, message: str
) -> None:
    """OCR の失敗や見た目の変化があれば、出力を残さずに止まる。"""
    monkeypatch.setenv("FAKE_MODE", mode)
    src = make_pdf(tmp_path / "book.pdf", [""])
    assert ocr_pdf.main([str(src)]) == 1
    assert message in capsys.readouterr().err
    assert not (tmp_path / "book_ocr.pdf").exists()


@pytest.mark.parametrize("value", ["", "/nonexistent"])
def test_main_without_ndlocr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], value: str
) -> None:
    """NDLOCR-Lite の場所がわからなければ、設定方法を示して止まる。"""
    monkeypatch.setenv("NDLOCR_LITE_DIR", value)
    assert ocr_pdf.main([str(make_pdf(tmp_path / "book.pdf", [""]))]) == 1
    assert "NDLOCR_LITE_DIR" in capsys.readouterr().err


def test_verify_detects_changes(tmp_path: Path) -> None:
    """ページ数と、元からある文字の変化を見つける。"""
    src = make_pdf(tmp_path / "a.pdf", ["Original text one", ""])
    with pytest.raises(ocr_pdf.OcrError, match="ページ数"):
        ocr_pdf.verify(src, make_pdf(tmp_path / "b.pdf", ["Original text one"]), [2], tmp_path)
    with pytest.raises(ocr_pdf.OcrError, match="1 ページに元からある文字"):
        ocr_pdf.verify(src, make_pdf(tmp_path / "c.pdf", ["Changed text one", ""]), [2], tmp_path)
