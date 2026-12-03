import importlib.util
import json
from pathlib import Path
from pypdf import PdfReader, PdfWriter
import pytest

# output/pdf-chapter-splitter/split_pdf.py を安全に読み込む（ルートの split_pdf.py との衝突を防止）
splitter_path = (
    Path(__file__).resolve().parent.parent / "output" / "pdf-chapter-splitter" / "split_pdf.py"
)
spec = importlib.util.spec_from_file_location("chapter_splitter", splitter_path)
assert spec is not None and spec.loader is not None
chapter_splitter = importlib.util.module_from_spec(spec)
spec.loader.exec_module(chapter_splitter)


def _create_sample_pdf(path: Path, num_pages: int = 5) -> None:
    writer = PdfWriter()
    for _ in range(num_pages):
        writer.add_blank_page(width=100, height=100)
    with open(path, "wb") as f:
        writer.write(f)


def test_m8_does_not_rmtree_entire_directory(tmp_path: Path) -> None:
    """M-8 再現テスト: 出力ディレクトリ内の非 PDF ファイル（例: 重要データ）を無条件に削除しないこと。"""
    out_dir = tmp_path / "chapters_output"
    out_dir.mkdir(parents=True, exist_ok=True)
    important_file = out_dir / "important_notes.txt"
    important_file.write_text("絶対に消してはいけないデータ")

    dummy_pdf = tmp_path / "dummy.pdf"
    _create_sample_pdf(dummy_pdf, 1)

    chapters = [["01", 1, 1]]

    chapter_splitter.split_pdf(str(dummy_pdf), str(out_dir), chapters)

    assert (out_dir / "01.pdf").exists()
    assert important_file.exists(), "非 PDF ファイルが rmtree によって削除されてしまいました"
    assert important_file.read_text() == "絶対に消してはいけないデータ"


def test_split_page_range_evenly_validation() -> None:
    """_split_page_range_evenly の入力バリデーション確認。"""
    with pytest.raises(ValueError, match="start_page は end_page 以下である必要があります"):
        chapter_splitter._split_page_range_evenly(5, 3, 2)


def test_split_page_range_evenly_logic() -> None:
    """_split_page_range_evenly で均等に分割されることの確認。"""
    # 10ページを3分割 -> 4, 3, 3
    ranges = chapter_splitter._split_page_range_evenly(1, 10, 3)
    assert ranges == [(1, 4), (5, 7), (8, 10)]


def test_plan_pdf_ranges_validation(tmp_path: Path) -> None:
    """_plan_pdf_ranges の入力バリデーション確認。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 3)
    reader = PdfReader(str(sample_pdf))

    with pytest.raises(ValueError, match="start_page は end_page 以下である必要があります"):
        chapter_splitter._plan_pdf_ranges(reader, 3, 1)


def test_plan_pdf_ranges_exceeds_single_page(tmp_path: Path) -> None:
    """1ページでも上限バイトを超える場合に ValueError が発生することの確認。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 3)
    reader = PdfReader(str(sample_pdf))

    # 極小の max_size_bytes を指定して必ず超過させる
    with pytest.raises(ValueError, match="1 ページごとに分割してもサイズ上限を超えるため"):
        chapter_splitter._plan_pdf_ranges(reader, 1, 3, max_size_bytes=10)


def test_split_pdf_multi_part(tmp_path: Path) -> None:
    """サイズ超過により複数パートに分割される場合の確認。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 6)
    reader = PdfReader(str(sample_pdf))
    total_size = chapter_splitter._measure_pdf_size(reader, 1, 6)

    out_dir = tmp_path / "out"
    # 上限サイズを全体の約半分にして、2分割させる
    half_size = total_size // 2 + 100
    chapters = [["Chapter_A", 1, 6]]

    chapter_splitter.split_pdf(str(sample_pdf), str(out_dir), chapters, max_size_bytes=half_size)

    # 複数パートが作成されていること
    part1 = out_dir / "Chapter_A_part01.pdf"
    part2 = out_dir / "Chapter_A_part02.pdf"
    assert part1.exists()
    assert part2.exists()


@pytest.mark.parametrize("bad_value", [True, False, 0, -1, "100", 1.5])
def test_validate_max_size_bytes_invalid(bad_value: object) -> None:
    """_validate_max_size_bytes に不正な値が渡された場合に ValueError を送出すること。"""
    with pytest.raises(ValueError, match="max_size_bytes は 1 以上の整数である必要があります"):
        chapter_splitter._validate_max_size_bytes(bad_value)


def test_parse_page_number_validation() -> None:
    """_parse_page_number の各バリデーションエラーを確認する。"""
    with pytest.raises(TypeError, match="真偽値は指定できません"):
        chapter_splitter._parse_page_number(True, "start_page")
    with pytest.raises(ValueError, match="整数である必要があります"):
        chapter_splitter._parse_page_number("abc", "start_page")
    with pytest.raises(ValueError, match="整数である必要があります"):
        chapter_splitter._parse_page_number(None, "start_page")
    with pytest.raises(ValueError, match="1 以上である必要があります"):
        chapter_splitter._parse_page_number(0, "start_page")


def test_validate_page_range_bounds(tmp_path: Path) -> None:
    """_validate_page_range の下限・上限エラーを確認する。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 3)
    reader = PdfReader(str(sample_pdf))

    with pytest.raises(ValueError, match="start_page は 1 以上である必要があります"):
        chapter_splitter._validate_page_range(reader, 0, 2)
    with pytest.raises(ValueError, match="PDF の総ページ数"):
        chapter_splitter._validate_page_range(reader, 1, 4)


@pytest.mark.parametrize("bad_name", ["", "   ", 123, None])
def test_validate_chapter_name_empty_or_non_str(bad_name: object) -> None:
    """_validate_chapter_name が空文字・非文字列を拒否すること。"""
    with pytest.raises(ValueError, match="空でない文字列である必要があります"):
        chapter_splitter._validate_chapter_name(bad_name)


@pytest.mark.parametrize("bad_name", ["a/b", "a\\b", "a\x00b", ".", ".."])
def test_validate_chapter_name_forbidden_chars(bad_name: str) -> None:
    """_validate_chapter_name がパス区切りや不正文字を拒否すること。"""
    with pytest.raises(ValueError, match="パス区切りや不正な文字を含めることはできません"):
        chapter_splitter._validate_chapter_name(bad_name)


def test_resolve_output_file_escape(tmp_path: Path) -> None:
    """_resolve_output_file がディレクトリ外へのパスを拒否すること。"""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    with pytest.raises(ValueError, match="許可ディレクトリ外を指しています"):
        chapter_splitter._resolve_output_file(out_dir, "../escape.pdf")


def test_write_pdf_range(tmp_path: Path) -> None:
    """_write_pdf_range が指定ページ範囲の PDF を書き出すこと。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 4)
    reader = PdfReader(str(sample_pdf))

    out_file = tmp_path / "range.pdf"
    chapter_splitter._write_pdf_range(reader, 2, 3, out_file)

    assert out_file.exists()
    assert len(PdfReader(str(out_file)).pages) == 2


def test_split_page_range_evenly_start_below_one() -> None:
    """_split_page_range_evenly が start_page < 1 を拒否すること。"""
    with pytest.raises(ValueError, match="start_page は 1 以上である必要があります"):
        chapter_splitter._split_page_range_evenly(0, 5, 2)


def test_split_pdf_invalid_chapter_entries(tmp_path: Path) -> None:
    """split_pdf が要素数不正や重複チャプター名を拒否すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 3)
    out_dir = tmp_path / "out"

    with pytest.raises(ValueError, match="3 要素である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), str(out_dir), [["01", 1]])

    with pytest.raises(ValueError, match="チャプター名が重複しています"):
        chapter_splitter.split_pdf(
            str(sample_pdf),
            str(out_dir),
            [["01", 1, 1], ["01", 2, 2]],
        )


def test_parse_chapter_arg() -> None:
    """_parse_chapter_arg の正常系と異常系を確認する。"""
    assert chapter_splitter._parse_chapter_arg("01_intro:1-5") == ["01_intro", 1, 5]
    assert chapter_splitter._parse_chapter_arg("part:1:2-4") == ["part:1", 2, 4]

    with pytest.raises(ValueError, match="NAME:START-END 形式である必要があります"):
        chapter_splitter._parse_chapter_arg("invalid_spec")
    with pytest.raises(ValueError, match="START-END 形式である必要があります"):
        chapter_splitter._parse_chapter_arg("01_intro:123")


def test_load_chapters_file(tmp_path: Path) -> None:
    """_load_chapters_file の正常系（list/dict 混在）と異常系を確認する。"""
    valid_path = tmp_path / "chapters.json"
    valid_path.write_text(
        json.dumps([["01", 1, 2], {"name": "02", "start": 3, "end": 4}]),
        encoding="utf-8",
    )
    assert chapter_splitter._load_chapters_file(valid_path) == [["01", 1, 2], ["02", 3, 4]]

    empty_path = tmp_path / "empty.json"
    empty_path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="1 件以上の配列である必要があります"):
        chapter_splitter._load_chapters_file(empty_path)

    missing_key_path = tmp_path / "missing.json"
    missing_key_path.write_text(json.dumps([{"name": "01", "start": 1}]), encoding="utf-8")
    with pytest.raises(ValueError, match="name/start/end が不足しています"):
        chapter_splitter._load_chapters_file(missing_key_path)

    bad_entry_path = tmp_path / "bad_entry.json"
    bad_entry_path.write_text(json.dumps([123]), encoding="utf-8")
    with pytest.raises(TypeError, match="不正なチャプター定義形式です"):
        chapter_splitter._load_chapters_file(bad_entry_path)


def test_main_with_chapter_args_and_file(tmp_path: Path) -> None:
    """CLI main() が --chapter と --chapters の両方で正常動作し、不正 --max-size-mb を拒否すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 4)

    out_cli = tmp_path / "out_cli"
    ret = chapter_splitter.main(
        [
            "-i",
            str(sample_pdf),
            "-o",
            str(out_cli),
            "--chapter",
            "01:1-2",
            "--chapter",
            "02:3-4",
            "--max-size-mb",
            "10",
        ]
    )
    assert ret == 0
    assert (out_cli / "01.pdf").exists()
    assert (out_cli / "02.pdf").exists()

    chapters_json = tmp_path / "chapters.json"
    chapters_json.write_text(json.dumps([["ch1", 1, 4]]), encoding="utf-8")
    out_json = tmp_path / "out_json"
    ret_json = chapter_splitter.main(
        ["-i", str(sample_pdf), "-o", str(out_json), "-c", str(chapters_json)]
    )
    assert ret_json == 0
    assert (out_json / "ch1.pdf").exists()

    with pytest.raises(ValueError, match="max-size-mb は正の有限数である必要があります"):
        chapter_splitter.main(
            [
                "-i",
                str(sample_pdf),
                "-o",
                str(out_cli),
                "--chapter",
                "01:1-2",
                "--max-size-mb",
                "0",
            ]
        )

    with pytest.raises(ValueError, match="max-size-mb は正の有限数である必要があります"):
        chapter_splitter.main(
            [
                "-i",
                str(sample_pdf),
                "-o",
                str(out_cli),
                "--chapter",
                "01:1-2",
                "--max-size-mb",
                "nan",
            ]
        )
