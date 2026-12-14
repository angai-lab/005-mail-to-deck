"""開発用の架空の PDF を、追加の依存なしで作る。

なぜ自前で書くか: PDF を作るライブラリを依存に足したくない(ツールの本体は PDF を読むだけ)。
日本語は、フォントを埋め込まず、Adobe-Japan1 の決まった対応表(UniJIS-UCS2-H)で書く。
表示は見る側のフォントに任せ、文字の取り出しは ToUnicode の対応表で確実にする。
"""
from __future__ import annotations

from pathlib import Path


def _stream(data: bytes) -> bytes:
    return b"<< /Length %d >>\nstream\n" % len(data) + data + b"\nendstream"


def _bfranges() -> bytes:
    # 1つの範囲は下位バイトをまたげないので、上位バイトごとに分ける。1かたまりは 100 行まで
    out = []
    for start in range(0, 256, 100):
        highs = range(start, min(start + 100, 256))
        out.append(b"%d beginbfrange\n" % len(highs))
        out.extend(b"<%02X00> <%02XFF> <%02X00>\n" % (h, h, h) for h in highs)
        out.append(b"endbfrange\n")
    return b"".join(out)


_TOUNICODE = (
    b"/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n"
    b"/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def\n"
    b"/CMapName /Adobe-Identity-UCS def\n/CMapType 2 def\n"
    b"1 begincodespacerange\n<0000> <FFFF>\nendcodespacerange\n"
    + _bfranges()
    + b"endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend"
)


def text_pdf(path: Path, pages: list[list[str]], size: int = 11) -> None:
    """pages: ページごとの行の並び。空の行の並びは、文字の無いページになる。"""
    objs: list[bytes] = []

    def add(body: bytes) -> int:
        objs.append(body)
        return len(objs)

    font_desc = add(
        b"<< /Type /FontDescriptor /FontName /HeiseiKakuGo-W5 /Flags 4 "
        b"/FontBBox [0 -200 1000 900] /ItalicAngle 0 /Ascent 880 /Descent -120 /CapHeight 700 /StemV 80 >>"
    )
    cid = add(
        b"<< /Type /Font /Subtype /CIDFontType0 /BaseFont /HeiseiKakuGo-W5 "
        b"/CIDSystemInfo << /Registry (Adobe) /Ordering (Japan1) /Supplement 2 >> "
        b"/FontDescriptor %d 0 R /DW 1000 >>" % font_desc
    )
    tou = add(_stream(_TOUNICODE))
    font = add(
        b"<< /Type /Font /Subtype /Type0 /BaseFont /HeiseiKakuGo-W5 /Encoding /UniJIS-UCS2-H "
        b"/DescendantFonts [%d 0 R] /ToUnicode %d 0 R >>" % (cid, tou)
    )
    pages_id = len(objs) + 1 + 2 * len(pages)  # あとで置く親の番号
    kids = []
    for lines in pages:
        ops = [b"BT", b"/F1 %d Tf" % size, b"%d TL" % (size + 6), b"50 790 Td"]
        for line in lines:
            ops.append(b"<" + line.encode("utf-16-be").hex().upper().encode() + b"> Tj T*")
        ops.append(b"ET")
        content = add(_stream(b"\n".join(ops)))
        kids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 842] "
                b"/Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>" % (pages_id, font, content)
            )
        )
    got = add(
        b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids) + b"] /Count %d >>" % len(kids)
    )
    assert got == pages_id
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = []
    for i, body in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % i + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, catalog, xref)
    Path(path).write_bytes(bytes(out))
