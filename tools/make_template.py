"""見本のひな形(.pptx)を作る。架空の会社の、物件の紹介資料(1枚)。

ひな形は、ふだんは人が PowerPoint で作る。ここでは、見本を作り直せるように、コードで残す。
使い方: python tools/make_template.py sample-data/config/template.pptx
"""
import sys

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Emu, Pt

INK, PAPER, GRAY, SAGE, RED = "202420", "F2F0E9", "646961", "DCE2D5", "C74634"
FONT = "Noto Sans JP"


def _run(par, text, size, bold=False, color=INK):
    r = par.add_run()
    r.text = text
    r.font.size, r.font.bold, r.font.name = Pt(size), bold, FONT
    r.font.color.rgb = RGBColor.from_string(color)
    return r


def _box(slide, x, y, w, h, fill=None):
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Emu(x), Emu(y), Emu(w), Emu(h))
    shape.line.fill.background()
    if fill:
        shape.fill.solid()
        shape.fill.fore_color.rgb = RGBColor.from_string(fill)
    else:
        shape.fill.background()
    shape.shadow.inherit = False
    tf = shape.text_frame
    tf.word_wrap = True
    return shape


def build(path):
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg = _box(slide, 0, 0, 12192000, 6858000, PAPER)
    bg.name = "背景"

    head = _box(slide, 500000, 380000, 8200000, 900000)
    head.name = "見出し"
    p = head.text_frame.paragraphs[0]
    _run(p, "{{f_type}}", 14, color=GRAY)
    p2 = head.text_frame.add_paragraph()
    _run(p2, "{{f_name}}", 28, bold=True)
    _run(p2, "  {{f_unit}}", 16, color=GRAY)

    price = _box(slide, 500000, 1500000, 5200000, 900000, SAGE)
    price.name = "価格"
    p = price.text_frame.paragraphs[0]
    _run(p, "価格 ", 14, color=GRAY)
    # わざと、差し込み先の途中で書式を切ってある(書式の切れ目をまたいでも差し込めることの確かめ)
    _run(p, "{{f_pr", 30, bold=True)
    _run(p, "ice}}", 30, bold=True, color=RED)
    _run(p, "(税込)", 12, color=GRAY)

    rows = [("所在地", "{{f_address}}"), ("交通", "{{f_access}}"), ("専有・建物面積", "{{f_floor_area}}"),
            ("土地面積", "{{f_land_area}}"), ("間取り", "{{f_layout}}"), ("築年月", "{{f_built}}"),
            ("取引態様", "{{f_deal}}"), ("元付会社", "{{f_sender}}")]
    frame = slide.shapes.add_table(len(rows), 2, Emu(500000), Emu(2600000), Emu(5200000), Emu(3400000))
    frame.name = "概要"
    table = frame.table
    table.columns[0].width, table.columns[1].width = Emu(1700000), Emu(3500000)
    for i, (label, place) in enumerate(rows):
        for j, text in enumerate((label, place)):
            cell = table.cell(i, j)
            cell.fill.solid()
            cell.fill.fore_color.rgb = RGBColor.from_string(SAGE if j == 0 else "FFFFFF")
            par = cell.text_frame.paragraphs[0]
            _run(par, text, 12, bold=(j == 0), color=(GRAY if j == 0 else INK))

    photo = _box(slide, 6100000, 1500000, 5600000, 4500000, "FFFFFF")
    photo.name = "写真の枠"
    _run(photo.text_frame.paragraphs[0], "写真・間取り図を、ここに貼る", 12, color=GRAY)

    foot = _box(slide, 500000, 6200000, 11200000, 400000)
    foot.name = "会社名"
    _run(foot.text_frame.paragraphs[0], "みどり台不動産(架空の会社) / この資料の内容は、元付会社の案内にもとづきます", 10, color=GRAY)
    prs.save(path)


if __name__ == "__main__":
    build(sys.argv[1])
