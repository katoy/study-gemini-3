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

    chapter_splitter.split_pdf(str(dummy_pdf), str(out_dir), [["01", 1, 1]])

    assert (out_dir / "01.pdf").exists()
    assert important_file.exists(), "非 PDF ファイルが削除されてしまいました"
    assert important_file.read_text() == "絶対に消してはいけないデータ"


def test_split_pdf_multi_part(tmp_path: Path) -> None:
    """サイズ超過により複数パートに分割され、全ページが欠落なく出力されること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 6)
    total_size = sample_pdf.stat().st_size

    out_dir = tmp_path / "out"
    half_size = total_size // 2 + 100
    chapter_splitter.split_pdf(
        str(sample_pdf), str(out_dir), [["Chapter_A", 1, 6]], max_size_bytes=half_size
    )

    parts = sorted(out_dir.glob("Chapter_A_part*.pdf"))
    assert len(parts) >= 2
    total_pages = sum(len(PdfReader(str(p)).pages) for p in parts)
    assert total_pages == 6
    for part in parts:
        assert part.stat().st_size <= half_size


def test_split_pdf_exceeds_single_page(tmp_path: Path) -> None:
    """1ページでも上限バイトを超える場合に ValueError が発生すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 3)

    with pytest.raises(ValueError, match="1 ページごとに分割してもサイズ上限を超えるため"):
        chapter_splitter.split_pdf(
            str(sample_pdf), str(tmp_path / "out"), [["01", 1, 3]], max_size_bytes=10
        )


@pytest.mark.parametrize("bad_value", [True, False, 0, -1, "100", 1.5])
def test_split_pdf_invalid_max_size_bytes(tmp_path: Path, bad_value: object) -> None:
    """不正な max_size_bytes で ValueError が送出されること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 2)

    with pytest.raises(ValueError, match="max_size_bytes は 1 以上の整数である必要があります"):
        chapter_splitter.split_pdf(
            str(sample_pdf), str(tmp_path / "out"), [["01", 1, 2]], max_size_bytes=bad_value
        )


def test_split_pdf_invalid_page_numbers_and_ranges(tmp_path: Path) -> None:
    """不正なページ番号（bool, float, 非数値, 0以下, 逆転, 総ページ数超過）を拒否すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 3)
    out_dir = str(tmp_path / "out")

    with pytest.raises(TypeError, match="真偽値は指定できません"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", True, 2]])
    with pytest.raises(ValueError, match="整数である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", 1.5, 2]])
    with pytest.raises(ValueError, match="整数である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", "abc", 2]])
    with pytest.raises(ValueError, match="整数である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", None, 2]])
    with pytest.raises(ValueError, match="1 以上である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", 0, 2]])
    with pytest.raises(ValueError, match="start_page は end_page 以下である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", 3, 1]])
    with pytest.raises(ValueError, match="PDF の総ページ数"):
        chapter_splitter.split_pdf(str(sample_pdf), out_dir, [["01", 1, 4]])


@pytest.mark.parametrize("bad_name", ["", "   ", 123, None])
def test_split_pdf_empty_or_non_str_chapter_name(tmp_path: Path, bad_name: object) -> None:
    """空文字・非文字列のチャプター名を拒否すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 2)

    with pytest.raises(ValueError, match="空でない文字列である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), str(tmp_path / "out"), [[bad_name, 1, 1]])


@pytest.mark.parametrize(
    "bad_name", ["a/b", "a\\b", "a:b", "a*b", "a?b", "a\x00b", "a\nb", ".", ".."]
)
def test_split_pdf_forbidden_chapter_name_chars(tmp_path: Path, bad_name: str) -> None:
    """パス区切りや Windows 禁止文字・制御文字を含むチャプター名を拒否すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 2)

    with pytest.raises(ValueError, match="パス区切りや不正な文字を含めることはできません"):
        chapter_splitter.split_pdf(str(sample_pdf), str(tmp_path / "out"), [[bad_name, 1, 1]])


def test_split_pdf_invalid_entries_and_duplicates(tmp_path: Path) -> None:
    """要素数不正、大文字小文字違いを含む重複チャプター名、分割パート名衝突を拒否すること。"""
    sample_pdf = tmp_path / "sample.pdf"
    _create_sample_pdf(sample_pdf, 6)
    out_dir = tmp_path / "out"

    with pytest.raises(ValueError, match="3 要素である必要があります"):
        chapter_splitter.split_pdf(str(sample_pdf), str(out_dir), [["01", 1]])

    with pytest.raises(ValueError, match="チャプター名が重複しています"):
        chapter_splitter.split_pdf(
            str(sample_pdf),
            str(out_dir),
            [["Chapter1", 1, 1], ["chapter1", 2, 2]],
        )

    # 01 が 01_part01.pdf 等に分割される際に、別章 01_part01 と出力ファイル名が衝突するケース
    half_size = sample_pdf.stat().st_size // 2 + 100
    with pytest.raises(ValueError, match="出力ファイル名が重複しています"):
        chapter_splitter.split_pdf(
            str(sample_pdf),
            str(out_dir),
            [["01", 1, 6], ["01_part01", 1, 1]],
            max_size_bytes=half_size,
        )
    # 事前検証により衝突時は1ファイルも書き出されないこと
    assert not out_dir.exists()


def test_resolve_output_file_escape(tmp_path: Path) -> None:
    """_resolve_output_file がディレクトリ外へのパスを拒否すること（多層防御の確認）。"""
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    with pytest.raises(ValueError, match="許可ディレクトリ外を指しています"):
        chapter_splitter._resolve_output_file(out_dir, "../escape.pdf")


def test_main_cli_success_and_validation(tmp_path: Path) -> None:
    """CLI main() が --chapter / --chapters で動作し、不正引数を適切に拒否すること。"""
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
    assert len(PdfReader(str(out_cli / "01.pdf")).pages) == 2
    assert len(PdfReader(str(out_cli / "02.pdf")).pages) == 2

    # list / dict 混在 JSON
    chapters_json = tmp_path / "chapters.json"
    chapters_json.write_text(
        json.dumps([["ch1", 1, 2], {"name": "ch2", "start": 3, "end": 4}]),
        encoding="utf-8",
    )
    out_json = tmp_path / "out_json"
    ret_json = chapter_splitter.main(
        ["-i", str(sample_pdf), "-o", str(out_json), "-c", str(chapters_json)]
    )
    assert ret_json == 0
    assert (out_json / "ch1.pdf").exists()
    assert (out_json / "ch2.pdf").exists()

    # --chapter 形式不正
    with pytest.raises(ValueError, match="NAME:START-END 形式である必要があります"):
        chapter_splitter.main(
            ["-i", str(sample_pdf), "-o", str(out_cli), "--chapter", "invalid_spec"]
        )
    with pytest.raises(ValueError, match="START-END 形式である必要があります"):
        chapter_splitter.main(
            ["-i", str(sample_pdf), "-o", str(out_cli), "--chapter", "01_intro:123"]
        )

    # --max-size-mb 不正
    for bad_mb in ["0", "nan", "-1"]:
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
                    bad_mb,
                ]
            )

    with pytest.raises(ValueError, match="max-size-mb が小さすぎるため"):
        chapter_splitter.main(
            [
                "-i",
                str(sample_pdf),
                "-o",
                str(out_cli),
                "--chapter",
                "01:1-2",
                "--max-size-mb",
                "1e-9",
            ]
        )

    # JSON 異常系
    empty_path = tmp_path / "empty.json"
    empty_path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="1 件以上の配列である必要があります"):
        chapter_splitter.main(["-i", str(sample_pdf), "-o", str(out_json), "-c", str(empty_path)])

    missing_key_path = tmp_path / "missing.json"
    missing_key_path.write_text(json.dumps([{"name": "01", "start": 1}]), encoding="utf-8")
    with pytest.raises(ValueError, match="name/start/end が不足しています"):
        chapter_splitter.main(
            ["-i", str(sample_pdf), "-o", str(out_json), "-c", str(missing_key_path)]
        )

    bad_entry_path = tmp_path / "bad_entry.json"
    bad_entry_path.write_text(json.dumps([123]), encoding="utf-8")
    with pytest.raises(TypeError, match="不正なチャプター定義形式です"):
        chapter_splitter.main(
            ["-i", str(sample_pdf), "-o", str(out_json), "-c", str(bad_entry_path)]
        )
