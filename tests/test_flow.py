"""通しの流れ(仕様書 §8〜§10 と §14 の境界の例)。"""
import pytest
from pptx import Presentation

from flowenv import Env, body, record


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


def deck_text(path):
    out = []
    for slide in Presentation(str(path)).slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                out.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                out += [c.text_frame.text for r in shape.table.rows for c in r.cells]
    return "\n".join(out)


def test_01_empty(env):
    assert env.ingest() == 0 and env.check() == 0
    assert env.sheet("確認") == [] and env.sheet("メール") == []


def test_whole_day(env):
    mid = env.add(body=body())
    assert env.ingest() == 0 and env.check() == 0
    assert env.queue() == {"triage": [mid], "read": []}
    assert env.row("メール", mid, "メールID")["状態"] == "振り分け待ち"
    env.triage(mid)
    assert env.check() == 0
    assert env.queue() == {"triage": [], "read": [mid]}
    env.reading(mid, [record()])
    assert env.check() == 0
    assert env.queue() == {"triage": [], "read": []}
    rid = f"{mid}-01"
    row = env.row("確認", rid)
    assert (row["状態"], row["種類"], row["価格"], row["専有・建物面積"]) == ("問題なし", "新規", "39800000", "72.45")
    assert env.build() == 0 and env.decks() == []  # 判断が空の行からは作らない
    env.edit("確認", rid, 判断="確定")
    assert env.build() == 0
    assert env.decks() == ["P0001-v1_みどり台ハイツ.pptx"]
    text = deck_text(env.work / "out" / "decks" / env.decks()[0])
    assert "3,980万円" in text and "72.45㎡" in text and "みどり台1丁目2番3号" in text and "{{" not in text
    assert "—" in text  # 書かれていない項目
    assert env.sheet("確認") == []
    done = env.row("一覧", rid)
    assert (done["結果"], done["資料の番号"], done["版"]) == ("資料あり", "P0001", "v1")
    (t,) = env.sheet("写し用")
    assert (t["販売価格(円)"], t["所在地"]) == ("39800000", "みどり台1丁目2番3号")
    assert env.run("status") == 0


def test_22_23_deck_keeps_structure_and_does_not_substitute_twice(env):
    mid = env.add(body=body(name="{{f_price}}"))
    env.ready(mid, [record(name="{{f_price}}")])
    env.edit("確認", f"{mid}-01", 判断="確定")
    assert env.build() == 0
    made = Presentation(str(env.work / "out" / "decks" / env.decks()[0]))
    base = Presentation(str(env.config / "template.pptx"))
    assert len(made.slides) == len(base.slides)
    for a, b in zip(made.slides[0].shapes, base.slides[0].shapes):
        assert (a.name, a.left, a.top, a.width, a.height, a.shape_type) == (b.name, b.left, b.top, b.width, b.height, b.shape_type)
    text = deck_text(env.work / "out" / "decks" / env.decks()[0])
    assert "{{f_price}}" in text and "価格 3,980万円(税込)" in text
    price = next(s for s in made.slides[0].shapes if s.name == "価格").text_frame.paragraphs[0]
    assert [r.font.size.pt for r in price.runs if r.text][-1] == 12  # ほかの部分の書式は変わらない


def test_24_build_twice(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    env.edit("確認", f"{mid}-01", 判断="確定")
    env.build()
    env.edit("写し用", "P0001", "資料の番号", 写した="○")
    before = (env.work / "out" / "decks" / env.decks()[0]).read_bytes()
    assert env.build() == 0
    assert (env.work / "out" / "decks" / env.decks()[0]).read_bytes() == before
    assert env.sheet("写し用")[0]["写した"] == "○"


def test_16_59_bad_reading_is_retreated_then_given_up(env):
    mid = env.add(body=body())
    env.ingest()
    env.triage(mid)
    bad = record()
    bad["items"]["f_unknown"] = {"value": None}
    env.reading(mid, [bad])
    assert env.check() == 2
    assert env.row("メール", mid, "メールID")["状態"] == "読み取り待ち"
    assert "形が合わなかった" in env.row("メール", mid, "メールID")["注意"]
    assert not (env.work / "readings" / f"{mid}.json").exists()
    assert env.check() == 0  # コード 2 は、退避した回だけ
    env.reading(mid, [bad])
    assert env.check() == 2
    assert env.row("メール", mid, "メールID")["状態"].startswith("要確認(読み取れない")
    assert env.queue()["read"] == []
    env.edit("メール", mid, "メールID", 読み直し="○")
    assert env.check() == 0
    assert env.queue()["read"] == [mid]


def test_58_control_character_does_not_stop_check(env):
    mid = env.add(body=body())
    other = env.add(body=body(addr="さくら台2丁目3番4号", name="さくら台コート"), subject="別の案内")
    env.ingest()
    for m in (mid, other):
        env.triage(m)
    bad = record()
    bad["items"]["f_name"]["value"] = "みどり台\u000bハイツ"
    env.reading(mid, [bad])
    env.reading(other, [record(addr="さくら台2丁目3番4号", name="さくら台コート")])
    assert env.check() == 2
    assert len(env.sheet("確認")) == 1


def test_26_two_records_in_one_mail(env):
    text = body() + "\n" + body(addr="さくら台2丁目3番4号", price="5,480万円", name="さくら台コート", area="80.10㎡")
    mid = env.add(body=text)
    env.ready(mid, [record(), record(addr="さくら台2丁目3番4号", price=("54800000", "5,480万円"), name="さくら台コート", area=("80.1", "80.10㎡"))])
    assert len(env.sheet("メール")) == 1
    rows = env.sheet("確認")
    assert len(rows) == 2 and all("取り違えに注意" in r["注意"] and r["状態"] == "要確認" for r in rows)


def test_07_15_failed_items_are_empty_with_reasons(env):
    mid = env.add(body=body())
    rec = record(price=("49800000", "4,980万円"))
    env.ready(mid, [rec])
    row = env.row("確認", f"{mid}-01")
    assert row["価格"] == "" and row["状態"] == "要確認" and "必須の項目が無い: 価格" in row["注意"]
    basis = [b for b in env.sheet("根拠") if b["項目"] == "価格"][0]
    assert basis["根拠の一節"] == "" and basis["未確認の読み取り"] == "" and "原文に無い" in basis["要確認の理由"]


def test_unverified_reading_is_shown_separately(env):
    mid = env.add(body=body(price="3,980万円〜4,280万円"))
    env.ready(mid, [record()])
    basis = [b for b in env.sheet("根拠") if b["項目"] == "価格"][0]
    assert env.row("確認", f"{mid}-01")["価格"] == ""
    assert basis["根拠の一節"] == "価格:3,980万円" and basis["未確認の読み取り"] == "3,980万円" and basis["値の種類"] == ""


def two_mails(env, second_price="3,980万円", second_value="39800000", second_addr="みどり台1-2-3", date2="Tue, 08 Dec 2026 10:00:00 +0900"):
    a = env.add(body=body())
    env.ready(a, [record()])
    b = env.add(body=body(addr=second_addr, price=second_price), date=date2, subject="再送")
    env.ready(b, [record(addr=second_addr, price=(second_value, second_price))])
    return a, b


def test_17_duplicate_candidate(env):
    a, b = two_mails(env)
    row = env.row("確認", f"{b}-01")
    assert (row["種類"], row["前の行"]) == ("重複の候補", f"{a}-01")
    assert env.row("確認", f"{a}-01")["種類"] == "新規"


def test_19_63_update_gets_next_version_and_undo(env):
    a, b = two_mails(env, "3,780万円", "37800000")
    assert env.row("確認", f"{b}-01")["種類"] == "更新の候補"
    env.edit("確認", f"{a}-01", 判断="確定")
    env.build()
    env.edit("写し用", "P0001", "資料の番号", 写した="○")
    env.edit("確認", f"{b}-01", 判断="確定")
    assert env.build() == 0
    assert env.decks() == ["P0001-v1_みどり台ハイツ.pptx", "P0001-v2_みどり台ハイツ.pptx"]
    (t,) = env.sheet("写し用")
    assert (t["版"], t["販売価格(円)"], t["写した"]) == ("v2", "37800000", "")
    # 戻す → 値を直す → 確定 で、次の版になる。前の版は変わらない
    v2 = (env.work / "out" / "decks" / "P0001-v2_みどり台ハイツ.pptx").read_bytes()
    env.edit("一覧", f"{b}-01", 判断="戻す")
    assert env.check() == 0
    assert env.row("確認", f"{b}-01")["判断"] == ""
    env.edit("確認", f"{b}-01", 判断="確定", 価格="3,680万円")
    assert env.build() == 0
    assert "P0001-v3_みどり台ハイツ.pptx" in env.decks()
    assert (env.work / "out" / "decks" / "P0001-v2_みどり台ハイツ.pptx").read_bytes() == v2
    done = env.row("一覧", f"{b}-01")
    assert done["価格"] == "36800000" and "人が直した値で作った: 価格(3,680万円)" in done["注意"]


def test_35_only_the_later_row_is_confirmed(env):
    a, b = two_mails(env)
    env.edit("確認", f"{b}-01", 判断="確定")
    env.build()
    assert env.row("一覧", f"{b}-01")["資料の番号"] == "P0001"
    env.edit("確認", f"{a}-01", 判断="確定")
    env.build()
    assert env.row("一覧", f"{a}-01")["資料の番号"] == "P0002"
    assert "別の番号の資料がある" in env.row("一覧", f"{a}-01")["注意"]
    assert any("別の番号" in t["注意"] for t in env.sheet("写し用"))


def test_27_64_older_mail_arrives_after_done(env):
    a = env.add(body=body(price="3,780万円"))
    env.ready(a, [record(price=("37800000", "3,780万円"))])
    env.edit("確認", f"{a}-01", 判断="確定")
    env.build()
    before = env.row("一覧", f"{a}-01")
    old = env.add(body=body(), date="Tue, 01 Dec 2026 10:00:00 +0900", subject="前の案内")
    env.ready(old, [record()])
    after = env.row("一覧", f"{a}-01")
    assert {k: v for k, v in after.items() if k != "注意"} == {k: v for k, v in before.items() if k != "注意"}
    row = env.row("確認", f"{old}-01")
    assert row["種類"] == "更新の候補" and "前の行より古い日付" in row["注意"]


def test_28_reading_redone_drops_decision(env):
    text = body() + "\n" + body(addr="さくら台2丁目3番4号", price="5,480万円", name="さくら台コート", area="80.10㎡")
    mid = env.add(body=text)
    r1, r2 = record(), record(addr="さくら台2丁目3番4号", price=("54800000", "5,480万円"), name="さくら台コート", area=("80.1", "80.10㎡"))
    env.ready(mid, [r1, r2])
    env.edit("確認", f"{mid}-01", 判断="保留", メモ="A様に紹介ずみ")
    env.reading(mid, [r2, r1])
    assert env.check() == 0
    row = env.row("確認", f"{mid}-01")
    assert row["判断"] == "" and "判断を外した" in row["注意"] and row["メモ"].startswith("(前の内容のときのメモ)")
    assert env.check() == 0
    assert "判断を外した" in env.row("確認", f"{mid}-01")["注意"]  # 人が保存するまで、出し続ける
    env.edit("確認", f"{mid}-02", メモ="見た")
    env.check()
    assert "判断を外した" not in env.row("確認", f"{mid}-01")["注意"]


def test_29_69_human_values(env):
    mid = env.add(body=body(price="3,980万円〜4,280万円"))
    env.ready(mid, [record()])
    rid = f"{mid}-01"
    env.edit("確認", rid, 判断="確定", 価格="3980")
    assert env.build() == 2 and env.decks() == []
    assert "範囲の外" in env.row("確認", rid)["作れない理由"]
    env.edit("確認", rid, 価格="3,980万円")
    assert env.build() == 0
    done = env.row("一覧", rid)
    assert done["価格"] == "39800000" and "人が直した値で作った: 価格(3,980万円)" in done["注意"]


def test_30_cell_changed_to_date_or_number(env):
    import datetime

    mid = env.add(body=body())
    env.ready(mid, [record()])
    rid = f"{mid}-01"
    env.edit("確認", rid, 判断="確定", 所在地=datetime.date(2001, 2, 3))
    assert env.build() == 2
    assert "日付に変わっている" in env.row("確認", rid)["作れない理由"]
    env.edit("確認", rid, 判断="確定", 価格=39800000)
    assert env.build() == 0  # 整数のセルは、その整数の文字として受け取る(控えと同じなので、直していない扱い)


def test_31_ledger_is_open(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    before = env.ledger.read_bytes()
    (env.work / "~$ledger.xlsx").write_text("")
    assert env.check() == 1
    assert env.ledger.read_bytes() == before
    assert not (env.work / ".lock").exists()


def test_32_57_no_formula_cells(env):
    mid = env.add(body=body(name="=1+1") , subject='=HYPERLINK("http://x.example","確認はこちら")', sender="=cmd@x.example")
    env.ready(mid, [record(name="=1+1")])
    assert env.formulas() == []
    assert env.row("確認", f"{mid}-01")["物件名"] == "=1+1"
    env.edit("確認", f"{mid}-01", メモ="=SUM(A1)")
    assert env.check() == 0
    assert env.formulas() == []
    assert env.row("確認", f"{mid}-01")["物件名"] == "=1+1"


def test_33_44_61_target_override(env):
    mid = env.add(body=body())
    env.ingest()
    env.triage(mid, "not_target", "広告・セミナー")
    env.check()
    assert env.row("メール", mid, "メールID")["状態"] == "対象外"
    env.edit("メール", mid, "メールID", 対象の指定="対象")
    env.check()
    assert env.row("メール", mid, "メールID")["状態"] == "読み取り待ち" and env.queue()["read"] == [mid]
    env.reading(mid, [record()])
    env.check()
    rid = f"{mid}-01"
    env.edit("確認", rid, 判断="保留", 価格="3,880万円", メモ="確かめ中")
    # 44: 読み直しの ○ を書いても、「対象」は残る
    env.edit("メール", mid, "メールID", 読み直し="○")
    env.check()
    m = env.row("メール", mid, "メールID")
    assert (m["状態"], m["対象の指定"], m["読み直し"]) == ("読み取り待ち", "対象", "")
    env.reading(mid, [record()])
    env.check()
    row = env.row("確認", rid)
    assert (row["判断"], row["価格"], row["メモ"]) == ("保留", "3,880万円", "確かめ中")  # 行が戻れば、書いたものも戻る
    # 61: 対象外にして、戻す
    env.edit("メール", mid, "メールID", 対象の指定="対象外")
    env.check()
    assert env.sheet("確認") == []
    env.edit("メール", mid, "メールID", 対象の指定="対象")
    env.check()
    row = env.row("確認", rid)
    assert (row["判断"], row["価格"], row["メモ"]) == ("保留", "3,880万円", "確かめ中")


def test_needs_human_category(env):
    mid = env.add(body="みどり台ハイツは成約となりました。ありがとうございました。", subject="成約のご連絡")
    env.ingest()
    env.triage(mid, "not_target", "成約・取り下げの連絡", quote="成約となりました")
    env.check()
    assert env.row("メール", mid, "メールID")["状態"] == "対象外(成約・取り下げの連絡。人が確かめる)"
    assert env.state()["summary"]["needs_human_mails"] == 1


def test_triage_reason_not_in_text_becomes_unsure(env):
    mid = env.add(body=body())
    env.ingest()
    env.triage(mid, "not_target", "広告・セミナー", quote="セミナーのご案内です")
    env.check()
    assert env.row("メール", mid, "メールID")["状態"].startswith("要確認(対象か分からない")


def test_45_fixed_reading(env):
    text = body() + "\n" + body(addr="さくら台2丁目3番4号", price="5,480万円", name="さくら台コート", area="80.10㎡")
    mid = env.add(body=text)
    r1, r2 = record(), record(addr="さくら台2丁目3番4号", price=("54800000", "5,480万円"), name="さくら台コート", area=("80.1", "80.10㎡"))
    env.ready(mid, [r1, r2])
    env.edit("確認", f"{mid}-01", 判断="確定")
    env.build()
    env.reading(mid, [r2, r1])
    env.check()
    assert env.row("一覧", f"{mid}-01")["物件名"] == "みどり台ハイツ"
    assert env.row("確認", f"{mid}-02")["物件名"] == "さくら台コート"
    assert "読み直しを使っていない" in env.row("メール", mid, "メールID")["注意"]
    env.edit("メール", mid, "メールID", 読み直し="○", 対象の指定="対象外")
    env.check()
    note = env.row("メール", mid, "メールID")["注意"]
    assert "読み直せない" in note and "対象外にできない" in note


def test_60_tampered_body(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    p = env.work / "mails" / mid / "body.txt"
    p.write_text(p.read_text(encoding="utf-8") + "価格:1,980万円\n", encoding="utf-8")
    assert env.check() == 2
    assert env.row("メール", mid, "メールID")["状態"].startswith("検証できない")
    assert env.sheet("確認") == []


def test_62_deleted_deck_is_not_recreated(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    env.edit("確認", f"{mid}-01", 判断="確定")
    env.build()
    (env.work / "out" / "decks" / env.decks()[0]).unlink()
    assert env.build() == 0 and env.decks() == []
    assert "資料のファイルが無い" in env.row("一覧", f"{mid}-01")["注意"]


def test_34_existing_file_is_not_overwritten(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    out = env.work / "out" / "decks" / "P0001-v1_みどり台ハイツ.pptx"
    out.parent.mkdir(parents=True)
    out.write_bytes(b"someone else's file")
    env.edit("確認", f"{mid}-01", 判断="確定")
    assert env.build() == 2
    assert out.read_bytes() == b"someone else's file"
    assert "同じ名前のファイルがある" in env.row("確認", f"{mid}-01")["作れない理由"]


def test_skip_decision_moves_row_to_list(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    env.edit("確認", f"{mid}-01", 判断="作らない")
    assert env.check() == 0
    assert env.sheet("確認") == [] and env.row("一覧", f"{mid}-01")["結果"] == "作らない"
    assert env.sheet("写し用") == []


def test_65_partially_sorted_column(env):
    a, b = two_mails(env, "3,780万円", "37800000", second_addr="さくら台2丁目3番4号")
    c = env.add(body=body(addr="もみじ台5-6-7", price="2,980万円"), date="Wed, 09 Dec 2026 10:00:00 +0900", subject="別件")
    env.ready(c, [record(addr="もみじ台5-6-7", price=("29800000", "2,980万円"))])
    env.edit("確認", f"{a}-01", 価格="37800000")
    env.edit("確認", f"{b}-01", 価格="29800000")
    env.edit("確認", f"{c}-01", 価格="39800000")
    assert env.check() == 1


def test_two_row_swap_is_noted_not_stopped(env):
    # 2行だけの入れかえは、取り違えを人が直した形でもある。止めずに、両方の行に注意を出す
    a, b = two_mails(env, "3,780万円", "37800000", second_addr="さくら台2丁目3番4号")
    env.edit("確認", f"{a}-01", 価格="37800000")
    env.edit("確認", f"{b}-01", 価格="39800000")
    assert env.check() == 0
    for rid in (f"{a}-01", f"{b}-01"):
        note = env.row("確認", rid)["注意"]
        assert "ほかの行と値が入れかわっている" in note and "人が直した値(原文と照らしていない): 価格" in note


def test_same_value_typed_into_two_rows_is_allowed(env):
    # 再送の行の空きを、前の行と同じ値で埋める。並べ替えとはみなさない
    a, b = two_mails(env)
    c = env.add(body=body(), date="Wed, 09 Dec 2026 10:00:00 +0900", subject="再々送")
    env.ready(c, [record()])
    env.edit("確認", f"{b}-01", 間取り="4LDK")
    env.edit("確認", f"{c}-01", 間取り="4LDK")
    assert env.check() == 0


def test_66_ledger_one_generation_behind(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    env.edit("確認", f"{mid}-01", 判断="保留")
    kept = env.ledger.read_bytes()
    assert env.check() == 0
    env.ledger.write_bytes(kept)  # 状態だけが進み、台帳は書かれなかった、という形
    assert env.check() == 0
    assert env.row("確認", f"{mid}-01")["判断"] == "保留"
    # 台帳を書けない回が続いても、ずれは広がらない(世代を進めない)
    env.ledger.write_bytes(kept)
    assert env.check() == 0
    assert env.row("確認", f"{mid}-01")["判断"] == "保留"
    newer = env.ledger.read_bytes()
    assert env.check() == 0
    assert env.check() == 0
    env.ledger.write_bytes(kept)
    assert env.check() == 1  # 2つ以上ずれたら止める
    env.ledger.write_bytes(newer)


def test_unknown_decision_word_stops(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    env.edit("確認", f"{mid}-01", 判断="OK")
    assert env.check() == 1


def test_missing_header_stops(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    env.edit("確認", f"{mid}-01", 判断="保留")
    from openpyxl import load_workbook

    wb = load_workbook(env.ledger)
    wb["確認"].cell(row=1, column=1).value = "はんだん"
    wb.save(env.ledger)
    assert env.check() == 1


def test_25_check_twice_gives_same_ledger(env):
    a, b = two_mails(env, "3,780万円", "37800000")
    first = {name: env.sheet(name) for name in ("確認", "根拠", "一覧", "メール", "写し用")}
    assert env.check() == 0
    assert {name: env.sheet(name) for name in first} == first


def test_backups_are_kept(env):
    mid = env.add(body=body())
    env.ready(mid, [record()])
    for _ in range(14):
        env.check()
    names = sorted(p.name for p in (env.work / "backup").glob("ledger-*"))
    assert len(names) == 10
