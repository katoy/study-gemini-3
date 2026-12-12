import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from pypdf import PdfWriter

sys.path.append(str(Path(__file__).parent.parent / "scripts"))

import pdf_utils


def write_valid_pdf(path: Path) -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=72, height=72)
    writer.write(path)


@pytest.fixture
def ndlocr_dir(tmp_path, monkeypatch):
    """ocr.py を置いたダミーの ndlocr-lite clone 先を作り、環境変数に設定する。"""
    (tmp_path / "ndlocr" / "src").mkdir(parents=True)
    (tmp_path / "ndlocr" / "src" / "ocr.py").write_text("")
    monkeypatch.setenv(pdf_utils.NDLOCR_DIR_ENV, str(tmp_path / "ndlocr"))
    return tmp_path / "ndlocr"


def test_get_ndlocr_dir(ndlocr_dir, monkeypatch):
    assert pdf_utils.get_ndlocr_dir() == ndlocr_dir
    monkeypatch.delenv(pdf_utils.NDLOCR_DIR_ENV)
    assert pdf_utils.get_ndlocr_dir() is None


def test_ensure_ocr_engine_available(ndlocr_dir, monkeypatch):
    with patch("shutil.which", return_value="/usr/bin/uv"):
        assert pdf_utils.ensure_ocr_engine_available("ndlocr") is True
    # uv がない
    with patch("shutil.which", return_value=None):
        assert pdf_utils.ensure_ocr_engine_available("ndlocr") is False
        assert pdf_utils.ensure_ocr_engine_available("tesseract") is False
    with patch("shutil.which", return_value="/usr/bin/x"):
        assert pdf_utils.ensure_ocr_engine_available("tesseract") is True
        # ocr.py がない
        (ndlocr_dir / "src" / "ocr.py").unlink()
        assert pdf_utils.ensure_ocr_engine_available("ndlocr") is False
        # 環境変数が未設定
        monkeypatch.delenv(pdf_utils.NDLOCR_DIR_ENV)
        assert pdf_utils.ensure_ocr_engine_available("ndlocr") is False


def test_build_ocr_command(ndlocr_dir, tmp_path, monkeypatch):
    in_pdf, out_pdf, work = tmp_path / "in.pdf", tmp_path / "out.pdf", tmp_path / "work"
    cmd = pdf_utils.build_ocr_command("ndlocr", in_pdf, out_pdf, "jpn", work)
    assert cmd[:2] == ["uv", "run"]
    assert str(ndlocr_dir / "requirements.txt") in cmd
    assert str(ndlocr_dir / "src" / "ocr.py") in cmd
    assert cmd[cmd.index("--sourcepdf") + 1] == str(in_pdf)
    assert cmd[cmd.index("--pdf-output") + 1] == str(out_pdf)
    assert cmd[cmd.index("--output") + 1] == str(work)

    cmd = pdf_utils.build_ocr_command("tesseract", in_pdf, out_pdf, "jpn_vert", work)
    assert cmd == ["ocrmypdf", "--skip-text", "-l", "jpn_vert", str(in_pdf), str(out_pdf)]

    monkeypatch.delenv(pdf_utils.NDLOCR_DIR_ENV)
    with pytest.raises(ValueError):
        pdf_utils.build_ocr_command("ndlocr", in_pdf, out_pdf, "jpn", work)


def test_run_ocr_skip_existing(ndlocr_dir, tmp_path):
    in_pdf = tmp_path / "in.pdf"
    in_pdf.write_bytes(b"source")
    out_pdf = tmp_path / "out.pdf"

    def fake_run(cmd, **kwargs):
        write_valid_pdf(Path(cmd[cmd.index("--pdf-output") + 1]))
        return subprocess.CompletedProcess(cmd, 0)

    with patch("subprocess.run", side_effect=fake_run) as mock_run:
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
        out_pdf.write_bytes(b"partial")
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
    assert mock_run.call_count == 2


def test_run_ocr_success(ndlocr_dir, tmp_path):
    in_pdf, out_pdf = tmp_path / "in.pdf", tmp_path / "sub" / "out.pdf"
    in_pdf.write_bytes(b"%PDF")

    def fake_run(cmd, **kwargs):
        write_valid_pdf(Path(cmd[cmd.index("--pdf-output") + 1]))
        return subprocess.CompletedProcess(cmd, 0)

    with patch("subprocess.run", side_effect=fake_run) as mock_run:
        assert pdf_utils.run_ocr(in_pdf, out_pdf, force=True, step_label="[1/3]") is True
    assert mock_run.call_args.kwargs["timeout"] == pdf_utils.OCR_TIMEOUT_SEC
    assert out_pdf.exists()


def test_run_ocr_no_output(ndlocr_dir, tmp_path):
    in_pdf = tmp_path / "in.pdf"
    in_pdf.write_bytes(b"%PDF")
    with patch("subprocess.run"):
        assert pdf_utils.run_ocr(in_pdf, tmp_path / "out.pdf", engine="tesseract") is False


def test_run_ocr_failure(ndlocr_dir, tmp_path):
    in_pdf = tmp_path / "in.pdf"
    in_pdf.write_bytes(b"%PDF")
    error = subprocess.CalledProcessError(1, "uv", stderr=b"boom")
    with patch("subprocess.run", side_effect=error):
        assert pdf_utils.run_ocr(in_pdf, tmp_path / "out.pdf") is False
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("uv", 1)):
        assert pdf_utils.run_ocr(in_pdf, tmp_path / "out.pdf") is False


def test_unknown_ocr_engine_raises(tmp_path):
    with pytest.raises(ValueError, match="未対応"):
        pdf_utils.ensure_ocr_engine_available("unknown")
    with pytest.raises(ValueError, match="未対応"):
        pdf_utils.build_ocr_command("unknown", tmp_path / "in.pdf", tmp_path / "out.pdf", "jpn", tmp_path)


def test_run_ocr_force_preserves_old_output_on_failure(ndlocr_dir, tmp_path):
    in_pdf, out_pdf = tmp_path / "in.pdf", tmp_path / "out.pdf"
    in_pdf.write_bytes(b"%PDF")
    write_valid_pdf(out_pdf)
    original = out_pdf.read_bytes()
    with patch("subprocess.run"):
        assert pdf_utils.run_ocr(in_pdf, out_pdf, force=True) is False
    assert out_pdf.read_bytes() == original


def test_run_ocr_partial_failure_is_not_cached(ndlocr_dir, tmp_path):
    in_pdf, out_pdf = tmp_path / "in.pdf", tmp_path / "out.pdf"
    in_pdf.write_bytes(b"source")

    def partial_failure(cmd, **kwargs):
        Path(cmd[cmd.index("--pdf-output") + 1]).write_bytes(b"partial")
        raise subprocess.CalledProcessError(1, cmd, stderr=b"failed")

    with patch("subprocess.run", side_effect=partial_failure):
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is False
    assert not out_pdf.exists()

    def success(cmd, **kwargs):
        write_valid_pdf(Path(cmd[cmd.index("--pdf-output") + 1]))
        return subprocess.CompletedProcess(cmd, 0)

    with patch("subprocess.run", side_effect=success) as mock_run:
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
    mock_run.assert_called_once()


def test_run_ocr_cache_invalidates_on_input_engine_and_language(ndlocr_dir, tmp_path):
    in_pdf, out_pdf = tmp_path / "in.pdf", tmp_path / "out.pdf"
    in_pdf.write_bytes(b"first")

    def success(cmd, **kwargs):
        output_path = cmd[cmd.index("--pdf-output") + 1] if "--pdf-output" in cmd else cmd[-1]
        write_valid_pdf(Path(output_path))
        return subprocess.CompletedProcess(cmd, 0)

    with patch("subprocess.run", side_effect=success) as mock_run:
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
        in_pdf.write_bytes(b"second")
        assert pdf_utils.run_ocr(in_pdf, out_pdf) is True
        assert pdf_utils.run_ocr(in_pdf, out_pdf, engine="tesseract") is True
        assert pdf_utils.run_ocr(in_pdf, out_pdf, engine="tesseract", lang="eng") is True
    assert mock_run.call_count == 4


def test_run_ocr_non_utf8_stderr(ndlocr_dir, tmp_path):
    in_pdf = tmp_path / "in.pdf"
    in_pdf.write_bytes(b"%PDF")
    error = subprocess.CalledProcessError(1, "uv", stderr=b"\xff\xfe invalid")
    with patch("subprocess.run", side_effect=error):
        assert pdf_utils.run_ocr(in_pdf, tmp_path / "out.pdf") is False
