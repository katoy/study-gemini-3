"""pdf-chapter-splitter/split_pdf.py のユニットテスト。"""

import io
import json
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import pytest
from pypdf import PdfReader, PdfWriter

SCRIPT_PATH = Path(__file__).resolve().parent.parent / "pdf-chapter-splitter" / "split_pdf.py"
_SPEC = spec_from_file_location("split_pdf_module", SCRIPT_PATH)
assert _SPEC is not None and _SPEC.loader is not None
split_pdf_module = module_from_spec(_SPEC)
_SPEC.loader.exec_module(split_pdf_module)

split_pdf = split_pdf_module.split_pdf


def _create_sample_pdf(path: Path, page_count: int) -> Path:
    """テスト用の空白ページ PDF を作成する。"""
    writer = PdfWriter()
    for _ in range(page_count):
        writer.add_blank_page(width=200, height=200)
    with open(path, "wb") as file_obj:
        writer.write(file_obj)
    return path


def test_split_pdf_creates_expected_chapters(tmp_path: Path) -> None:
    """指定したページ範囲どおりにチャプター PDF が生成される。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=6)
    output_dir = tmp_path / "chapters"

    split_pdf(
        str(source_pdf),
        str(output_dir),
        [
            ["ch_01", 1, 2],
            ["ch_02", 3, 6],
        ],
    )

    ch1 = PdfReader(output_dir / "ch_01.pdf")
    ch2 = PdfReader(output_dir / "ch_02.pdf")
    assert len(ch1.pages) == 2
    assert len(ch2.pages) == 4


def test_split_pdf_auto_splits_when_exceeding_max_size(tmp_path: Path) -> None:
    """サイズ上限を超えるチャプターが自動でパート分割される。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=6)
    output_dir = tmp_path / "chapters"

    reader = PdfReader(source_pdf)
    full_size = len(split_pdf_module._render_pdf_bytes(reader, 1, 6))
    single_page_size = len(split_pdf_module._render_pdf_bytes(reader, 1, 1))
    assert full_size > single_page_size

    # 1 ページ分のサイズを上限にすることで、複数回の分割数インクリメントを経て収束させる
    limit = single_page_size
    split_pdf(
        str(source_pdf),
        str(output_dir),
        [["ch_01", 1, 6]],
        max_size_bytes=limit,
    )

    part_files = sorted(output_dir.glob("ch_01_part*.pdf"))
    assert len(part_files) == 6
    total_pages = 0
    for part_file in part_files:
        assert part_file.stat().st_size <= limit
        total_pages += len(PdfReader(part_file).pages)
    assert total_pages == 6


def test_split_pdf_preserves_existing_files_in_output_dir(tmp_path: Path) -> None:
    """出力ディレクトリ内の既存ファイルが削除されず保全される。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "chapters"
    output_dir.mkdir()
    existing_file = output_dir / "keep.txt"
    existing_file.write_text("do not delete", encoding="utf-8")

    split_pdf(str(source_pdf), str(output_dir), [["ch_01", 1, 2]])

    assert existing_file.exists()
    assert (output_dir / "ch_01.pdf").exists()


def test_split_pdf_refuses_to_overwrite_existing_chapter(tmp_path: Path) -> None:
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=1)
    output_dir = tmp_path / "chapters"
    output_dir.mkdir()
    existing_file = output_dir / "ch_01.pdf"
    existing_file.write_bytes(b"existing PDF")

    with pytest.raises(FileExistsError):
        split_pdf(str(source_pdf), str(output_dir), [["ch_01", 1, 1]])

    assert existing_file.read_bytes() == b"existing PDF"


@pytest.mark.parametrize(
    "start_page,end_page",
    [
        (0, 2),
        (-1, 2),
        (3, 2),
        (1, 5),
        ("abc", 2),
        (None, 2),
    ],
)
def test_split_pdf_rejects_invalid_page_ranges(
    tmp_path: Path, start_page: object, end_page: object
) -> None:
    """不正なページ範囲（0以下・逆転・総ページ数超過・非整数）で ValueError を送出する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=4)
    output_dir = tmp_path / "chapters"

    with pytest.raises(ValueError):
        split_pdf(str(source_pdf), str(output_dir), [["ch_01", start_page, end_page]])


def test_split_pdf_rejects_bool_page_number(tmp_path: Path) -> None:
    """ページ番号に bool を渡した場合は TypeError を送出する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=4)
    output_dir = tmp_path / "chapters"

    with pytest.raises(TypeError, match="真偽値"):
        split_pdf(str(source_pdf), str(output_dir), [["ch_01", True, 2]])


@pytest.mark.parametrize(
    "bad_name",
    [
        "../escape",
        "sub/dir",
        "sub\\dir",
        "/abs/path",
        ".",
        "..",
        "",
        "   ",
    ],
)
def test_split_pdf_rejects_path_traversal_chapter_names(tmp_path: Path, bad_name: str) -> None:
    """パストラバーサルや不正なチャプター名を拒否する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "chapters"

    with pytest.raises(ValueError):
        split_pdf(str(source_pdf), str(output_dir), [[bad_name, 1, 2]])


@pytest.mark.parametrize("bad_limit", [0, -100, False])
def test_split_pdf_rejects_invalid_max_size_bytes(tmp_path: Path, bad_limit: object) -> None:
    """max_size_bytes が 0 以下や bool の場合に ValueError を送出する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "chapters"

    with pytest.raises(ValueError):
        split_pdf(
            str(source_pdf),
            str(output_dir),
            [["ch_01", 1, 2]],
            max_size_bytes=bad_limit,  # type: ignore[arg-type]
        )


def test_split_pdf_rejects_duplicate_chapter_names(tmp_path: Path) -> None:
    """重複するチャプター名を事前に検出して ValueError を送出する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=4)
    output_dir = tmp_path / "chapters"

    with pytest.raises(ValueError, match="重複"):
        split_pdf(
            str(source_pdf),
            str(output_dir),
            [
                ["ch_01", 1, 2],
                ["ch_01", 3, 4],
            ],
        )


def test_split_pdf_rejects_invalid_chapter_entry_length(tmp_path: Path) -> None:
    """3 要素でないチャプター定義を拒否する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=4)
    output_dir = tmp_path / "chapters"

    with pytest.raises(ValueError, match="3 要素"):
        split_pdf(str(source_pdf), str(output_dir), [["ch_01", 1]])


def test_split_pdf_raises_when_single_page_exceeds_limit(tmp_path: Path) -> None:
    """1 ページでも上限サイズを超える場合は ValueError を送出する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "chapters"

    with pytest.raises(ValueError, match="1 ページごとに分割しても"):
        split_pdf(str(source_pdf), str(output_dir), [["ch_01", 1, 2]], max_size_bytes=10)


def test_internal_helpers_direct_behavior(tmp_path: Path) -> None:
    """現在の内部ヘルパー関数の境界チェックを検証する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=3)
    reader = PdfReader(source_pdf)

    # ページ番号の下限は _parse_page_number が検証する
    with pytest.raises(ValueError, match="1 以上"):
        split_pdf_module._parse_page_number(0, "start_page")

    # _resolve_output_file のディレクトリ外パス検出
    output_dir = tmp_path / "out"
    output_dir.mkdir()
    with pytest.raises(ValueError, match="許可ディレクトリ外"):
        split_pdf_module._resolve_output_file(output_dir, "../escape.pdf")

    assert len(PdfReader(io.BytesIO(split_pdf_module._render_pdf_bytes(reader, 1, 2))).pages) == 2
    assert split_pdf_module._plan_pdf_page_ranges(reader, 1, 3) == [(1, 3)]


def test_cli_with_chapter_flags(tmp_path: Path) -> None:
    """CLI の --chapter 指定で PDF 分割が成功する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=4)
    output_dir = tmp_path / "out"

    exit_code = split_pdf_module.main(
        [
            "--input",
            str(source_pdf),
            "--output",
            str(output_dir),
            "--chapter",
            "ch_01:1-2",
            "--chapter",
            "ch_02:3-4",
            "--max-size-mb",
            "5",
        ]
    )

    assert exit_code == 0
    assert len(PdfReader(output_dir / "ch_01.pdf").pages) == 2
    assert len(PdfReader(output_dir / "ch_02.pdf").pages) == 2


def test_cli_with_chapters_json_list_and_dict(tmp_path: Path) -> None:
    """CLI の --chapters JSON（配列形式・オブジェクト形式の混在）で分割が成功する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=4)
    output_dir = tmp_path / "out"
    chapters_json = tmp_path / "chapters.json"
    chapters_json.write_text(
        json.dumps(
            [
                ["ch_01", 1, 2],
                {"name": "ch_02", "start": 3, "end": 4},
            ]
        ),
        encoding="utf-8",
    )

    exit_code = split_pdf_module.main(
        [
            "-i",
            str(source_pdf),
            "-o",
            str(output_dir),
            "-c",
            str(chapters_json),
        ]
    )

    assert exit_code == 0
    assert len(PdfReader(output_dir / "ch_01.pdf").pages) == 2
    assert len(PdfReader(output_dir / "ch_02.pdf").pages) == 2


@pytest.mark.parametrize("bad_spec", ["no_colon", "ch_01:no_hyphen"])
def test_cli_rejects_malformed_chapter_arg(tmp_path: Path, bad_spec: str) -> None:
    """不正な形式の --chapter 指定を拒否する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "out"

    with pytest.raises(ValueError):
        split_pdf_module.main(
            [
                "-i",
                str(source_pdf),
                "-o",
                str(output_dir),
                "--chapter",
                bad_spec,
            ]
        )


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"not": "a list"},
        [{"name": "ch_01", "start": 1}],
        ["invalid_entry"],
    ],
)
def test_cli_rejects_invalid_chapters_json(tmp_path: Path, payload: object) -> None:
    """不正な構造のチャプター JSON ファイルを拒否する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "out"
    chapters_json = tmp_path / "bad.json"
    chapters_json.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises((ValueError, TypeError)):
        split_pdf_module.main(
            [
                "-i",
                str(source_pdf),
                "-o",
                str(output_dir),
                "-c",
                str(chapters_json),
            ]
        )


@pytest.mark.parametrize("bad_mb", ["0", "-1", "inf", "nan"])
def test_cli_rejects_invalid_max_size_mb(tmp_path: Path, bad_mb: str) -> None:
    """--max-size-mb に 0 以下や非有限数を渡した場合に拒否する。"""
    source_pdf = _create_sample_pdf(tmp_path / "sample.pdf", page_count=2)
    output_dir = tmp_path / "out"

    with pytest.raises(ValueError, match="max-size-mb"):
        split_pdf_module.main(
            [
                "-i",
                str(source_pdf),
                "-o",
                str(output_dir),
                "--chapter",
                "ch_01:1-2",
                "--max-size-mb",
                bad_mb,
            ]
        )
