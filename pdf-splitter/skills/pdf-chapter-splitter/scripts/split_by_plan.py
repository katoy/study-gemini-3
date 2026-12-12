"""章の計画 (plan.json) に従って PDF を分割し、結果を検証する。"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from itertools import combinations
from pathlib import Path

BYTES_PER_MB = 1_000_000
# qpdf は警告だけのとき 3 を返す。出力自体は正常に作られる。
QPDF_OK_CODES = (0, 3)
# ファイル名に使えない文字は全角に置き換える。
UNSAFE_CHARS = str.maketrans({"/": "／", ":": "："})


class PlanError(Exception):
    """計画の内容、または分割の条件に問題がある。"""


@dataclass(frozen=True)
class Chapter:
    """1 つの章。ページはすべて PDF の物理ページ (1 始まり、両端を含む)。"""

    name: str
    start: int
    end: int
    sections: tuple[int, ...]


def run(*args: str | Path) -> str:
    """コマンドを実行して標準出力を返す。

    Raises:
        PlanError: コマンドが失敗した場合。
    """
    result = subprocess.run([str(a) for a in args], capture_output=True, text=True, check=False)
    ok_codes = QPDF_OK_CODES if args[0] == "qpdf" else (0,)
    if result.returncode not in ok_codes:
        raise PlanError(f"{args[0]} が失敗しました: {result.stderr.strip()}")
    return result.stdout


def count_pages(pdf: Path) -> int:
    """PDF のページ数を返す。"""
    return int(run("qpdf", "--show-npages", pdf))


def extract(src: Path, start: int, end: int, dest: Path) -> int:
    """src の start〜end ページを dest に書き出し、バイト数を返す。"""
    run("qpdf", src, "--pages", ".", f"{start}-{end}", "--", dest)
    return dest.stat().st_size


def load_chapters(plan_path: Path, total_pages: int) -> list[Chapter]:
    """計画を読み込み、終了ページを補って全ページを覆う章の一覧を返す。

    Raises:
        PlanError: 開始ページや節のページが不正な場合。
    """
    items = json.loads(plan_path.read_text(encoding="utf-8"))["chapters"]
    starts = [item["start"] for item in items]
    if not starts or starts[0] != 1:
        raise PlanError("最初の項目は start: 1 にしてください (前付も項目にする)")
    if starts != sorted(set(starts)) or starts[-1] > total_pages:
        raise PlanError(f"start は 1〜{total_pages} の昇順で、重複なしにしてください: {starts}")
    ends = [start - 1 for start in starts[1:]] + [total_pages]
    chapters = []
    for item, end in zip(items, ends, strict=True):
        sections = tuple(sorted(set(item.get("sections", []))))
        if any(not item["start"] < page <= end for page in sections):
            raise PlanError(f"「{item['name']}」の sections が章の範囲 {item['start']}-{end} の外です")
        chapters.append(Chapter(item["name"], item["start"], end, sections))
    return chapters


def choose_ranges(src: Path, chapter: Chapter, limit: int | None, work: Path) -> list[tuple[int, int]]:
    """章を上限以下に収める、最少個数かつ最大サイズが最小の分け方を返す。

    Raises:
        PlanError: 節の境界だけでは上限以下にできない場合。
    """
    if limit is None:
        return [(chapter.start, chapter.end)]
    sizes: dict[tuple[int, int], int] = {}

    def size(page_range: tuple[int, int]) -> int:
        if page_range not in sizes:
            sizes[page_range] = extract(src, *page_range, work / "candidate.pdf")
        return sizes[page_range]

    for cuts in range(len(chapter.sections) + 1):
        fitting = []
        for points in combinations(chapter.sections, cuts):
            firsts = (chapter.start, *points)
            lasts = (*(p - 1 for p in points), chapter.end)
            ranges = list(zip(firsts, lasts, strict=True))
            if all(size(r) <= limit for r in ranges):
                fitting.append((max(size(r) for r in ranges), ranges))
        if fitting:
            return min(fitting)[1]
    too_big = [f"{s}-{e}" for (s, e) in ranges if size((s, e)) > limit]
    raise PlanError(f"「{chapter.name}」は節の境界だけでは上限以下にできません。超過している範囲: {', '.join(too_big)}")


def verify(src: Path, part: Path, start: int, end: int, limit: int | None) -> list[str]:
    """書き出した PDF の問題点を返す。問題がなければ空のリスト。"""
    problems = []
    try:
        run("qpdf", "--check", part)
    except PlanError:
        problems.append("破損")
    if count_pages(part) != end - start + 1:
        problems.append("ページ数が不一致")
    if run("pdftotext", part, "-") != run("pdftotext", "-f", str(start), "-l", str(end), src, "-"):
        problems.append("テキストが不一致")
    if limit is not None and part.stat().st_size > limit:
        problems.append("上限超過")
    return problems


def delete_presplit_files(src: Path, out_dir: Path, starts: list[int]) -> None:
    """さらに細かく分割したページ範囲の、分割前のファイルを out_dir から削除する。

    src 自身と、src の該当ページと内容が一致しないファイルは残す。
    """
    for path in sorted(out_dir.glob("*.pdf")):
        match = re.fullmatch(r".+_(\d+)_(\d+)\.pdf", path.name)
        if match is None or path.samefile(src):
            continue
        start, end = int(match[1]), int(match[2])
        if not any(start < s <= end for s in starts):
            continue
        if verify(src, path, start, end, None):
            print(f"残した (元の PDF の {start}-{end} ページと一致しない) | {path.name}")
        else:
            path.unlink()
            print(f"削除 (分割前) | {path.name}")


def main(argv: list[str] | None = None) -> int:
    """コマンドラインから分割を実行し、終了コードを返す。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, help="分割する PDF")
    parser.add_argument("plan", type=Path, help="章の計画 (JSON)")
    parser.add_argument("out_dir", type=Path, help="出力先 (新規または空のフォルダ)")
    parser.add_argument("--limit-mb", type=float, help="1 ファイルの上限 (1 MB = 1,000,000 バイト)")
    parser.add_argument(
        "--resplit", action="store_true", help="分割済みの出力先で分割し直し、検証後に分割前のファイルを削除する"
    )
    args = parser.parse_args(argv)
    limit = None if args.limit_mb is None else int(args.limit_mb * BYTES_PER_MB)

    try:
        if not args.resplit and args.out_dir.exists() and any(args.out_dir.iterdir()):
            raise PlanError(f"出力先が空ではありません: {args.out_dir}")
        total = count_pages(args.pdf)
        chapters = load_chapters(args.plan, total)
        with tempfile.TemporaryDirectory() as work:
            # 全章の分け方が決まるまで、出力先には何も書かない。
            parts = [(c.name, s, e) for c in chapters for s, e in choose_ranges(args.pdf, c, limit, Path(work))]
        args.out_dir.mkdir(parents=True, exist_ok=True)
        failed = False
        for name, start, end in parts:
            dest = args.out_dir / f"{name.translate(UNSAFE_CHARS)}_{start}_{end}.pdf"
            # --resplit では、分け方が変わらない章のファイルが既にある。上書きせず検証だけする。
            size = dest.stat().st_size if dest.exists() else extract(args.pdf, start, end, dest)
            problems = verify(args.pdf, dest, start, end, limit)
            failed = failed or bool(problems)
            print(f"{'NG: ' + ', '.join(problems) if problems else 'OK'} | {size / BYTES_PER_MB:.1f} MB | {dest.name}")
        if args.resplit and not failed:
            delete_presplit_files(args.pdf, args.out_dir, [start for _, start, _ in parts])
    except PlanError as error:
        print(f"エラー: {error}", file=sys.stderr)
        return 1
    print(f"{len(parts)} ファイル、計 {sum(e - s + 1 for _, s, e in parts)} ページ / 元 {total} ページ")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
