#!/usr/bin/env python3
# /// script
# requires-python = ">=3.12"
# dependencies = [
#     "pypdf",
# ]
# ///
"""
PDF 分割スクリプト
フォルダ内のすべての PDF を NDLOCR-Lite (または ocrmypdf) で OCR 処理し、20MB 以下に分割します。
"""

import argparse
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path

import pdf_utils
from pypdf import PdfReader, PdfWriter

MAX_SIZE_MB = 20


def _write_range(reader: PdfReader, start: int, end: int, output_dir: Path) -> list[Path]:
    """0-based のページ範囲を実サイズで二分し、20 MB 以下のファイルを返す。"""
    path = output_dir / f"p{start + 1}-{end}.pdf"
    writer = PdfWriter()
    for page_num in range(start, end):
        writer.add_page(reader.pages[page_num])
    with path.open("wb") as output_file:
        writer.write(output_file)
    if pdf_utils.get_file_size_mb(path) <= MAX_SIZE_MB:
        return [path]
    if end - start == 1:
        raise ValueError(f"1ページが{MAX_SIZE_MB}MBを超えています: {start + 1}ページ")
    path.unlink()
    mid = (start + end) // 2
    return [*_write_range(reader, start, mid, output_dir), *_write_range(reader, mid, end, output_dir)]


def _remove_obsolete_outputs(output_dir: Path, base_filename: str, current: list[Path], source: Path) -> None:
    stem = Path(base_filename).stem
    current_paths = {path.resolve() for path in current}
    for path in output_dir.iterdir():
        if (
            (path.name == base_filename or re.fullmatch(rf"{re.escape(stem)}_part\d+\.pdf", path.name))
            and path.resolve() not in current_paths
            and path.resolve() != source.resolve()
            and path.is_file()
        ):
            path.unlink()


def split_pdf(pdf_path: str, output_dir: str, base_filename: str) -> list[str]:
    """
    PDF を分割します。
    各パートがなるべく同じページ数になるように分割します。
    """
    try:
        output_dir_path = Path(output_dir)
        output_dir_path.mkdir(parents=True, exist_ok=True)
        file_size_mb = pdf_utils.get_file_size_mb(pdf_path)
        page_count = pdf_utils.get_page_count(pdf_path)

        if page_count == 0:
            print(f"⚠️  スキップ: {base_filename} (ページ数を取得できません)")
            return []

        # 分割数を計算
        num_parts = min(page_count, max(1, math.ceil(file_size_mb / MAX_SIZE_MB)))

        if file_size_mb <= MAX_SIZE_MB:
            # 20MB 以下なのでコピーするだけ
            output_path = os.path.join(output_dir, base_filename)
            shutil.copy2(pdf_path, output_path)
            _remove_obsolete_outputs(output_dir_path, base_filename, [Path(output_path)], Path(pdf_path))
            print(f"✓ コピー: {base_filename} ({file_size_mb:.2f} MB)")
            return [output_path]

        # 分割処理
        print(f"📄 分割中: {base_filename}")
        print(f"   ファイルサイズ: {file_size_mb:.2f} MB")
        print(f"   ページ数: {page_count}")
        print(f"   分割数: {num_parts} 個に分割")

        reader = PdfReader(pdf_path)
        pages_per_part = max(1, math.ceil(page_count / num_parts))

        output_files = []
        with tempfile.TemporaryDirectory(prefix=".split-", dir=output_dir_path) as temp_dir:
            staged = []
            for part_num in range(num_parts):
                start_page = part_num * pages_per_part
                end_page = min((part_num + 1) * pages_per_part, page_count)
                if start_page >= page_count:
                    break
                staged.extend(_write_range(reader, start_page, end_page, Path(temp_dir)))

            for part_num, staged_path in enumerate(staged, start=1):
                output_filename = f"{Path(base_filename).stem}_part{part_num}.pdf"
                output_path = output_dir_path / output_filename
                staged_path.replace(output_path)
                output_files.append(output_path)
                print(f"   ✓ {output_filename} ({pdf_utils.get_file_size_mb(output_path):.2f} MB)")

        _remove_obsolete_outputs(output_dir_path, base_filename, output_files, Path(pdf_path))

        return [str(path) for path in output_files]

    except Exception as e:  # noqa: BLE001
        print(f"❌ エラー: {base_filename} の分割に失敗しました: {e}", file=sys.stderr)
        return []


def process_folder(folder_path: str | Path, ocr_engine: str = pdf_utils.DEFAULT_OCR_ENGINE) -> None:
    """
    フォルダ内のすべての PDF を処理します。
    ocr_engine は "ndlocr" (NDLOCR-Lite) または "tesseract" (ocrmypdf) です。
    """
    folder = Path(folder_path).resolve()

    if not folder.exists():
        print(f"❌ エラー: フォルダが見つかりません: {folder}")
        sys.exit(1)

    if not folder.is_dir():
        print(f"❌ エラー: これはフォルダではありません: {folder}")
        sys.exit(1)

    if not pdf_utils.ensure_ocr_engine_available(ocr_engine):
        if ocr_engine == "tesseract":
            print("❌ エラー: ocrmypdf がインストールされていません。'brew install ocrmypdf' 等を実行してください。", file=sys.stderr)
        else:
            print(f"❌ エラー: NDLOCR-Lite が見つかりません。ndl-lab/ndlocr-lite を clone して {pdf_utils.NDLOCR_DIR_ENV} を設定してください（uv も必要です）。", file=sys.stderr)
        sys.exit(1)


    # PDF ファイルを検出 (split_output 配下のファイルは除外)
    pdf_files = sorted([p for p in folder.glob("*.pdf") if p.parent == folder])

    if not pdf_files:
        print(f"⚠️  PDF ファイルが見つかりません: {folder}")
        return

    print(f"📁 フォルダ: {folder}")
    print(f"📄 対象 PDF ファイル数: {len(pdf_files)}\n")

    # 出力フォルダを作成
    output_dir = folder / "split_output"
    output_dir.mkdir(exist_ok=True)
    print(f"📁 出力フォルダ: {output_dir}\n")

    # 各 PDF を処理
    total_files = 0
    total_parts = 0
    failed_files = []

    for pdf_file in pdf_files:
        base_filename = pdf_file.name
        print(f"\n--- 処理開始: {base_filename} ---")
        
        # 1. まず OCR 処理を行う
        ocr_temp_pdf = output_dir / f"{pdf_file.stem}_ocr_temp.pdf"
        ocr_success = pdf_utils.run_ocr(pdf_file, ocr_temp_pdf, engine=ocr_engine, cache=False)
        
        if ocr_success:
            try:
                # 2. OCR済みPDFを分割対象として処理する
                result = split_pdf(str(ocr_temp_pdf), str(output_dir), base_filename)
            finally:
                # 一時ファイルを確実に削除
                if ocr_temp_pdf.exists():
                    ocr_temp_pdf.unlink()

            if result:
                total_files += 1
                total_parts += len(result)
            else:
                failed_files.append(base_filename)
        else:
            print(f"❌ {base_filename} のOCR処理に失敗したため、分割処理をスキップします。")
            failed_files.append(base_filename)
            ocr_temp_pdf.unlink(missing_ok=True)

    # 結果をサマリー
    print(f"\n{'='*50}")
    print("✅ 処理完了")
    print(f"   処理済みファイル: {total_files}")
    print(f"   出力ファイル: {total_parts}")
    print(f"   出力先: {output_dir}")
    print(f"   失敗ファイル: {', '.join(failed_files) if failed_files else 'なし'}")
    print(f"{'='*50}")
    if failed_files:
        sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder_path", help="PDF を含むフォルダのパス")
    parser.add_argument("--ocr-engine", choices=pdf_utils.OCR_ENGINES, default=pdf_utils.DEFAULT_OCR_ENGINE,
                        help="OCR エンジン (ndlocr: NDLOCR-Lite, tesseract: ocrmypdf)")
    args = parser.parse_args()
    process_folder(args.folder_path, args.ocr_engine)
