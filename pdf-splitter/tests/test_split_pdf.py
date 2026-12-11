import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from pypdf import PdfReader, PdfWriter

# Add scripts directory to path to import split_pdf and pdf_utils
sys.path.append(str(Path(__file__).parent.parent / "scripts"))

import pdf_utils
import split_pdf


def write_pdf(path: Path, pages: int) -> None:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=72, height=72)
    writer.write(path)


def test_get_file_size_mb():
    with patch("os.path.getsize") as mock_getsize:
        mock_getsize.return_value = 1024 * 1024 * 5  # 5 MB
        assert pdf_utils.get_file_size_mb("dummy.pdf") == 5.0
        mock_getsize.assert_called_once_with("dummy.pdf")

def test_get_page_count():
    with patch("pdf_utils.PdfReader") as mock_pdf_reader:
        mock_reader_instance = MagicMock()
        mock_reader_instance.pages = [MagicMock()] * 15
        mock_pdf_reader.return_value = mock_reader_instance
        
        assert pdf_utils.get_page_count("dummy.pdf") == 15
        mock_pdf_reader.assert_called_once_with("dummy.pdf")

def test_get_page_count_exception():
    with patch("pdf_utils.PdfReader", side_effect=Exception("Read error")):
        assert pdf_utils.get_page_count("dummy.pdf") == 0

def test_split_pdf_under_20mb(tmp_path):
    pdf_path = tmp_path / "dummy.pdf"
    output_dir = tmp_path / "out"
    write_pdf(pdf_path, 10)

    result = split_pdf.split_pdf(str(pdf_path), str(output_dir), pdf_path.name)

    assert result == [str(output_dir / pdf_path.name)]
    assert (output_dir / pdf_path.name).read_bytes() == pdf_path.read_bytes()

def test_split_pdf_over_20mb(tmp_path):
    pdf_path = tmp_path / "large.pdf"
    output_dir = tmp_path / "out"
    write_pdf(pdf_path, 15)

    def size(path):
        return 50.0 if Path(path) == pdf_path else 15.0

    with patch("split_pdf.pdf_utils.get_file_size_mb", side_effect=size):
        result = split_pdf.split_pdf(str(pdf_path), str(output_dir), pdf_path.name)

    assert [Path(path).name for path in result] == ["large_part1.pdf", "large_part2.pdf", "large_part3.pdf"]
    assert [len(PdfReader(path).pages) for path in result] == [5, 5, 5]
def test_split_pdf_zero_pages(tmp_path):
    with patch("split_pdf.pdf_utils.get_file_size_mb", return_value=10.0), \
         patch("split_pdf.pdf_utils.get_page_count", return_value=0):
        
        result = split_pdf.split_pdf("dummy.pdf", str(tmp_path / "out"), "dummy.pdf")
        assert result == []


def test_split_pdf_single_oversized_page_fails(tmp_path):
    pdf_path = tmp_path / "dense.pdf"
    output_dir = tmp_path / "out"
    write_pdf(pdf_path, 2)

    def size(path):
        return 50.0 if Path(path) == pdf_path else 25.0

    with patch("split_pdf.pdf_utils.get_file_size_mb", side_effect=size):
        result = split_pdf.split_pdf(str(pdf_path), str(output_dir), pdf_path.name)
    assert result == []
    assert list(output_dir.glob("*.pdf")) == []


def test_split_pdf_resplits_uneven_parts(tmp_path):
    pdf_path = tmp_path / "uneven.pdf"
    output_dir = tmp_path / "out"
    write_pdf(pdf_path, 10)

    def size(path):
        name = Path(path).name
        return 30.0 if Path(path) == pdf_path or name == "p1-5.pdf" else 10.0

    with patch("split_pdf.pdf_utils.get_file_size_mb", side_effect=size):
        result = split_pdf.split_pdf(str(pdf_path), str(output_dir), pdf_path.name)
    assert [len(PdfReader(path).pages) for path in result] == [2, 3, 5]


def test_split_pdf_removes_obsolete_parts(tmp_path):
    pdf_path = tmp_path / "book.pdf"
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    write_pdf(pdf_path, 2)
    (output_dir / "book_part1.pdf").write_bytes(b"old")
    (output_dir / "other.pdf").write_bytes(b"keep")

    split_pdf.split_pdf(str(pdf_path), str(output_dir), pdf_path.name)
    assert not (output_dir / "book_part1.pdf").exists()
    assert (output_dir / "other.pdf").read_bytes() == b"keep"


def test_process_folder_cleans_up_temp_on_error(tmp_path):
    pdf_file = tmp_path / "book.pdf"
    pdf_file.write_bytes(b"%PDF")

    def fake_run_ocr(in_pdf, out_pdf, **kwargs):
        out_pdf.write_bytes(b"%PDF")
        return True

    with patch("split_pdf.pdf_utils.ensure_ocr_engine_available", return_value=True), \
         patch("split_pdf.pdf_utils.run_ocr", side_effect=fake_run_ocr), \
         patch("split_pdf.split_pdf", side_effect=RuntimeError("boom")):
        try:
            split_pdf.process_folder(str(tmp_path))
        except RuntimeError:
            pass

    assert not (tmp_path / "split_output" / "book_ocr_temp.pdf").exists()


def test_process_folder_exits_nonzero_on_partial_failure(tmp_path):
    (tmp_path / "book.pdf").write_bytes(b"%PDF")
    with patch("split_pdf.pdf_utils.ensure_ocr_engine_available", return_value=True), \
         patch("split_pdf.pdf_utils.run_ocr", return_value=False), \
         pytest.raises(SystemExit) as exc:
        split_pdf.process_folder(tmp_path)
    assert exc.value.code == 1
