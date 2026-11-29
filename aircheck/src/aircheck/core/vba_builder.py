"""Pure-Python MS-OVBA (vbaProject.bin) and OOXML Form Control Button builder.

Generates a spec-compliant OLE2/MS-OVBA `vbaProject.bin` from plain VBA source
code and embeds both the VBA project and a Form Control button on the first
worksheet of an openpyxl-generated workbook to produce a `.xlsm` file.
"""

from __future__ import annotations

import re
import struct
import zipfile
from html import escape as xml_escape
from pathlib import Path

_SECTOR_SIZE = 512
_MINI_SECTOR_SIZE = 64
_MINI_STREAM_CUTOFF = 4096
_ENDOFCHAIN = 0xFFFFFFFE
_FREESECT = 0xFFFFFFFF
_FATSECT = 0xFFFFFFFD
_NOSTREAM = 0xFFFFFFFF

_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_VBA_REL_TYPE = "http://schemas.microsoft.com/office/2006/relationships/vbaProject"
_VML_REL_TYPE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/vmlDrawing"


def _copy_token_help(decompressed_offset: int) -> tuple[int, int]:
    """Return (bit_count, max_length) for MS-OVBA CopyToken at ``decompressed_offset``."""
    bit_count = 4
    while (1 << bit_count) < decompressed_offset:
        bit_count += 1
    length_mask = 0xFFFF >> bit_count
    max_length = length_mask + 3
    return bit_count, max_length


def _compress_chunk(chunk: bytes) -> bytes:
    """Compress a single <=4096-byte chunk per MS-OVBA 2.4.1.3.7."""
    n = len(chunk)
    body = bytearray()
    pos = 0
    while pos < n:
        flag_pos = len(body)
        body.append(0)
        flags = 0
        for bit in range(8):
            if pos >= n:
                break
            best_len = 0
            best_off = 0
            if pos > 0:
                bit_count, max_len = _copy_token_help(pos)
                max_len = min(max_len, n - pos)
                if max_len >= 3:
                    # Search backwards for longest match of length >= 3
                    window_start = max(0, pos - (1 << bit_count))
                    needle = chunk[pos : pos + 3]
                    cand = chunk.rfind(needle, window_start, pos)
                    while cand != -1:
                        match_len = 3
                        while match_len < max_len and chunk[cand + match_len] == chunk[pos + match_len]:
                            match_len += 1
                        if match_len > best_len:
                            best_len = match_len
                            best_off = pos - cand
                            if best_len == max_len:
                                break
                        cand = chunk.rfind(needle, window_start, cand)
            if best_len >= 3:
                bit_count, _ = _copy_token_help(pos)
                token = ((best_off - 1) << (16 - bit_count)) | (best_len - 3)
                body.extend(struct.pack("<H", token))
                flags |= 1 << bit
                pos += best_len
            else:
                body.append(chunk[pos])
                pos += 1
        body[flag_pos] = flags
        if len(body) > 4096:
            # Fallback to raw (uncompressed) chunk (MS-OVBA 2.4.1.1.5)
            raw = chunk if len(chunk) == 4096 else chunk.ljust(4096, b"\x00")
            return struct.pack("<H", 0x3FFF) + raw
    header = (len(body) - 1) | 0xB000
    return struct.pack("<H", header) + bytes(body)


def ovba_compress(data: bytes) -> bytes:
    """Compress raw bytes using the MS-OVBA 2.4.1 compressed container format."""
    out = bytearray([0x01])
    pos = 0
    total = len(data)
    while pos < total:
        chunk = data[pos : pos + 4096]
        pos += len(chunk)
        out.extend(_compress_chunk(chunk))
    return bytes(out)


def _build_cfb(entries: list[tuple[str, int, bytes, list[int]]]) -> bytes:
    """Build an OLE2 Compound File Binary Format (v3, 512-byte sectors) image.

    Each entry is ``(name, obj_type, data, child_indices)`` where ``obj_type``
    is 5 (Root Storage), 1 (Storage), or 2 (Stream).
    """
    mini_stream = bytearray()
    mini_fat: list[int] = []
    stream_start: dict[int, int] = {}

    for idx, (_name, obj_type, data, _children) in enumerate(entries):
        if obj_type == 2 and 0 < len(data) < _MINI_STREAM_CUTOFF:
            start_mini = len(mini_fat)
            stream_start[idx] = start_mini
            n_mini = (len(data) + _MINI_SECTOR_SIZE - 1) // _MINI_SECTOR_SIZE
            for i in range(n_mini):
                mini_fat.append(start_mini + i + 1 if i + 1 < n_mini else _ENDOFCHAIN)
            mini_stream.extend(data)
            rem = len(data) % _MINI_SECTOR_SIZE
            if rem:
                mini_stream.extend(b"\x00" * (_MINI_SECTOR_SIZE - rem))
        elif obj_type == 2 and len(data) == 0:
            stream_start[idx] = _ENDOFCHAIN

    sectors: list[bytes] = []
    fat: list[int] = []

    def alloc_chain(blob: bytes) -> int:
        if not blob:
            return _ENDOFCHAIN
        start = len(sectors)
        n_sec = (len(blob) + _SECTOR_SIZE - 1) // _SECTOR_SIZE
        for i in range(n_sec):
            chunk = blob[i * _SECTOR_SIZE : (i + 1) * _SECTOR_SIZE]
            if len(chunk) < _SECTOR_SIZE:
                chunk += b"\x00" * (_SECTOR_SIZE - len(chunk))
            sectors.append(chunk)
            fat.append(start + i + 1 if i + 1 < n_sec else _ENDOFCHAIN)
        return start

    mini_stream_start = alloc_chain(bytes(mini_stream))

    mini_fat_bytes = b"".join(struct.pack("<I", x) for x in mini_fat)
    if mini_fat_bytes:
        rem = len(mini_fat_bytes) % _SECTOR_SIZE
        if rem:
            mini_fat_bytes += struct.pack("<I", _FREESECT) * ((_SECTOR_SIZE - rem) // 4)
    mini_fat_start = alloc_chain(mini_fat_bytes)
    num_mini_fat_sectors = len(mini_fat_bytes) // _SECTOR_SIZE

    for idx, (_name, obj_type, data, _children) in enumerate(entries):
        if obj_type == 2 and len(data) >= _MINI_STREAM_CUTOFF:
            stream_start[idx] = alloc_chain(data)

    left_sib = [_NOSTREAM] * len(entries)
    right_sib = [_NOSTREAM] * len(entries)
    child_root = [_NOSTREAM] * len(entries)

    def _cfb_sort_key(i: int) -> tuple[int, str]:
        nm = entries[i][0].upper()
        return (len(nm), nm)

    def _build_bst(indices: list[int]) -> int:
        if not indices:
            return _NOSTREAM
        mid = len(indices) // 2
        node = indices[mid]
        left_sib[node] = _build_bst(indices[:mid])
        right_sib[node] = _build_bst(indices[mid + 1 :])
        return node

    for idx, (_name, _obj_type, _data, children) in enumerate(entries):
        if children:
            child_root[idx] = _build_bst(sorted(children, key=_cfb_sort_key))

    dir_bytes = bytearray()
    for idx, (name, obj_type, data, _children) in enumerate(entries):
        name_u16 = (name + "\x00").encode("utf-16le")
        name_buf = name_u16.ljust(64, b"\x00")
        start_sec = (
            mini_stream_start
            if obj_type == 5
            else (stream_start.get(idx, 0) if obj_type == 2 else 0)
        )
        size = len(mini_stream) if obj_type == 5 else (len(data) if obj_type == 2 else 0)
        dir_bytes.extend(
            struct.pack(
                "<64sHBBIII16sIQQIQ",
                name_buf,
                len(name_u16),
                obj_type,
                1,  # Black node
                left_sib[idx],
                right_sib[idx],
                child_root[idx],
                b"\x00" * 16,
                0,
                0,
                0,
                start_sec,
                size,
            )
        )
    while len(dir_bytes) % _SECTOR_SIZE != 0:
        dir_bytes.extend(b"\x00" * 128)
    dir_start = alloc_chain(bytes(dir_bytes))

    num_fat_sectors = 1
    while True:
        needed = (len(fat) + num_fat_sectors + 127) // 128
        if needed == num_fat_sectors:
            break
        num_fat_sectors = needed

    fat_start = len(sectors)
    fat_sector_ids = list(range(fat_start, fat_start + num_fat_sectors))
    for _ in range(num_fat_sectors):
        fat.append(_FATSECT)
    while len(fat) < num_fat_sectors * 128:
        fat.append(_FREESECT)

    for i in range(num_fat_sectors):
        chunk = fat[i * 128 : (i + 1) * 128]
        sectors.append(b"".join(struct.pack("<I", x) for x in chunk))

    if len(fat_sector_ids) > 109:
        raise ValueError(f"CFBv3 DIFAT 上限 (109) を超過しました: {len(fat_sector_ids)}")
    difat = fat_sector_ids + [_FREESECT] * (109 - len(fat_sector_ids))
    hdr = bytearray()
    hdr.extend(b"\xD0\xCF\x11\xE0\xA1\xB1\x1A\xE1")
    hdr.extend(b"\x00" * 16)
    hdr.extend(struct.pack("<HHHHHH", 0x003E, 0x0003, 0xFFFE, 9, 6, 0))
    hdr.extend(b"\x00" * 4)
    hdr.extend(struct.pack("<I", 0))
    hdr.extend(struct.pack("<I", num_fat_sectors))
    hdr.extend(struct.pack("<I", dir_start))
    hdr.extend(struct.pack("<I", 0))
    hdr.extend(struct.pack("<I", _MINI_STREAM_CUTOFF))
    hdr.extend(struct.pack("<I", mini_fat_start if num_mini_fat_sectors else _ENDOFCHAIN))
    hdr.extend(struct.pack("<I", num_mini_fat_sectors))
    hdr.extend(struct.pack("<I", _ENDOFCHAIN))
    hdr.extend(struct.pack("<I", 0))
    for x in difat:
        hdr.extend(struct.pack("<I", x))
    return bytes(hdr) + b"".join(sectors)


def _dir_rec(rec_id: int, data: bytes) -> bytes:
    return struct.pack("<HI", rec_id, len(data)) + data


def _ref_registered(name: str, libid: str, encoding: str) -> bytes:
    out = bytearray()
    out.extend(_dir_rec(0x0016, name.encode(encoding)))
    out.extend(_dir_rec(0x003E, name.encode("utf-16le")))
    lib_bytes = libid.encode(encoding)
    reg_body = struct.pack("<I", len(lib_bytes)) + lib_bytes + struct.pack("<IH", 0, 0)
    out.extend(_dir_rec(0x000D, reg_body))
    return bytes(out)


def _validate_vba_identifier(value: str, label: str) -> None:
    if not value or not value.isascii() or not (value[0].isalpha() or value[0] == "_"):
        raise ValueError(f"不正な VBA {label} です: {value!r}")
    if not all(ch.isalnum() or ch == "_" for ch in value) or len(value) > 31:
        raise ValueError(f"不正な VBA {label} です: {value!r}")


def build_vba_project_bin(
    module_name: str,
    vba_source: str,
    *,
    project_name: str = "VBAProject",
) -> bytes:
    """Compile VBA source text into a `vbaProject.bin` OLE2 container.

    Uses empty PerformanceCache (TextOffset = 0) so Excel compiles the source
    on open across both macOS and Windows (32-bit/64-bit).
    """
    _validate_vba_identifier(module_name, "module_name")
    _validate_vba_identifier(project_name, "project_name")
    encoding = "cp932"
    dir_raw = bytearray()
    dir_raw.extend(_dir_rec(0x0001, struct.pack("<I", 1)))  # PROJECTSYSKIND (Win32)
    dir_raw.extend(_dir_rec(0x0002, struct.pack("<I", 0x0409)))  # PROJECTLCID
    dir_raw.extend(_dir_rec(0x0014, struct.pack("<I", 0x0409)))  # PROJECTLCIDINVOKE
    dir_raw.extend(_dir_rec(0x0003, struct.pack("<H", 932)))  # PROJECTCODEPAGE (CP932)
    dir_raw.extend(_dir_rec(0x0004, project_name.encode(encoding)))
    dir_raw.extend(_dir_rec(0x0005, b""))  # PROJECTDOCSTRING
    dir_raw.extend(_dir_rec(0x0040, b""))
    dir_raw.extend(_dir_rec(0x0006, b""))  # PROJECTHELPFILEPATH
    dir_raw.extend(_dir_rec(0x003D, b""))
    dir_raw.extend(_dir_rec(0x0007, struct.pack("<I", 0)))  # PROJECTHELPCONTEXT
    dir_raw.extend(_dir_rec(0x0008, struct.pack("<I", 0)))  # PROJECTLIBFLAGS
    dir_raw.extend(struct.pack("<HIIH", 0x0009, 4, 1, 0))  # PROJECTVERSION
    dir_raw.extend(_dir_rec(0x000C, b""))  # PROJECTCONSTANTS
    dir_raw.extend(_dir_rec(0x003C, b""))

    # Standard OLE Automation & Office references
    dir_raw.extend(
        _ref_registered(
            "stdole",
            r"*\G{00020430-0000-0000-C000-000000000046}#2.0#0#C:\Windows\System32\stdole2.tlb#OLE Automation",
            encoding,
        )
    )
    dir_raw.extend(
        _ref_registered(
            "Office",
            r"*\G{2DF8D04C-5BFA-101B-BDE5-00AA0044DE52}#2.0#0#C:\Program Files\Common Files\Microsoft Shared\OFFICE16\MSO.DLL#Microsoft Office 16.0 Object Library",
            encoding,
        )
    )

    doc_attrs = (
        'Attribute VB_Base = "0{00020819-0000-0000-C000-000000000046}"\r\n'
        "Attribute VB_GlobalNameSpace = False\r\n"
        "Attribute VB_Creatable = False\r\n"
        "Attribute VB_PredeclaredId = True\r\n"
        "Attribute VB_Exposed = True\r\n"
        "Attribute VB_TemplateDerived = False\r\n"
        "Attribute VB_Customizable = True\r\n"
    )
    sheet_attrs = (
        'Attribute VB_Base = "0{00020820-0000-0000-C000-000000000046}"\r\n'
        "Attribute VB_GlobalNameSpace = False\r\n"
        "Attribute VB_Creatable = False\r\n"
        "Attribute VB_PredeclaredId = True\r\n"
        "Attribute VB_Exposed = True\r\n"
        "Attribute VB_TemplateDerived = False\r\n"
        "Attribute VB_Customizable = True\r\n"
    )
    normalized_code = vba_source.replace("\r\n", "\n").replace("\n", "\r\n").rstrip("\r\n") + "\r\n"

    modules = [
        ("ThisWorkbook", "document", 'Attribute VB_Name = "ThisWorkbook"\r\n' + doc_attrs),
        ("Sheet1", "document", 'Attribute VB_Name = "Sheet1"\r\n' + sheet_attrs),
        (module_name, "procedural", f'Attribute VB_Name = "{module_name}"\r\n' + normalized_code),
    ]

    dir_raw.extend(_dir_rec(0x000F, struct.pack("<H", len(modules))))
    dir_raw.extend(_dir_rec(0x0013, struct.pack("<H", 0xFFFF)))  # PROJECTCOOKIE

    for mname, mtype, _src in modules:
        mb = mname.encode(encoding)
        mu = mname.encode("utf-16le")
        dir_raw.extend(_dir_rec(0x0019, mb))  # MODULENAME
        dir_raw.extend(_dir_rec(0x0047, mu))  # MODULENAMEUNICODE
        dir_raw.extend(_dir_rec(0x001A, mb))  # MODULESTREAMNAME
        dir_raw.extend(_dir_rec(0x0032, mu))  # MODULESTREAMNAMEUNICODE
        dir_raw.extend(_dir_rec(0x001C, b""))  # MODULEDOCSTRING
        dir_raw.extend(_dir_rec(0x0048, b""))  # MODULEDOCSTRINGUNICODE
        dir_raw.extend(_dir_rec(0x0031, struct.pack("<I", 0)))  # MODULEOFFSET = 0
        dir_raw.extend(_dir_rec(0x001E, struct.pack("<I", 0)))  # MODULEHELPCONTEXT
        dir_raw.extend(_dir_rec(0x002C, struct.pack("<H", 0xFFFF)))  # MODULECOOKIE
        dir_raw.extend(struct.pack("<HI", 0x0021 if mtype == "procedural" else 0x0022, 0))
        dir_raw.extend(struct.pack("<HI", 0x002B, 0))  # MODULE TERMINATOR

    dir_raw.extend(struct.pack("<HI", 0x0010, 0))  # PROJECTMODULES TERMINATOR

    vba_project_hdr = b"\xCC\x61\xFF\xFF\x00\x00\x00"
    dir_compressed = ovba_compress(bytes(dir_raw))

    project_txt = (
        'ID="{00000000-0000-0000-0000-000000000000}"\r\n'
        "Document=ThisWorkbook/&H00000000\r\n"
        "Document=Sheet1/&H00000000\r\n"
        f"Module={module_name}\r\n"
        f'Name="{project_name}"\r\n'
        'HelpContextID="0"\r\n'
        'VersionCompatible32="393222000"\r\n'
        'CMG="0000"\r\n'
        'DPB="0000"\r\n'
        'GC="0000"\r\n'
        "\r\n"
        "[Host Extender Info]\r\n"
        "&H00000001={3832D640-CF90-11CF-8E43-00A0C911005A};VBE;&H00000000\r\n"
    ).encode(encoding)

    projectwm = bytearray()
    for mname, _mtype, _src in modules:
        projectwm.extend(mname.encode(encoding) + b"\x00")
        projectwm.extend(mname.encode("utf-16le") + b"\x00\x00")
    projectwm.extend(b"\x00\x00")

    entries: list[tuple[str, int, bytes, list[int]]] = [
        ("Root Entry", 5, b"", [1, 2, 3]),
        ("VBA", 1, b"", [4, 5, 6, 7, 8]),
        ("PROJECT", 2, project_txt, []),
        ("PROJECTwm", 2, bytes(projectwm), []),
        ("_VBA_PROJECT", 2, vba_project_hdr, []),
        ("dir", 2, dir_compressed, []),
    ]
    for mname, _mtype, src in modules:
        entries.append((mname, 2, ovba_compress(src.encode(encoding)), []))

    return _build_cfb(entries)


def build_button_vml(
    macro_name: str,
    caption: str,
    *,
    anchor: str = "6, 4, 0, 2, 6, 138, 0, 24",
) -> bytes:
    """Build VML XML defining an Excel Form Control button linked to ``macro_name``."""
    safe_macro = xml_escape(macro_name)
    safe_caption = xml_escape(caption)
    safe_anchor = xml_escape(anchor)
    vml = f"""<xml xmlns:v="urn:schemas-microsoft-com:vml"
 xmlns:o="urn:schemas-microsoft-com:office:office"
 xmlns:x="urn:schemas-microsoft-com:office:excel">
 <o:shapelayout v:ext="edit">
  <o:idmap v:ext="edit" data="1"/>
 </o:shapelayout>
 <v:shapetype id="_x0000_t201" coordsize="21600,21600" o:spt="201"
  path="m,l,21600r21600,l21600,xe">
  <v:stroke joinstyle="miter"/>
  <v:path shadowok="f" o:extrusionok="f" strokeok="f" fillok="f" o:connecttype="rect"/>
  <o:lock v:ext="edit" shapetype="t"/>
 </v:shapetype>
 <v:shape id="_x0000_s1025" type="#_x0000_t201"
  style="position:absolute;margin-left:0;margin-top:0;width:105pt;height:20pt;z-index:1;mso-wrap-style:tight"
  o:button="t" fillcolor="buttonFace [67]" strokecolor="windowText [64]"
  o:insetmode="auto">
  <v:fill color2="buttonFace [67]" o:detectmouseclick="t"/>
  <o:lock v:ext="edit" rotation="t"/>
  <v:textbox style="mso-direction-alt:auto" o:singleclick="f">
   <div style="text-align:center"><font face="Hiragino Sans" size="200" color="#1F2937"><b>{safe_caption}</b></font></div>
  </v:textbox>
  <x:ClientData ObjectType="Button">
   <x:Anchor>{safe_anchor}</x:Anchor>
   <x:PrintObject>False</x:PrintObject>
   <x:AutoFill>False</x:AutoFill>
   <x:FmlaMacro>{safe_macro}</x:FmlaMacro>
   <x:TextHAlign>Center</x:TextHAlign>
   <x:TextVAlign>Center</x:TextVAlign>
  </x:ClientData>
 </v:shape>
</xml>
"""
    return vml.encode("utf-8")


def _patch_content_types(xml_text: str) -> str:
    xml_text = xml_text.replace(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        "application/vnd.ms-excel.sheet.macroEnabled.main+xml",
    )
    if 'Extension="vml"' not in xml_text:
        xml_text = xml_text.replace(
            "</Types>",
            '<Default Extension="vml" ContentType="application/vnd.openxmlformats-officedocument.vmlDrawing"/></Types>',
        )
    if 'PartName="/xl/vbaProject.bin"' not in xml_text:
        xml_text = xml_text.replace(
            "</Types>",
            '<Override PartName="/xl/vbaProject.bin" ContentType="application/vnd.ms-office.vbaProject"/></Types>',
        )
    return xml_text


def _patch_workbook_xml(xml_text: str) -> str:
    if 'codeName="ThisWorkbook"' in xml_text:
        return xml_text
    if "<workbookPr" in xml_text:
        return re.sub(
            r"<workbookPr\b([^/>]*)(/?>)",
            r'<workbookPr\1 codeName="ThisWorkbook"\2',
            xml_text,
            count=1,
        )
    return re.sub(
        r"(<workbook\b[^>]*>)",
        r'\1<workbookPr codeName="ThisWorkbook"/>',
        xml_text,
        count=1,
    )


def _patch_workbook_rels(xml_text: str) -> str:
    if "vbaProject.bin" in xml_text:
        return xml_text
    rel = f'<Relationship Id="rIdVba" Type="{_VBA_REL_TYPE}" Target="vbaProject.bin"/>'
    return xml_text.replace("</Relationships>", f"{rel}</Relationships>")


def _patch_sheet1_xml(xml_text: str) -> str:
    if f'xmlns:r="{_REL_NS}"' not in xml_text:
        xml_text = re.sub(
            r"<worksheet\b",
            f'<worksheet xmlns:r="{_REL_NS}"',
            xml_text,
            count=1,
        )
    if 'codeName="Sheet1"' not in xml_text:
        if "<sheetPr" in xml_text:
            xml_text = re.sub(
                r"<sheetPr\b([^/>]*)(/?>)",
                r'<sheetPr\1 codeName="Sheet1"\2',
                xml_text,
                count=1,
            )
        else:
            xml_text = re.sub(
                r"(<worksheet\b[^>]*>)",
                r'\1<sheetPr codeName="Sheet1"/>',
                xml_text,
                count=1,
            )
    if "<legacyDrawing" not in xml_text:
        xml_text = xml_text.replace(
            "</worksheet>",
            '<legacyDrawing r:id="rIdVml1"/></worksheet>',
        )
    return xml_text


def _patch_sheet1_rels(existing_xml: str | None) -> str:
    rel = f'<Relationship Id="rIdVml1" Type="{_VML_REL_TYPE}" Target="../drawings/vmlDrawing1.vml"/>'
    if existing_xml is None:
        return (
            '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f"{rel}"
            "</Relationships>"
        )
    if "vmlDrawing1.vml" in existing_xml:
        return existing_xml
    return existing_xml.replace("</Relationships>", f"{rel}</Relationships>")


def embed_macro_and_button(
    xlsx_path: Path,
    xlsm_path: Path,
    *,
    vba_bin: bytes,
    macro_name: str,
    button_caption: str,
) -> None:
    """Convert an openpyxl ``.xlsx`` into a ``.xlsm`` with VBA macro and Sheet1 button."""
    vml_bytes = build_button_vml(macro_name, button_caption)
    sheet1_rels_name = "xl/worksheets/_rels/sheet1.xml.rels"
    has_sheet1_rels = False

    with (
        zipfile.ZipFile(xlsx_path, "r") as zin,
        zipfile.ZipFile(xlsm_path, "w", zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in zin.infolist():
            content = zin.read(item.filename)
            if item.filename == "[Content_Types].xml":
                content = _patch_content_types(content.decode("utf-8")).encode("utf-8")
            elif item.filename == "xl/workbook.xml":
                content = _patch_workbook_xml(content.decode("utf-8")).encode("utf-8")
            elif item.filename == "xl/_rels/workbook.xml.rels":
                content = _patch_workbook_rels(content.decode("utf-8")).encode("utf-8")
            elif item.filename == "xl/worksheets/sheet1.xml":
                content = _patch_sheet1_xml(content.decode("utf-8")).encode("utf-8")
            elif item.filename == sheet1_rels_name:
                has_sheet1_rels = True
                content = _patch_sheet1_rels(content.decode("utf-8")).encode("utf-8")
            zout.writestr(item, content)

        if not has_sheet1_rels:
            zout.writestr(sheet1_rels_name, _patch_sheet1_rels(None).encode("utf-8"))
        zout.writestr("xl/vbaProject.bin", vba_bin)
        zout.writestr("xl/drawings/vmlDrawing1.vml", vml_bytes)
