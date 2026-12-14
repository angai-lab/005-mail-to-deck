"""2つめの見本(見積依頼の受付票)の、ひな形と架空のメールを作る。会社・人・住所は、すべて架空。

なぜ要るか: 項目とひな形を差し替えるだけで別の業務に使える、と言うために、実際に差し替えて動かす。
使い方: python tools/make_second_business.py sample-data/second
"""
import sys
from email.message import EmailMessage
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Emu, Pt

INK, GRAY = "202420", "646961"
FONT = "Noto Sans JP"


def _text(slide, x, y, w, h, parts, name):
    box = slide.shapes.add_textbox(Emu(x), Emu(y), Emu(w), Emu(h))
    box.name = name
    box.text_frame.word_wrap = True
    par = box.text_frame.paragraphs[0]
    for text, size, bold, color in parts:
        r = par.add_run()
        r.text = text
        r.font.size, r.font.bold, r.font.name = Pt(size), bold, FONT
        r.font.color.rgb = RGBColor.from_string(color)
    return box


def template(path: Path) -> None:
    """1つめの見本と形を変えてある: 表を使わず、2枚に分ける。"""
    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    s1 = prs.slides.add_slide(prs.slide_layouts[6])
    _text(s1, 600000, 500000, 9000000, 700000, [("見積依頼 受付票  ", 14, False, GRAY), ("{{f_reqno}}", 30, True, INK)], "見出し")
    _text(s1, 600000, 1500000, 9000000, 600000, [("依頼元: ", 14, False, GRAY), ("{{f_client}}", 20, True, INK), ("  {{f_contact}} 様", 14, False, INK)], "依頼元")
    _text(s1, 600000, 2400000, 9000000, 600000, [("区分: ", 14, False, GRAY), ("{{f_work}}", 20, True, INK), ("  / 台数: {{f_qty}} 台", 16, False, INK)], "区分")
    _text(s1, 600000, 3300000, 9000000, 600000, [("希望納期: ", 14, False, GRAY), ("{{f_due}}", 24, True, INK)], "期日")
    s2 = prs.slides.add_slide(prs.slide_layouts[6])
    _text(s2, 600000, 500000, 9000000, 600000, [("{{f_reqno}} の条件", 18, True, INK)], "見出し2")
    _text(s2, 600000, 1500000, 9000000, 600000, [("現場: ", 14, False, GRAY), ("{{f_site}}", 18, False, INK)], "場所")
    _text(s2, 600000, 2400000, 9000000, 600000, [("予算: ", 14, False, GRAY), ("{{f_budget}}", 24, True, INK)], "金額")
    _text(s2, 600000, 6000000, 9000000, 400000, [("ひばり野設備(架空の会社)", 10, False, GRAY)], "会社名")
    prs.save(path)


def request(no, client, work, site, qty, budget, due, contact, labels=("台数", "予算", "納期")):
    q, b, d = labels
    return (f"依頼番号:{no}\n依頼元:{client}\n内容:{work}\n設置場所:{site}\n"
            f"{q}:{qty}\n{b}:{budget}\n{d}:{due}\n担当:{contact}\n")


HEAD = "ひばり野設備 ご担当者様\n\nお世話になっております。下記の内容で、お見積りをお願いいたします。\n\n"
# (ファイル名, 件名, 差出人, 日付, 本文)
MAILS = [
    ("s01-new.eml", "お見積りのお願い(HV-0113)", "ono@yurinoki-shoji.example", "Mon, 11 Jan 2027 09:05:00 +0900",
     HEAD + request("HV-0113", "ゆりの木商事", "新設", "みどり市かえで坂2丁目 ゆりの木第一倉庫", "3台", "120万円", "2027年2月20日", "小野")),
    ("s02-other-wording.eml", "【見積依頼】HV-0120 事務所の入れ替え", "kubo@komorebidai-print.example", "Mon, 11 Jan 2027 10:40:00 +0900",
     HEAD + request("HV-0120", "こもれび台印刷", "入れ替え", "みどり市朝日町4丁目 本社2階", "2台", "850,000円", "2027/3/5", "久保",
                    labels=("数量", "ご予算", "希望納期"))),
    ("s03-budget-up.eml", "Re: お見積りのお願い(HV-0113)予算の変更", "ono@yurinoki-shoji.example", "Tue, 12 Jan 2027 14:20:00 +0900",
     "ひばり野設備 ご担当者様\n\n昨日の件、社内で調整し、予算を見直しました。ほかは変わりません。\n\n"
     + request("HV-0113", "ゆりの木商事", "新設", "みどり市かえで坂2丁目 ゆりの木第一倉庫", "3台", "150万円", "2027年2月20日", "小野")),
    ("s04-resend.eml", "【再送】【見積依頼】HV-0120 事務所の入れ替え", "kubo@komorebidai-print.example", "Tue, 12 Jan 2027 15:02:00 +0900",
     "届いていないかもしれないので、再送します。\n\n"
     + request("HV-0120", "こもれび台印刷", "入れ替え", "みどり市朝日町4丁目 本社2階", "2台", "850,000円", "2027/3/5", "久保",
               labels=("数量", "ご予算", "希望納期"))),
    ("s05-bad-date.eml", "修理のお見積り HV-0131", "mori@hibarino-clinic.example", "Wed, 13 Jan 2027 08:55:00 +0900",
     HEAD + request("HV-0131", "ひばり野診療所", "修理", "みどり市こもれび台1丁目 診療所1階", "1台", "前回予算は20万円でした。今回の予算:30万円", "2027年2月30日", "森")),
    ("s06-ad.eml", "【ご案内】配管部材の新カタログができました", "info@suido-buzai.example", "Wed, 13 Jan 2027 11:00:00 +0900",
     "ひばり野設備 御中\n\n配管部材の新しいカタログをご用意しました。ご希望の方に無料でお送りします。\n"),
    ("s07-invoice.eml", "12月分のご請求書について", "keiri@yurinoki-shoji.example", "Thu, 14 Jan 2027 09:30:00 +0900",
     "ひばり野設備 経理ご担当者様\n\n12月分のご請求書の金額が、発注書と3,300円違っているようです。ご確認をお願いします。\n"),
]


def mails(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for n, (name, subject, sender, date, body) in enumerate(MAILS, 1):
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"], msg["Date"] = sender, "uketsuke@hibarino-setsubi.example", subject, date
        # 作り直しても同じファイルになるように、Message-ID を決め打ちにする
        msg["Message-ID"] = f"<second-{n:02d}@mail.example>"
        msg.set_content(body, charset="utf-8")
        (out / name).write_bytes(msg.as_bytes())


if __name__ == "__main__":
    root = Path(sys.argv[1])
    template(root / "config" / "template.pptx")
    mails(root / "mails")
