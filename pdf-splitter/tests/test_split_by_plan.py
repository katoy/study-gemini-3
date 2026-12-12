"""split_by_plan.py のテスト。実際の qpdf と pdftotext を使う。"""

import json
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "skills/pdf-chapter-splitter/scripts"))
import split_by_plan as sbp

PAGE_BYTES = 100_000


def make_pdf(path: Path, pages: int) -> Path:
    """1 ページ約 100 KB で、ページごとに異なるテキストを持つ PDF を作る。"""
    rng = random.Random(0)
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for number in range(1, pages + 1):
        noise = "".join(rng.choices("0123456789abcdef", k=PAGE_BYTES * 2))
        content = f"BT /F1 24 Tf 72 700 Td (Page {number}) Tj ET\n%{noise}\n".encode()
        kids.append(f"{len(objects) + 1} 0 R")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {len(objects) + 2} 0 R"
            " /Resources << /Font << /F1 3 0 R >> >> >>".encode()
        )
        objects.append(f"<< /Length {len(content)} >>\nstream\n".encode() + content + b"endstream")
    objects[1] = f"<< /Type /Pages /Count {pages} /Kids [{' '.join(kids)}] >>".encode()
    data, offsets = b"%PDF-1.4\n", []
    for index, body in enumerate(objects, start=1):
        offsets.append(len(data))
        data += f"{index} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    data += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(data)
    return path


@pytest.fixture(scope="module")
def pdf(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """10 ページのテスト用 PDF。分割後とサイズを比べられるよう、qpdf で圧縮しておく。"""
    folder = tmp_path_factory.mktemp("src")
    sbp.extract(make_pdf(folder / "raw.pdf", 10), 1, 10, folder / "book.pdf")
    return folder / "book.pdf"


def write_plan(tmp_path: Path, chapters: list[dict[str, object]]) -> Path:
    """計画ファイルを作る。"""
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"chapters": chapters}, ensure_ascii=False), encoding="utf-8")
    return path


def names(out_dir: Path) -> set[str]:
    """出力されたファイル名の集合を返す。"""
    return {p.name for p in out_dir.iterdir()}


def test_main_splits_by_chapter(pdf: Path, tmp_path: Path) -> None:
    """上限なしでは章の数だけ分割し、使えない文字は全角に置き換える。"""
    plan = write_plan(tmp_path, [{"name": "前付", "start": 1}, {"name": "第1章 A/B:C", "start": 3, "sections": [5]}])
    assert sbp.main([str(pdf), str(plan), str(tmp_path / "out")]) == 0
    assert names(tmp_path / "out") == {"前付_1_2.pdf", "第1章 A／B：C_3_10.pdf"}


def test_main_splits_oversized_chapter_at_best_section(pdf: Path, tmp_path: Path) -> None:
    """最少の個数のうち、最大のファイルが最も小さくなる節で分ける。"""
    limit_mb = pdf.stat().st_size * 0.85 / sbp.BYTES_PER_MB
    plan = write_plan(tmp_path, [{"name": "章", "start": 1, "sections": [3, 6, 9]}])
    assert sbp.main([str(pdf), str(plan), str(tmp_path / "out"), "--limit-mb", str(limit_mb)]) == 0
    assert names(tmp_path / "out") == {"章_1_5.pdf", "章_6_10.pdf"}


def test_main_reports_unsplittable_chapter_without_output(
    pdf: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """節の境界で収まらなければ、何も書き出さずに超過範囲を示す。"""
    limit_mb = pdf.stat().st_size * 0.35 / sbp.BYTES_PER_MB
    plan = write_plan(tmp_path, [{"name": "章", "start": 1, "sections": [3]}])
    assert sbp.main([str(pdf), str(plan), str(tmp_path / "out"), "--limit-mb", str(limit_mb)]) == 1
    assert "超過している範囲: 3-10" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_main_refuses_non_empty_output(pdf: Path, tmp_path: Path) -> None:
    """空でない出力先には書き込まない。"""
    out = tmp_path / "out"
    out.mkdir()
    (out / "keep.txt").write_text("x")
    plan = write_plan(tmp_path, [{"name": "章", "start": 1}])
    assert sbp.main([str(pdf), str(plan), str(out)]) == 1
    assert names(out) == {"keep.txt"}


def resplit_args(src: Path, tmp_path: Path) -> list[str]:
    """3-10 ページの章を 2 つに分け直す引数を返す。"""
    plan = write_plan(tmp_path, [{"name": "前付", "start": 1}, {"name": "章", "start": 3, "sections": [7]}])
    limit_mb = src.stat().st_size * 0.6 / sbp.BYTES_PER_MB
    return [str(src), str(plan), str(tmp_path / "out"), "--limit-mb", str(limit_mb), "--resplit"]


def test_main_resplit_deletes_presplit_file(pdf: Path, tmp_path: Path) -> None:
    """分割し直した章の分割前のファイルだけを削除する。"""
    args = resplit_args(pdf, tmp_path)
    assert sbp.main(args[:3]) == 0
    assert names(tmp_path / "out") == {"前付_1_2.pdf", "章_3_10.pdf"}
    assert sbp.main(args) == 0
    assert names(tmp_path / "out") == {"前付_1_2.pdf", "章_3_6.pdf", "章_7_10.pdf"}


def test_main_resplit_keeps_presplit_file_when_verification_fails(
    pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """新しいファイルの検証に失敗したら、分割前のファイルを残す。"""
    args = resplit_args(pdf, tmp_path)
    assert sbp.main(args[:3]) == 0
    monkeypatch.setattr(sbp, "verify", lambda *_: ["テキストが不一致"])
    assert sbp.main(args) == 1
    assert "章_3_10.pdf" in names(tmp_path / "out")


def test_main_resplit_keeps_source_and_unrelated_files(
    pdf: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """元の PDF、内容の異なる PDF、ほかのファイルは削除しない。"""
    out = tmp_path / "out"
    out.mkdir()
    source = out / "book_1_10.pdf"
    source.write_bytes(pdf.read_bytes())
    sbp.extract(pdf, 1, 8, out / "別の本_3_10.pdf")
    (out / "memo.txt").write_text("x")
    assert sbp.main(resplit_args(source, tmp_path)) == 0
    kept = {"book_1_10.pdf", "別の本_3_10.pdf", "memo.txt"}
    assert names(out) == kept | {"前付_1_2.pdf", "章_3_6.pdf", "章_7_10.pdf"}
    assert "別の本_3_10.pdf" in capsys.readouterr().out


def test_main_returns_error_when_verification_fails(
    pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """検証で問題が見つかれば NG を表示し、終了コード 1 を返す。"""
    monkeypatch.setattr(sbp, "verify", lambda *_: ["テキストが不一致"])
    plan = write_plan(tmp_path, [{"name": "章", "start": 1}])
    assert sbp.main([str(pdf), str(plan), str(tmp_path / "out")]) == 1
    assert "NG: テキストが不一致" in capsys.readouterr().out


@pytest.mark.parametrize(
    "chapters",
    [
        [],
        [{"name": "章", "start": 2}],
        [{"name": "a", "start": 1}, {"name": "b", "start": 5}, {"name": "c", "start": 4}],
        [{"name": "a", "start": 1}, {"name": "b", "start": 11}],
        [{"name": "a", "start": 1, "sections": [5]}, {"name": "b", "start": 5}],
    ],
)
def test_load_chapters_rejects_invalid_plan(tmp_path: Path, chapters: list[dict[str, object]]) -> None:
    """空、1 以外の開始、逆順、範囲外の計画を拒否する。"""
    with pytest.raises(sbp.PlanError):
        sbp.load_chapters(write_plan(tmp_path, chapters), 10)


def test_verify_detects_problems(pdf: Path, tmp_path: Path) -> None:
    """ページ数、テキスト、上限の問題を検出する。"""
    part = tmp_path / "part.pdf"
    sbp.extract(pdf, 1, 2, part)
    assert sbp.verify(pdf, part, 1, 2, None) == []
    assert sbp.verify(pdf, part, 3, 5, 1) == ["ページ数が不一致", "テキストが不一致", "上限超過"]


def test_verify_detects_corruption(pdf: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """qpdf --check が失敗したら破損として報告する。"""
    part = tmp_path / "part.pdf"
    sbp.extract(pdf, 1, 2, part)
    original = sbp.run

    def fail_check(*args: str | Path) -> str:
        if "--check" in args:
            raise sbp.PlanError("壊れています")
        return original(*args)

    monkeypatch.setattr(sbp, "run", fail_check)
    assert sbp.verify(pdf, part, 1, 2, None) == ["破損"]


def test_run_raises_on_failure(tmp_path: Path) -> None:
    """コマンドの失敗を例外にする。"""
    with pytest.raises(sbp.PlanError, match="qpdf が失敗しました"):
        sbp.count_pages(tmp_path / "missing.pdf")
