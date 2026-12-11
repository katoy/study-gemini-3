from pathlib import Path
import runpy
import sys
from unittest.mock import patch
import pytest
from pypdf import PdfWriter

from split_pdf import main, split_pdf


def _create_sample_pdf(path: Path, num_pages: int = 5) -> None:
    """テスト用の複数ページ PDF を作成する。"""
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=200, height=200)
    with open(path, "wb") as f:
        writer.write(f)


def test_split_pdf_multi_parts(tmp_path: Path) -> None:
    """PDF が指定サイズ以下に複数分割されることを確認。"""
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=6)

    out_dir = tmp_path / "output"

    # 1 ページは収まり、複数ページでは超える上限を指定する
    result_files = split_pdf(str(pdf_path), max_mb=0.0005, output_dir=str(out_dir))

    assert len(result_files) == 6
    for f in result_files:
        assert Path(f).exists()
        assert Path(f).stat().st_size <= int(0.0005 * 1024 * 1024)


def test_split_pdf_rejects_oversized_single_page(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=1)

    with pytest.raises(ValueError, match="上限を超えます"):
        split_pdf(str(pdf_path), max_mb=0.0001, output_dir=str(tmp_path / "out"))

    assert not list((tmp_path / "out").glob("*.pdf"))


def test_split_pdf_preserves_existing_part(tmp_path: Path) -> None:
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=1)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    existing = out_dir / "sample_part01.pdf"
    existing.write_bytes(b"existing PDF")

    with pytest.raises(FileExistsError):
        split_pdf(str(pdf_path), max_mb=1, output_dir=str(out_dir))

    assert existing.read_bytes() == b"existing PDF"


def test_split_pdf_single_part(tmp_path: Path) -> None:
    """PDF が指定サイズに収まるため 1 ファイルのまま出力されることを確認。"""
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=3)

    out_dir = tmp_path / "output"
    # 十分大きな max_mb を指定
    result_files = split_pdf(str(pdf_path), max_mb=50.0, output_dir=str(out_dir))

    assert len(result_files) == 1
    assert Path(result_files[0]).exists()


def test_split_pdf_binary_search_both_branches(tmp_path: Path) -> None:
    """二分探索で size <= max_bytes と size > max_bytes の両方の分岐を通るテスト。"""
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=4)

    # 4ページのサイズを測定
    actual_size = pdf_path.stat().st_size
    # 2ページ分くらいが入るサイズ (MB 換算) を設定
    half_mb = (actual_size * 0.6) / (1024 * 1024)

    out_dir = tmp_path / "output_bs"
    result_files = split_pdf(str(pdf_path), max_mb=half_mb, output_dir=str(out_dir))

    assert len(result_files) >= 2


@pytest.mark.parametrize("bad_max_mb", [0, -1.0, float("nan"), float("inf"), 1e-9])
def test_split_pdf_invalid_max_mb(tmp_path: Path, bad_max_mb: float) -> None:
    """max_mb に不正な値が渡された場合に ValueError が送出されることを確認。"""
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=2)
    out_dir = tmp_path / "output_invalid"

    with pytest.raises(ValueError, match="max_mb"):
        split_pdf(str(pdf_path), max_mb=bad_max_mb, output_dir=str(out_dir))


def test_main_file_not_found(tmp_path: Path) -> None:
    """main: 存在しない入力ファイルを指定した場合に sys.exit(1) で終了することを確認。"""
    non_existent = tmp_path / "not_found.pdf"
    test_args = ["split_pdf.py", str(non_existent)]

    with patch.object(sys, "argv", test_args):
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1


def test_main_success(tmp_path: Path) -> None:
    """main: 正常な引数で実行した場合に split_pdf が実行されることを確認。"""
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=2)
    out_dir = tmp_path / "output_main"

    test_args = [
        "split_pdf.py",
        str(pdf_path),
        "--max-mb",
        "100",
        "--output-dir",
        str(out_dir),
    ]

    with patch.object(sys, "argv", test_args):
        main()

    assert (out_dir / "sample_part01.pdf").exists()


def test_split_pdf_entrypoint(tmp_path: Path) -> None:
    """__main__ 実行ブロックを通すテスト。"""
    pdf_path = tmp_path / "sample.pdf"
    _create_sample_pdf(pdf_path, num_pages=1)
    out_dir = tmp_path / "output_entry"

    test_args = ["split_pdf.py", str(pdf_path), "-o", str(out_dir)]
    with patch.object(sys, "argv", test_args):
        runpy.run_module("split_pdf", run_name="__main__")

    assert (out_dir / "sample_part01.pdf").exists()
