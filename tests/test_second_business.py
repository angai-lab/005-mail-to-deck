"""2つめの見本(見積依頼の受付票)で、設定を差し替えるだけで動くことを確かめる(受入条件 A10)。

なぜ要るか: 1つめの見本だけで通しても、本体が1つめの業務の形に寄りかかっていないとは言えない。
項目の数・型(日付と整数)・見分けの鍵・ひな形の形(2枚、表なし)・振り分けの種類を、すべて変えてある。
"""
import hashlib
import re
import shutil
import tomllib
from pathlib import Path

import pytest
from pptx import Presentation

from flowenv import Env

ROOT = Path(__file__).resolve().parent.parent
SECOND = ROOT / "sample-data" / "second"
BODY = {"kind": "body"}


class Env2(Env):
    def __init__(self, tmp_path):
        self.inbox, self.work, self.config = tmp_path / "inbox", tmp_path / "work", tmp_path / "config"
        shutil.copytree(SECOND / "mails", self.inbox)
        shutil.copytree(SECOND / "config", self.config)

    def mid(self, name):
        return hashlib.sha256((self.inbox / name).read_bytes()).hexdigest()[:16]


def rec(no, work, work_quote, qty, qty_quote, budget, budget_quote, due, due_quote):
    return {"items": {
        "f_reqno": {"value": no, "quote": f"依頼番号:{no}", "source": BODY},
        "f_work": {"value": work, "quote": work_quote, "source": BODY},
        "f_qty": {"value": qty, "quote": qty_quote, "source": BODY},
        "f_budget": {"value": budget, "quote": budget_quote, "source": BODY},
        "f_due": {"value": due, "quote": due_quote, "source": BODY},
    }}


@pytest.fixture
def env2(tmp_path):
    return Env2(tmp_path)


def _read_all(env):
    assert env.ingest() == 0
    ids = {n: env.mid(n) for n in sorted(p.name for p in env.inbox.iterdir())}
    for n in ("s01-new.eml", "s02-other-wording.eml", "s03-budget-up.eml", "s04-resend.eml", "s05-bad-date.eml"):
        env.triage(ids[n], quote="依頼番号:")
    env.triage(ids["s06-ad.eml"], decision="not_target", category="営業・広告", quote="配管部材の新しいカタログ")
    env.triage(ids["s07-invoice.eml"], decision="not_target", category="請求・支払いの問い合わせ", quote="ご請求書の金額が")
    env.reading(ids["s01-new.eml"], [rec("HV-0113", "新設", "内容:新設", "3", "台数:3台", "1200000", "予算:120万円", "2027-02-20", "納期:2027年2月20日")])
    env.reading(ids["s02-other-wording.eml"], [rec("HV-0120", "入替", "内容:入れ替え", "2", "数量:2台", "850000", "ご予算:850,000円", "2027-03-05", "希望納期:2027/3/5")])
    env.reading(ids["s03-budget-up.eml"], [rec("HV-0113", "新設", "内容:新設", "3", "台数:3台", "1500000", "予算:150万円", "2027-02-20", "納期:2027年2月20日")])
    env.reading(ids["s04-resend.eml"], [rec("HV-0120", "入替", "内容:入れ替え", "2", "数量:2台", "850000", "ご予算:850,000円", "2027-03-05", "希望納期:2027/3/5")])
    # 存在しない日付と、避ける語(前回)の付いた金額を、わざと読ませる
    env.reading(ids["s05-bad-date.eml"], [rec("HV-0131", "修理", "内容:修理", "1", "台数:1台", "200000", "前回予算は20万円", "2027-02-30", "納期:2027年2月30日")])
    env.check()
    return ids


def test_second_business_runs_without_touching_the_program(env2):
    ids = _read_all(env2)
    rows = {r["行の番号"]: r for r in env2.sheet("確認")}
    # 台帳の列は、2つめの業務の言葉になる
    assert {"依頼番号", "工事の種類", "台数", "予算", "希望納期"} <= set(next(iter(rows.values())))
    r1, r2 = rows[f"{ids['s01-new.eml']}-01"], rows[f"{ids['s02-other-wording.eml']}-01"]
    assert (r1["種類"], r1["状態"], r1["台数"]) == ("新規", "問題なし", "3")
    assert (r2["状態"], r2["工事の種類"], r2["希望納期"]) == ("問題なし", "入替", "2027-03-05")
    r3, r4 = rows[f"{ids['s03-budget-up.eml']}-01"], rows[f"{ids['s04-resend.eml']}-01"]
    assert r3["種類"] == "更新の候補" and "予算" in r3["注意"]
    assert r4["種類"] == "重複の候補"
    r5 = rows[f"{ids['s05-bad-date.eml']}-01"]
    assert r5["状態"] == "要確認" and r5["希望納期"] == "" and r5["予算"] == ""
    mails = {m["ファイルの名前"]: m for m in env2.sheet("メール")}
    assert mails["s06-ad.eml"]["状態"] == "対象外" and "営業・広告" in mails["s06-ad.eml"]["理由"]
    assert "人が確かめる" in mails["s07-invoice.eml"]["状態"]


def test_second_business_builds_deck_from_other_template(env2):
    ids = _read_all(env2)
    env2.edit("確認", f"{ids['s01-new.eml']}-01", 判断="確定")
    env2.edit("確認", f"{ids['s05-bad-date.eml']}-01", 判断="確定")
    env2.check()
    assert env2.build() == 2  # 必須の希望納期が空の行は、確定でも作られず、人が見るものとして残る
    assert env2.decks() == ["P0001-v1_HV0113.pptx"]
    prs = Presentation(env2.work / "out" / "decks" / "P0001-v1_HV0113.pptx")
    assert len(prs.slides) == 2
    text = "\n".join(sh.text_frame.text for s in prs.slides for sh in s.shapes if sh.has_text_frame)
    assert "{{" not in text
    for want in ("HV-0113", "新設", "台数: 3 台", "2027年2月20日", "120万円"):
        assert want in text
    (t,) = env2.sheet("写し用")
    assert [t[k] for k in ("受付番号", "区分", "数量", "納期", "予算額(円)")] == ["HV-0113", "新設", "3", "2027-02-20", "1200000"]


def test_src_has_no_words_of_second_business():
    words = tomllib.loads((SECOND / "config" / "business.toml").read_text(encoding="utf-8"))["lint"]["words"]
    bad = [f"{p.name}: {w}" for p in sorted((ROOT / "src").rglob("*.py")) for w in words if w in p.read_text(encoding="utf-8")]
    assert words and bad == []
