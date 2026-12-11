"""
スクリーンショット画像から PDF を生成するモジュール。
img2pdf を使用して、画像を劣化させることなく PDF に結合します。
"""

from collections.abc import Sequence
import logging
from pathlib import Path
import shutil
import tempfile

import img2pdf  # type: ignore

logger = logging.getLogger(__name__)


def make_pdf(
    screenshots: Sequence[str | Path],
    output_path: str | Path,
) -> None:
    """
    スクリーンショット画像から PDF を生成します。

    Args:
        screenshots:  画像ファイルパス（str または Path）のリスト（ページ順）
        output_path:  出力する PDF の保存先パス
    """
    if not screenshots:
        raise ValueError("スクリーンショットが 0 枚です。")

    screenshot_paths = [str(p) for p in screenshots]

    output_file = Path(output_path)
    output_file.parent.mkdir(parents=True, exist_ok=True)
    if output_file.exists():
        raise FileExistsError(f"出力先の PDF は既に存在します: {output_file}")

    logger.info(f"画像を PDF に結合中 ({len(screenshots)} ページ)...")

    try:
        with tempfile.NamedTemporaryFile(mode="w+b", suffix=".pdf", dir=output_file.parent) as temp:
            img2pdf.convert(screenshot_paths, outputstream=temp)
            temp.flush()
            temp.seek(0)
            created_output = False
            try:
                with output_file.open("xb") as result:
                    created_output = True
                    shutil.copyfileobj(temp, result)
            except Exception:
                if created_output:
                    output_file.unlink(missing_ok=True)
                raise
    except Exception as e:
        logger.error(f"PDF 結合中にエラーが発生しました: {e}")
        raise

    if output_file.exists():
        size_mb = output_file.stat().st_size / 1_048_576
        logger.info(f"PDF 生成完了: {output_path} ({size_mb:.1f} MB)")
