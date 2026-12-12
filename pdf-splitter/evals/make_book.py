"""評価用のサンプル本を作る。

架空の園芸書で、31 ページすべてが画像だけのページ (テキスト層なし)。
目次のページ番号と PDF の物理ページの差は、途中にページ番号のない口絵が入るため 4 から 5 に変わる。
"""

import random
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

DPI = 80
IMAGE_SIZE = (680, 880)
# 1 ページを約 100 KB にそろえ、1 MB の上限で第 2 章だけが超過するようにする。
PAGE_BYTES = 100_000
FILLER = "Healthy plants begin with patient work, good light and steady care."

# (見出し, 印字ページ番号)。番号のないページは None。
Page = tuple[list[str], int | None]

TOC = [
    "Contents",
    "Chapter 1  Preparing the Soil ........ 1",
    "    1.1  Testing the Soil ............. 2",
    "    1.2  Making Compost ............... 4",
    "Chapter 2  Growing Vegetables ........ 7",
    "    2.1  Sowing Seeds ................. 8",
    "    2.2  Watering .................... 11",
    "    2.3  Pest Control ................ 14",
    "Chapter 3  Harvest and Storage ...... 19",
    "    3.1  Picking at the Right Time ... 20",
    "    3.2  Keeping Food Fresh .......... 22",
    "Index ............................... 25",
]
# 印字ページ番号 → そのページの先頭にある見出し
HEADINGS = {
    1: "Chapter 1|Preparing the Soil",
    2: "1.1  Testing the Soil",
    4: "1.2  Making Compost",
    7: "Chapter 2|Growing Vegetables",
    8: "2.1  Sowing Seeds",
    11: "2.2  Watering",
    14: "2.3  Pest Control",
    19: "Chapter 3|Harvest and Storage",
    20: "3.1  Picking at the Right Time",
    22: "3.2  Keeping Food Fresh",
    25: "Index",
}
LAST_NUMBER = 26
# このページ番号の後に、番号のない口絵を 1 ページ入れる。
PLATE_AFTER = 13


def book_pages() -> list[Page]:
    """全ページの内容を物理ページの順に返す。"""
    pages: list[Page] = [
        (["The Small Garden Handbook"], None),
        (["Notice", FILLER], None),
        (TOC, None),
        (["About This Book", *[FILLER] * 12], None),
    ]
    for number in range(1, LAST_NUMBER + 1):
        heading = HEADINGS.get(number, "")
        is_door = heading.startswith("Chapter")
        pages.append((heading.split("|") if is_door else [heading, *[FILLER] * 20], number))
        if number == PLATE_AFTER:
            pages.append((["[ Color plate: a garden in summer ]"], None))
    return pages


def write_pdf(path: Path, pages: list[tuple[bytes, bytes]], shared: bytes) -> None:
    """(リソース, 圧縮済みの描画内容) の一覧から PDF を書く。shared は共有オブジェクト 3 番。"""
    kids = " ".join(f"{4 + i * 2} 0 R" for i in range(len(pages)))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Count {len(pages)} /Kids [{kids}] >>".encode(),
        shared,
    ]
    extras: list[bytes] = []
    for index, (resource, content) in enumerate(pages):
        if resource:
            extras.append(resource)
            xobject = f"/XObject << /Im0 {3 + len(pages) * 2 + len(extras)} 0 R >>"
        else:
            xobject = ""
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {5 + index * 2} 0 R"
            f" /Resources << /Font << /F1 3 0 R >> {xobject} >> >>".encode()
        )
        objects.append(f"<< /Length {len(content)} /Filter /FlateDecode >>\nstream\n".encode() + content + b"\nendstream")
    data, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects + extras, start=1):
        offsets.append(len(data))
        data += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(data)
    data += f"xref\n0 {len(offsets) + 1}\n0000000000 65535 f \n".encode()
    data += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    data += f"trailer\n<< /Size {len(offsets) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(data)


def text_content(page: Page) -> bytes:
    """ページの文字を描く PDF の命令を返す。"""
    lines, number = page
    parts = [f"BT /F1 22 Tf 72 690 Td ({lines[0]}) Tj ET"]
    parts += [f"BT /F1 13 Tf 72 {650 - i * 26} Td ({line}) Tj ET" for i, line in enumerate(lines[1:])]
    if number is not None:
        parts.append(f"BT /F1 12 Tf 300 40 Td ({number}) Tj ET")
    return zlib.compress("\n".join(parts).encode())


def make_book(path: Path) -> None:
    """サンプル本を path に書き出す。"""
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>"
    rng = random.Random(0)
    with tempfile.TemporaryDirectory() as work:
        text_pdf = Path(work, "text.pdf")
        write_pdf(text_pdf, [(b"", text_content(page)) for page in book_pages()], font)
        subprocess.run(["pdftoppm", "-r", str(DPI), "-jpeg", text_pdf, Path(work, "p")], check=True)
        pages = []
        for image in sorted(Path(work).glob("p-*.jpg")):
            jpeg = image.read_bytes()
            width, height = IMAGE_SIZE
            resource = (
                f"<< /Type /XObject /Subtype /Image /Width {width} /Height {height} /ColorSpace /DeviceRGB"
                f" /BitsPerComponent 8 /Filter /DCTDecode /Length {len(jpeg)} >>\nstream\n".encode()
                + jpeg
                + b"\nendstream"
            )
            # コメントとして乱数を入れ、サイズをそろえる。表示には影響しない。
            noise = rng.randbytes(PAGE_BYTES - len(jpeg)).translate(bytes.maketrans(b"\r\n", b"  "))
            pages.append((resource, zlib.compress(b"q 612 0 0 792 0 0 cm /Im0 Do Q\n%" + noise)))
        write_pdf(path, pages, font)


if __name__ == "__main__":
    make_book(Path(sys.argv[1]))
