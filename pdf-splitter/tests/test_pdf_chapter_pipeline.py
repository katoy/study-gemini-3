import json
import os
import stat
import sys
from pathlib import Path
from unittest.mock import MagicMock, mock_open, patch

import pytest

# Add scripts directory to path to import pdf_chapter_pipeline
sys.path.append(str(Path(__file__).parent.parent / "scripts"))

import pdf_chapter_pipeline
from pdf_chapter_pipeline import TocEntry

# Keep a reference to the original stat method to avoid infinite recursion
org_stat = Path.stat

def mock_path_stat(self_path, *args, **kwargs):
    # If it's a directory (no .pdf extension), use the original stat to keep mkdir() working
    if not str(self_path).endswith(".pdf"):
        return org_stat(self_path)
    
    # Return dummy stat for mock PDF files
    mock_res = MagicMock()
    mock_res.st_mode = stat.S_IFREG
    
    # Set size based on filename to simulate oversized vs normal split files
    filename = self_path.name
    if "large" in filename or "p5-24" in filename or "oversized" in filename:
        mock_res.st_size = 1024 * 1024 * 50  # 50 MB
    else:
        mock_res.st_size = 1024 * 1024 * 10  # 10 MB

    return mock_res

def test_normalize():
    assert pdf_chapter_pipeline.normalize("第 １ 章 　テスト") == "第1章テスト"
    assert pdf_chapter_pipeline.normalize("Chapter\t1") == "Chapter1"

def test_sanitize_filename():
    assert pdf_chapter_pipeline.sanitize_filename('第1章: テスト/サンプル?*') == '第1章_テストサンプル'
    # Test max length truncation
    long_title = "a" * 100
    assert pdf_chapter_pipeline.sanitize_filename(long_title) == "a" * 40

def test_find_toc_pages():
    mock_reader = MagicMock()
    # Page 0 has empty text, Page 1 has "目次", Page 2 has items, Page 3 has regular content
    page0 = MagicMock()
    page0.extract_text.return_value = "Title page"
    page1 = MagicMock()
    page1.extract_text.return_value = "目次\n第1章..............10\n第2章..............20"
    page2 = MagicMock()
    page2.extract_text.return_value = "第3章..............30\n第4章..............40"
    page3 = MagicMock()
    page3.extract_text.return_value = "Regular text contents on page 4..."
    
    mock_reader.pages = [page0, page1, page2, page3]
    
    # scan_limit = 30
    toc_pages = pdf_chapter_pipeline.find_toc_pages(mock_reader, scan_limit=10)
    assert toc_pages == [1, 2]

def test_parse_toc_entries():
    mock_reader = MagicMock()
    page1 = MagicMock()
    page1.extract_text.return_value = "目次\n第1章  ........... 10\nはじめに  ........... 1\n節 1.1  ........... 12\n第2章  ........... 20\n"
    mock_reader.pages = [MagicMock(), page1]
    
    entries = pdf_chapter_pipeline.parse_toc_entries(mock_reader, [1])
    
    # 4 entries should match pattern "title .... page"
    assert len(entries) == 4
    
    # Check is_chapter flag based on chapter_re
    # 第1章, はじめに, 第2章 should be chapters
    # 節 1.1 is not a chapter (no Chapter/第X章/はじめに etc. matching top level)
    assert entries[0].title == "第1章"
    assert entries[0].printed_page == 10
    assert entries[0].is_chapter is True
    
    assert entries[1].title == "はじめに"
    assert entries[1].printed_page == 1
    assert entries[1].is_chapter is True
    
    assert entries[2].title == "節 1.1"
    assert entries[2].printed_page == 12
    assert entries[2].is_chapter is False
    
    assert entries[3].title == "第2章"
    assert entries[3].printed_page == 20
    assert entries[3].is_chapter is True

def test_compute_offset():
    # printed pages:
    # はじめに: 1 (physical should be e.g. 5, so offset = 4)
    # 第1章: 10 (physical should be e.g. 14)
    entries = [
        TocEntry("はじめに", 1, is_chapter=True),
        TocEntry("第1章", 10, is_chapter=True),
    ]
    
    mock_reader = MagicMock()
    # Total 30 pages
    mock_pages = [MagicMock() for _ in range(30)]
    for p in mock_pages:
        p.extract_text.return_value = ""  # Default empty to prevent MagicMock slice errors
        
    # Setup page text for physical page index 4 (physical page 5): should match "はじめに"
    mock_pages[4].extract_text.return_value = "はじめに\nこの本は..."
    # Setup page text for physical page index 13 (physical page 14): should match "第1章"
    mock_pages[13].extract_text.return_value = "第1章\n概要について..."
    
    mock_reader.pages = mock_pages
    
    # Offset should be 4 (printed_page + 4 = physical_page)
    offset = pdf_chapter_pipeline.compute_offset(mock_reader, entries, sample_size=2)
    assert offset == 4


def test_compute_offset_requires_majority_and_skips_toc():
    mock_reader = MagicMock()
    pages = [MagicMock() for _ in range(25)]
    for page in pages:
        page.extract_text.return_value = ""
    pages[4].extract_text.return_value = "第1章"
    mock_reader.pages = pages
    entries = [TocEntry(f"第{i}章", page, True) for i, page in [(1, 1), (2, 10), (3, 20)]]
    assert pdf_chapter_pipeline.compute_offset(mock_reader, entries, threshold=0.9) is None

    pages[0].extract_text.return_value = "目次\n第1章"
    pages[13].extract_text.return_value = "第2章"
    assert pdf_chapter_pipeline.compute_offset(
        mock_reader, entries[:2], threshold=0.9, toc_page_indices=[0]
    ) == 4

def test_build_chapter_boundaries():
    entries = [
        TocEntry("はじめに", 1, is_chapter=True),
        TocEntry("第1章", 10, is_chapter=True),
        TocEntry("第2章", 20, is_chapter=True),
        TocEntry("節2.1", 22, is_chapter=False),  # should be filtered out
        TocEntry("重複第2章", 20, is_chapter=True),  # duplicate printed page
    ]
    
    boundaries = pdf_chapter_pipeline.build_chapter_boundaries(entries, offset=5, total_pages=50)
    
    # Expected boundaries:
    # はじめに: printed 1 -> physical 6
    # 第1章: printed 10 -> physical 15
    # 第2章: printed 20 -> physical 25
    # 重複第2章: printed 20 -> physical 25 (filtered out because not > last_page which is 25)
    assert len(boundaries) == 3
    assert boundaries[0].title == "はじめに"
    assert boundaries[0].physical_page == 6
    assert boundaries[1].title == "第1章"
    assert boundaries[1].physical_page == 15
    assert boundaries[2].title == "第2章"
    assert boundaries[2].physical_page == 25
    # 非章（細目）エントリにも physical_page が設定されること（resplit_oversized 用）
    assert entries[3].physical_page == 27

def test_split_by_boundaries(tmp_path):
    mock_reader = MagicMock()
    mock_reader.pages = [MagicMock() for _ in range(30)]  # 30 pages
    
    boundaries = [
        TocEntry("第1章", 5, is_chapter=True, physical_page=5),
        TocEntry("第2章", 15, is_chapter=True, physical_page=15),
    ]
    
    output_dir = tmp_path / "split_output"
    
    with patch("pdf_chapter_pipeline.PdfWriter") as mock_writer_cls, \
         patch("pdf_chapter_pipeline.open", mock_open()), \
         patch("pathlib.Path.stat", mock_path_stat):
        
        mock_writers = [MagicMock(), MagicMock(), MagicMock()]
        mock_writer_cls.side_effect = mock_writers
        
        outputs = pdf_chapter_pipeline.split_by_boundaries(mock_reader, boundaries, output_dir)
        
        assert len(outputs) == 3
        
        assert outputs[0]["title"] == "前付け"
        assert outputs[0]["start"] == 1
        assert outputs[0]["end"] == 4
        
        assert outputs[1]["title"] == "第1章"
        assert outputs[1]["start"] == 5
        assert outputs[1]["end"] == 14
        
        assert outputs[2]["title"] == "第2章"
        assert outputs[2]["start"] == 15
        assert outputs[2]["end"] == 30

def test_resplit_oversized(tmp_path):
    mock_reader = MagicMock()
    mock_reader.pages = [MagicMock() for _ in range(30)]
    
    # We use a real path under tmp_path so exists() checks don't fail,
    # and touch it so unlink() doesn't raise FileNotFoundError if it checks.
    output_dir = tmp_path / "chapters"
    output_dir.mkdir(parents=True, exist_ok=True)
    
    target_path = output_dir / "02_第1章_p5-24.pdf"
    target_path.touch()
    
    chapter_info = {
        "path": str(target_path),
        "title": "第1章",
        "start": 5,
        "end": 24,
        "size_mb": 50.0  # Over 20MB limit
    }
    
    # fine entries for splitting
    all_entries = [
        TocEntry("節1.1", 10, is_chapter=False, physical_page=10),
        TocEntry("節1.2", 15, is_chapter=False, physical_page=15),
    ]
    
    with patch("pdf_chapter_pipeline.PdfWriter") as mock_writer_cls, \
         patch("pdf_chapter_pipeline.open", mock_open()), \
         patch("pathlib.Path.stat", mock_path_stat):
        
        # We need at least 2 writers for resplitting (ceil(50/20) = 3 parts)
        mock_writers = [MagicMock() for _ in range(3)]
        mock_writer_cls.side_effect = mock_writers
        
        result = pdf_chapter_pipeline.resplit_oversized(
            mock_reader, chapter_info, all_entries, output_dir, max_size_mb=20.0, index_prefix="02"
        )
        
        # Original oversized file should be deleted (it won't exist now because target_path.unlink() was called)
        assert not os.path.exists(target_path)
        
        # Should be split into 3 parts
        assert len(result) == 3

def test_detect_chapters_by_toc_titles():
    mock_reader = MagicMock()
    mock_pages = [MagicMock() for _ in range(10)]
    for p in mock_pages:
        p.extract_text.return_value = ""
        
    mock_pages[2].extract_text.return_value = "第1章　導入部分の解説\n本文テキスト..."
    mock_pages[6].extract_text.return_value = "第2章　詳細な手法\n本文テキスト..."
    mock_reader.pages = mock_pages
    
    toc_entries = [
        TocEntry("第1章 導入部", 1, is_chapter=True),
        TocEntry("第2章 詳細手法", 5, is_chapter=True),
    ]
    
    detected = pdf_chapter_pipeline.detect_chapters_by_toc_titles(mock_reader, toc_entries)
    
    assert len(detected) == 2
    assert detected[0].physical_page == 3 # index 2
    assert detected[1].physical_page == 7 # index 6

def test_detect_chapters_by_keywords():
    mock_reader = MagicMock()
    mock_pages = [MagicMock() for _ in range(10)]
    for p in mock_pages:
        p.extract_text.return_value = ""
        
    mock_pages[1].extract_text.return_value = "第1章 テスト見出し\n本文..."
    mock_pages[5].extract_text.return_value = "Chapter 2 Details\n本文..."
    mock_pages[8].extract_text.return_value = "おわりに\n本文..."
    mock_reader.pages = mock_pages
    
    detected = pdf_chapter_pipeline.detect_chapters_by_keywords(mock_reader)
    
    assert len(detected) == 3
    assert "第1章" in detected[0].title
    assert detected[0].physical_page == 2
    assert "Chapter 2" in detected[1].title
    assert detected[1].physical_page == 6
    assert "おわりに" in detected[2].title
    assert detected[2].physical_page == 9


def test_detect_chapters_by_keywords_skips_toc_page():
    texts = [
        "目次\n第1章 概要\n第2章 詳細",
        "序文",
        "第1章 概要\n本文",
        "本文",
        "第2章 詳細\n本文",
    ]
    reader = MagicMock()
    reader.pages = [MagicMock() for _ in texts]
    for page, text in zip(reader.pages, texts):
        page.extract_text.return_value = text

    toc_pages = pdf_chapter_pipeline.find_toc_pages(reader)
    assert toc_pages == [0]
    assert pdf_chapter_pipeline.parse_toc_entries(reader, toc_pages) == []
    detected = pdf_chapter_pipeline.detect_chapters_by_keywords(reader, excluded_page_indices=toc_pages)
    assert [(entry.title, entry.physical_page) for entry in detected] == [("第1章", 3), ("第2章", 5)]

def test_detect_chapters_by_keywords_fullwidth_and_no_space():
    mock_reader = MagicMock()
    mock_pages = [MagicMock() for _ in range(3)]
    mock_pages[0].extract_text.return_value = "第１章　全角数字の見出し\n本文..."
    mock_pages[1].extract_text.return_value = "第2章Obsidian の使い方\n本文..."
    mock_pages[2].extract_text.return_value = "第三者の視点で\n本文..."
    mock_reader.pages = mock_pages

    detected = pdf_chapter_pipeline.detect_chapters_by_keywords(mock_reader)

    assert [e.title for e in detected] == ["第1章", "第2章"]
    assert [e.physical_page for e in detected] == [1, 2]


def test_chapter_key():
    assert pdf_chapter_pipeline.chapter_key("第1章") == "1"
    assert pdf_chapter_pipeline.chapter_key("CHAPTER 1") == "1"
    assert pdf_chapter_pipeline.chapter_key("第三章") == "三"
    assert pdf_chapter_pipeline.chapter_key("Epilogue") == "epilogue"


def test_detect_chapters_by_keywords_skips_running_headers_and_body():
    mock_reader = MagicMock()
    texts = [
        "CHAPTER 1\n第1章",                      # 章扉
        "第1章 タイトル\n本文...",                # 柱（同じ章）
        "第1章 タイトル\n本文...",                # 柱（同じ章）
        "第2章では、次の話をします。\n本文...",    # 本文中の言及
        "CHAPTER 2\n第2章",                      # 次の章扉
    ]
    mock_pages = [MagicMock() for _ in texts]
    for page, text in zip(mock_pages, texts):
        page.extract_text.return_value = text
    mock_reader.pages = mock_pages

    detected = pdf_chapter_pipeline.detect_chapters_by_keywords(mock_reader)

    assert [(e.title, e.physical_page) for e in detected] == [("CHAPTER 1", 1), ("CHAPTER 2", 5)]


def test_parse_toc_entries_fullwidth():
    mock_reader = MagicMock()
    mock_page = MagicMock()
    mock_page.extract_text.return_value = "第１章　はじまり……１２\n"
    mock_reader.pages = [mock_page]

    entries = pdf_chapter_pipeline.parse_toc_entries(mock_reader, [0])

    assert len(entries) == 1
    assert entries[0].title == "第1章 はじまり"
    assert entries[0].printed_page == 12
    assert entries[0].is_chapter is True


def test_uniform_fallback_split(tmp_path):
    mock_reader = MagicMock()
    mock_reader.pages = [MagicMock() for _ in range(35)]
    
    output_dir = tmp_path / "fallback_output"
    
    with patch("pdf_chapter_pipeline.PdfWriter") as mock_writer_cls, \
         patch("pdf_chapter_pipeline.open", mock_open()), \
         patch("pathlib.Path.stat", mock_path_stat):
        
        # total_size = 50MB, max_size = 20MB -> 3 parts
        # 35 pages -> 12 pages, 12 pages, 11 pages
        mock_writers = [MagicMock() for _ in range(3)]
        mock_writer_cls.side_effect = mock_writers
        
        outputs = pdf_chapter_pipeline.uniform_fallback_split(
            mock_reader, output_dir, total_size_mb=50.0, max_size_mb=20.0
        )
        
        assert len(outputs) == 3
        assert outputs[0]["start"] == 1
        assert outputs[0]["end"] == 12
        assert outputs[1]["start"] == 13
        assert outputs[1]["end"] == 24
        assert outputs[2]["start"] == 25
        assert outputs[2]["end"] == 35


def test_detect_chapters_by_toc_titles_skips_toc_and_deduplicates():
    mock_reader = MagicMock()
    texts = [
        "目次\n第1章 導入部....1\n第2章 詳細手法....5",  # page 0: 目次ページ
        "",
        "第1章 導入部\n本文...",                          # page 2 (physical 3)
        "",
        "第2章 詳細手法\n本文...",                        # page 4 (physical 5)
    ]
    mock_pages = [MagicMock() for _ in texts]
    for p, t in zip(mock_pages, texts):
        p.extract_text.return_value = t
    mock_reader.pages = mock_pages

    toc_entries = [
        TocEntry("第1章 導入部", 1, is_chapter=True),
        TocEntry("第1章 導入部", 1, is_chapter=True),  # 重複
        TocEntry("第2章 詳細手法", 5, is_chapter=True),
    ]

    detected = pdf_chapter_pipeline.detect_chapters_by_toc_titles(
        mock_reader, toc_entries, toc_page_indices=[0]
    )
    assert [(e.title, e.physical_page) for e in detected] == [
        ("第1章 導入部", 3),
        ("第2章 詳細手法", 5),
    ]


def test_detect_chapters_by_keywords_includes_atogaki():
    mock_reader = MagicMock()
    mock_pages = [MagicMock(), MagicMock()]
    mock_pages[0].extract_text.return_value = "第1章 はじまり\n本文"
    mock_pages[1].extract_text.return_value = "あとがき\n本文"
    mock_reader.pages = mock_pages

    detected = pdf_chapter_pipeline.detect_chapters_by_keywords(mock_reader)
    assert [(e.title, e.physical_page) for e in detected] == [("第1章", 1), ("あとがき", 2)]


def test_recursive_bisect_keeps_index_prefix(tmp_path):
    mock_reader = MagicMock()
    mock_reader.pages = [MagicMock() for _ in range(10)]
    target_path = tmp_path / "02_第1章_oversized_p1-10.pdf"
    target_path.touch()
    info = {"path": str(target_path), "title": "第1章 (part1)", "start": 1, "end": 10, "size_mb": 50.0}

    with patch("pdf_chapter_pipeline.PdfWriter", side_effect=[MagicMock(), MagicMock()]), \
         patch("pdf_chapter_pipeline.open", mock_open()), \
         patch("pathlib.Path.stat", mock_path_stat):
        result = pdf_chapter_pipeline.recursive_bisect_if_needed(
            mock_reader, info, tmp_path, max_size_mb=20.0, index_prefix="02"
        )

    assert len(result) == 2
    assert Path(result[0]["path"]).name.startswith("02_")
    assert Path(result[1]["path"]).name.startswith("02_")


def test_recursive_bisect_splits_two_oversized_pages(tmp_path):
    reader = MagicMock()
    reader.pages = [MagicMock(), MagicMock()]
    target_path = tmp_path / "oversized.pdf"
    target_path.touch()
    info = {"path": str(target_path), "title": "章", "start": 1, "end": 2, "size_mb": 50.0}

    with patch("pdf_chapter_pipeline.PdfWriter", side_effect=[MagicMock(), MagicMock()]), \
         patch("pdf_chapter_pipeline.open", mock_open()), \
         patch("pathlib.Path.stat", mock_path_stat):
        result = pdf_chapter_pipeline.recursive_bisect_if_needed(reader, info, tmp_path, 20)
    assert [(item["start"], item["end"]) for item in result] == [(1, 1), (2, 2)]


def test_recursive_bisect_rejects_oversized_single_page(tmp_path):
    target_path = tmp_path / "oversized.pdf"
    target_path.touch()
    info = {"path": str(target_path), "title": "章", "start": 1, "end": 1, "size_mb": 50.0}
    with patch("pathlib.Path.stat", mock_path_stat), pytest.raises(ValueError, match="1ページ"):
        pdf_chapter_pipeline.recursive_bisect_if_needed(MagicMock(), info, tmp_path, 20)


def test_uniform_fallback_resplits_oversized_output(tmp_path):
    from pypdf import PdfReader, PdfWriter

    source = tmp_path / "source.pdf"
    writer = PdfWriter()
    for _ in range(4):
        writer.add_blank_page(width=72, height=72)
    writer.write(source)

    def varying_stat(path, *args, **kwargs):
        result = mock_path_stat(path, *args, **kwargs)
        if Path(path).name == "part01_p1-2.pdf":
            result.st_size = 50 * 1024 * 1024
        return result

    with patch("pathlib.Path.stat", varying_stat):
        outputs = pdf_chapter_pipeline.uniform_fallback_split(
            PdfReader(source), tmp_path / "out", total_size_mb=30, max_size_mb=20
        )
    assert [(item["start"], item["end"]) for item in outputs] == [(1, 1), (2, 2), (3, 4)]


def test_remove_stale_outputs_keeps_unrelated_files(tmp_path):
    chapters_dir = tmp_path / "chapters"
    chapters_dir.mkdir()
    old = chapters_dir / "old.pdf"
    current = chapters_dir / "current.pdf"
    unrelated = chapters_dir / "notes.txt"
    for path in (old, current, unrelated):
        path.write_bytes(b"contents")
    report_path = tmp_path / "report.json"
    report_path.write_text(json.dumps({"outputs": [{"path": str(old)}, {"path": str(current)}]}))

    pdf_chapter_pipeline.remove_stale_outputs(report_path, chapters_dir, [{"path": str(current)}])
    assert not old.exists()
    assert current.exists()
    assert unrelated.exists()


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf"])
def test_main_rejects_invalid_max_size_before_ocr(monkeypatch, value):
    monkeypatch.setattr(sys, "argv", ["pdf_chapter_pipeline.py", "missing.pdf", "--max-size-mb", value])
    with pytest.raises(SystemExit) as exc:
        pdf_chapter_pipeline.main()
    assert exc.value.code == 2


def test_main_chapters_json_validation_and_fallback_report(tmp_path, monkeypatch):
    input_pdf = tmp_path / "book.pdf"
    input_pdf.write_bytes(b"%PDF")
    ocr_pdf = tmp_path / "output" / "book" / "book_ocr.pdf"
    ocr_pdf.parent.mkdir(parents=True)
    ocr_pdf.write_bytes(b"%PDF")

    # 1. 空の chapters.json はエラー終了
    empty_json = tmp_path / "empty.json"
    empty_json.write_text("[]", encoding="utf-8")

    mock_reader = MagicMock()
    mock_pages = [MagicMock() for _ in range(4)]
    mock_pages[0].extract_text.return_value = "第1章 概要\n本文"
    mock_pages[1].extract_text.return_value = "本文"
    mock_pages[2].extract_text.return_value = "第2章 詳細\n本文"
    mock_pages[3].extract_text.return_value = "本文"
    mock_reader.pages = mock_pages

    monkeypatch.setattr(sys, "argv", ["pdf_chapter_pipeline.py", str(input_pdf), "--chapters-json", str(empty_json)])
    with patch("pdf_chapter_pipeline.pdf_utils.ensure_ocr_engine_available", return_value=True), \
         patch("pdf_chapter_pipeline.pdf_utils.run_ocr", return_value=True), \
         patch("pdf_chapter_pipeline.PdfReader", return_value=mock_reader):
        with pytest.raises(SystemExit) as exc:
            pdf_chapter_pipeline.main()
        assert exc.value.code == 1

    # 2. キーワード検出フォールバック時に boundaries_count が更新されること
    monkeypatch.setattr(sys, "argv", ["pdf_chapter_pipeline.py", str(input_pdf)])
    with patch("pdf_chapter_pipeline.pdf_utils.ensure_ocr_engine_available", return_value=True), \
         patch("pdf_chapter_pipeline.pdf_utils.run_ocr", return_value=True), \
         patch("pdf_chapter_pipeline.PdfReader", return_value=mock_reader), \
         patch("pdf_chapter_pipeline.PdfWriter", side_effect=lambda: MagicMock()):
        pdf_chapter_pipeline.main()

    report = json.loads((tmp_path / "output" / "book" / "report.json").read_text(encoding="utf-8"))
    assert report["fallback_used"] is True
    assert report["fallback_type"] == "keyword_detection"
    assert report["boundaries_count"] == 2
