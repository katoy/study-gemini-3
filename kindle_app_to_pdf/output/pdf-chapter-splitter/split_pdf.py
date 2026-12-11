#!/usr/bin/env python3
"""PDF をページ範囲ごとに分割するスクリプト。"""

from __future__ import annotations

import argparse
import io
import json
import math
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter

MAX_PDF_SIZE_BYTES = 20 * 1024 * 1024
_FORBIDDEN_NAME_CHARS = set('/\\:*?"<>|\x00\n\r\t')


def _validate_max_size_bytes(max_size_bytes: int) -> int:
    """サイズ上限の妥当性を検証する。"""
    if (
        isinstance(max_size_bytes, bool)
        or not isinstance(max_size_bytes, int)
        or max_size_bytes <= 0
    ):
        raise ValueError("max_size_bytes は 1 以上の整数である必要があります")
    return max_size_bytes


def _parse_page_number(value: Any, field_name: str) -> int:
    """ページ番号を 1 以上の整数へ変換する。"""
    if isinstance(value, bool):
        raise TypeError(f"{field_name} に真偽値は指定できません")
    if isinstance(value, float):
        raise ValueError(f"{field_name} は整数である必要があります: {value!r}")
    try:
        page_num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} は整数である必要があります: {value!r}") from exc
    if page_num < 1:
        raise ValueError(f"{field_name} は 1 以上である必要があります: {page_num}")
    return page_num


def _validate_page_range(reader: PdfReader, start_page: int, end_page: int) -> None:
    """ページ範囲が PDF の総ページ数内に収まっているか検証する。"""
    if end_page < start_page:
        raise ValueError("start_page は end_page 以下である必要があります")

    total_pdf_pages = len(reader.pages)
    if end_page > total_pdf_pages:
        raise ValueError(
            f"ページ範囲 {start_page}-{end_page} が PDF の総ページ数（1-{total_pdf_pages}）を超えています"
        )


def _validate_chapter_name(chapter_name: Any) -> str:
    """出力ファイル名に使うチャプター名の安全性を検証する。"""
    if not isinstance(chapter_name, str) or not chapter_name.strip():
        raise ValueError(f"チャプター名は空でない文字列である必要があります: {chapter_name!r}")
    if any(ch in _FORBIDDEN_NAME_CHARS for ch in chapter_name) or chapter_name in {".", ".."}:
        raise ValueError(
            f"チャプター名にパス区切りや不正な文字を含めることはできません: {chapter_name!r}"
        )
    return chapter_name


def _resolve_output_file(output_path: Path, filename: str) -> Path:
    """出力ファイルパスが出力ディレクトリ配下に収まることを検証して返す。"""
    resolved_dir = output_path.resolve()
    output_file = output_path / filename
    resolved_file = output_file.resolve()
    if not resolved_file.is_relative_to(resolved_dir):
        raise ValueError(f"出力先が許可ディレクトリ外を指しています: {output_file}")
    return output_file


def _render_pdf_bytes(reader: PdfReader, start_page: int, end_page: int) -> bytes:
    """指定ページ範囲を PDF 化したバイト列を返す。"""
    writer = PdfWriter()
    # ページインデックスは 0 ベースなので -1 する
    for page_num in range(start_page - 1, end_page):
        writer.add_page(reader.pages[page_num])

    with io.BytesIO() as buffer:
        writer.write(buffer)
        return buffer.getvalue()


def _plan_pdf_page_ranges(
    reader: PdfReader,
    start_page: int,
    end_page: int,
    max_size_bytes: int = MAX_PDF_SIZE_BYTES,
) -> list[tuple[int, int]]:
    """サイズ上限を超えないページ範囲の並びを貪欲＋二分探索で決める。"""
    if len(_render_pdf_bytes(reader, start_page, end_page)) <= max_size_bytes:
        return [(start_page, end_page)]

    ranges: list[tuple[int, int]] = []
    cur = start_page

    while cur <= end_page:
        lo = 1
        hi = end_page - cur + 1
        best_end: int | None = None

        while lo <= hi:
            mid = (lo + hi) // 2
            candidate_end = cur + mid - 1
            if len(_render_pdf_bytes(reader, cur, candidate_end)) <= max_size_bytes:
                best_end = candidate_end
                lo = mid + 1
            else:
                hi = mid - 1

        if best_end is None:
            raise ValueError(
                "1 ページごとに分割してもサイズ上限を超えるため、"
                f"{start_page}-{end_page} を {max_size_bytes} バイト以下にできません"
            )

        ranges.append((cur, best_end))
        cur = best_end + 1

    return ranges


def split_pdf(
    input_path: str,
    output_dir: str,
    chapters_list: Sequence[Sequence[Any]],
    max_size_bytes: int = MAX_PDF_SIZE_BYTES,
) -> None:
    """PDF をページ範囲ごとに分割する。

    Args:
        input_path: 入力 PDF ファイルのパス
        output_dir: 出力ディレクトリのパス
        chapters_list: チャプター名、開始ページ、終了ページのリスト [[name, start, end], ...]
        max_size_bytes: 1 ファイルあたりの上限サイズ
    """
    _validate_max_size_bytes(max_size_bytes)
    reader = PdfReader(input_path)
    output_path = Path(output_dir)

    seen_chapter_names: set[str] = set()
    validated_chapters: list[tuple[str, int, int]] = []

    for chapter_info in chapters_list:
        if len(chapter_info) != 3:
            raise ValueError(
                f"各チャプター定義は [章名, 開始ページ, 終了ページ] の 3 要素である必要があります: {chapter_info!r}"
            )
        raw_name, raw_start, raw_end = chapter_info
        chapter_name = _validate_chapter_name(raw_name)
        chapter_key = chapter_name.casefold()
        if chapter_key in seen_chapter_names:
            raise ValueError(f"チャプター名が重複しています: {chapter_name!r}")
        seen_chapter_names.add(chapter_key)

        start_page = _parse_page_number(raw_start, "start_page")
        end_page = _parse_page_number(raw_end, "end_page")
        _validate_page_range(reader, start_page, end_page)
        validated_chapters.append((chapter_name, start_page, end_page))

    # 全章の分割計画と出力ファイル名を先に確定し、衝突や超過があれば書き出し前に失敗させる
    planned_outputs: list[tuple[Path, int, int]] = []
    seen_filenames: set[str] = set()

    for chapter_name, start_page, end_page in validated_chapters:
        page_ranges = _plan_pdf_page_ranges(
            reader, start_page, end_page, max_size_bytes=max_size_bytes
        )
        if len(page_ranges) == 1:
            filenames = [f"{chapter_name}.pdf"]
        else:
            part_width = max(2, len(str(len(page_ranges))))
            filenames = [
                f"{chapter_name}_part{index:0{part_width}d}.pdf"
                for index in range(1, len(page_ranges) + 1)
            ]

        for filename, (range_start, range_end) in zip(filenames, page_ranges):
            filename_key = filename.casefold()
            if filename_key in seen_filenames:
                raise ValueError(f"出力ファイル名が重複しています: {filename!r}")
            seen_filenames.add(filename_key)
            output_file = _resolve_output_file(output_path, filename)
            planned_outputs.append((output_file, range_start, range_end))

    # 既存ファイルを誤って削除しないよう、出力ディレクトリは作成のみ行う
    output_path.mkdir(parents=True, exist_ok=True)
    for output_file, _, _ in planned_outputs:
        if output_file.exists():
            raise FileExistsError(f"出力先の PDF は既に存在します: {output_file}")

    for output_file, range_start, range_end in planned_outputs:
        pdf_bytes = _render_pdf_bytes(reader, range_start, range_end)
        with output_file.open("xb") as result:
            result.write(pdf_bytes)
        print(f"✓ {output_file.name} を作成しました（ページ {range_start}-{range_end}）")


def _parse_chapter_arg(spec: str) -> list[Any]:
    """`NAME:START-END` 形式の CLI チャプター指定を [name, start, end] へ変換する。"""
    if ":" not in spec:
        raise ValueError(f"チャプター指定は NAME:START-END 形式である必要があります: {spec!r}")
    name, page_range = spec.rsplit(":", 1)
    if "-" not in page_range:
        raise ValueError(f"ページ範囲は START-END 形式である必要があります: {spec!r}")
    start_str, end_str = page_range.split("-", 1)
    return [
        name,
        _parse_page_number(start_str, "start_page"),
        _parse_page_number(end_str, "end_page"),
    ]


def _load_chapters_file(chapters_path: Path) -> list[list[Any]]:
    """JSON ファイルからチャプター定義を読み込む。"""
    data = json.loads(chapters_path.read_text(encoding="utf-8"))
    if not isinstance(data, list) or not data:
        raise ValueError("チャプター JSON は 1 件以上の配列である必要があります")

    chapters: list[list[Any]] = []
    for entry in data:
        if isinstance(entry, dict):
            if not {"name", "start", "end"}.issubset(entry):
                raise ValueError(f"チャプター定義に name/start/end が不足しています: {entry!r}")
            chapters.append([entry["name"], entry["start"], entry["end"]])
        elif isinstance(entry, list):
            chapters.append(entry)
        else:
            raise TypeError(f"不正なチャプター定義形式です: {entry!r}")
    return chapters


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """CLI 引数を解析する。"""
    parser = argparse.ArgumentParser(
        description="PDF を章ごとのページ範囲・サイズ上限に従って分割します。"
    )
    parser.add_argument("-i", "--input", required=True, help="入力 PDF ファイルのパス")
    parser.add_argument("-o", "--output", required=True, help="分割後 PDF の出力ディレクトリ")
    chapter_group = parser.add_mutually_exclusive_group(required=True)
    chapter_group.add_argument(
        "-c",
        "--chapters",
        type=Path,
        help="チャプター定義 JSON ファイルのパス（[[name, start, end], ...] または [{name, start, end}, ...]）",
    )
    chapter_group.add_argument(
        "--chapter",
        action="append",
        metavar="NAME:START-END",
        help="チャプター指定（複数指定可。例: --chapter 00:1-12 --chapter 01:13-22）",
    )
    parser.add_argument(
        "--max-size-mb",
        type=float,
        default=MAX_PDF_SIZE_BYTES / (1024 * 1024),
        help="1 ファイルあたりの上限サイズ（MB、デフォルト: 20）",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI エントリポイント。"""
    args = parse_args(argv)
    if not math.isfinite(args.max_size_mb) or args.max_size_mb <= 0:
        raise ValueError("max-size-mb は正の有限数である必要があります")

    max_size_bytes = int(args.max_size_mb * 1024 * 1024)
    if max_size_bytes < 1:
        raise ValueError("max-size-mb が小さすぎるため 1 バイト以上を指定してください")

    if args.chapters is not None:
        chapters = _load_chapters_file(args.chapters)
    else:
        chapters = [_parse_chapter_arg(spec) for spec in args.chapter]

    split_pdf(args.input, args.output, chapters, max_size_bytes=max_size_bytes)
    print(f"\n完了。すべての PDF は {args.output}/ に保存されました。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
