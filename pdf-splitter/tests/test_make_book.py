"""評価用サンプル本のテスト。評価の正解が、正しい計画で分割した結果と一致することを確かめる。"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT / "skills/pdf-chapter-splitter/scripts"))
sys.path.insert(0, str(ROOT / "evals"))
import make_book
import split_by_plan as sbp


def test_make_book_matches_eval_answers(tmp_path: Path) -> None:
    """目次どおりの計画で 1 MB 以下に分割すると、split-by-toc の採点基準と同じページ範囲になる。"""
    book = tmp_path / "book.pdf"
    make_book.make_book(book)
    plan = tmp_path / "plan.json"
    chapters = [
        {"name": "Front Matter", "start": 1},
        {"name": "Chapter 1", "start": 5, "sections": [6, 8]},
        {"name": "Chapter 2", "start": 11, "sections": [12, 15, 19]},
        {"name": "Chapter 3", "start": 24, "sections": [25, 27]},
        {"name": "Index", "start": 30},
    ]
    plan.write_text(json.dumps({"chapters": chapters}), encoding="utf-8")
    assert sbp.main([str(book), str(plan), str(tmp_path / "out"), "--limit-mb", "1"]) == 0
    actual = {re.sub(r"^.*?(_\d+_\d+\.pdf)$", r"\1", path.name) for path in (tmp_path / "out").iterdir()}
    case = (ROOT / "evals/split-by-toc/case.yaml").read_text(encoding="utf-8")
    assert actual == set(re.findall(r"chapters/\*(_\d+_\d+\.pdf)", case))


def test_make_book_has_no_text_layer(tmp_path: Path) -> None:
    """テキスト層がなく、目次を画像で読むしかないことを確かめる。"""
    make_book.make_book(tmp_path / "book.pdf")
    text = subprocess.run(["pdftotext", tmp_path / "book.pdf", "-"], capture_output=True, text=True, check=True).stdout
    assert text.strip() == ""
