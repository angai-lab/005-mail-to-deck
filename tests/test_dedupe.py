"""仕様書 §7.2 と §14 の 17・18・19・46・56。"""
from pathlib import Path

from mail_to_deck.config import Config, Field
from mail_to_deck.dedupe import DUP, UPDATE, compare, normalize_key, record_key

CFG = Config(
    folder=Path("."),
    fields=(
        Field("f_addr", "所在地", "text", identity=True, normalize="address_ja"),
        Field("f_price", "価格", "money", watch=True),
        Field("f_fee", "管理費", "money", watch=True),
        Field("f_plan", "間取り", "text"),
    ),
    template=Path("."), name_field=None, target_description="", categories=(), transfer=(), lint_words=(),
)


def test_17_address_spellings():
    want = "みどり台1-2-3"
    for s in ("みどり台1丁目2番3号", "みどり台1-2-3", "みどり台一丁目２番３号", "みどり台1丁目2番地3", "みどり台 1ー2ー3"):
        assert normalize_key(s, "address_ja") == want, s
    assert normalize_key("みどり台二十三丁目4番5号", "address_ja") == "みどり台23-4-5"
    assert normalize_key("みどり台十丁目1番", "address_ja") == "みどり台10-1"


def test_18_names_are_not_changed():
    assert normalize_key("緑町ハイツ3番館", "address_ja") == "緑町ハイツ3番館"
    assert normalize_key("一番町", "address_ja") == "一番町"
    assert normalize_key("みどり台1丁目2番3号", "plain") == "みどり台1丁目2番3号"


def test_key_needs_every_identity_field():
    assert record_key(CFG, {"f_addr": "みどり台1丁目2番3号"}) == "みどり台1-2-3"
    assert record_key(CFG, {"f_addr": None}) is None


def test_duplicate_and_update():
    a = {"f_price": "39800000", "f_plan": "3LDK"}
    assert compare(CFG, a, {"f_price": "39800000", "f_plan": "３ＬＤＫ"}) == (DUP, [], False)
    assert compare(CFG, a, {"f_price": "37800000", "f_plan": "3LDK"}) == (UPDATE, [], False)
    assert compare(CFG, a, {"f_price": "39800000", "f_plan": "2LDK"}) == (UPDATE, ["間取り"], False)


def test_46_watch_empty_on_one_side():
    assert compare(CFG, {"f_price": None, "f_plan": "3LDK"}, {"f_price": "39800000", "f_plan": "3LDK"}) == (UPDATE, [], True)


def test_56_watch_empty_on_both_sides():
    a = {"f_price": "39800000", "f_plan": "3LDK"}
    assert compare(CFG, a, dict(a)) == (DUP, [], False)
