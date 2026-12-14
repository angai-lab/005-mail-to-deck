"""AI が書いた値を、原文と照らして確かめる(仕様書 §6)。

確かめられるのは「その場所に、その形で書かれているか」まで。
その値がその項目の値として正しいかは、ここでは分からない(§0)。
"""
from __future__ import annotations

import re

from dataclasses import dataclass, field

from .config import Field
from .textnorm import HYPHENS, find_all, line_bounds, norm
from .values import NUMERIC, READERS, canonical, has_unreadable, in_range, valid_form

_NUMCH = "0123456789,."
_UNITS = "億万千"
_TAIL_WORDS = ("以上", "以下", "程度", "前後", "から", "より")
_ARROWS = "→⇒➡➔⇨"
_ARROW_WORDS = ("->", "=>")
_TILDES = "~〜∼"
_PAREN_RE = re.compile(r"^(?:\([^()]{0,20}\))+")

REASONS = {
    "quote_length": "根拠の一節の長さが決まりの外(4〜200字)",
    "quote_missing": "根拠の一節が原文に無い",
    "quote_cut": "根拠の一節が、数の途中で切られている",
    "image_on_text": "文字のあるページなのに、画像から読んだことになっている",
    "image": "画像から読んだ値。原本を見て確かめる",
    "source": "出どころが読めない(開けない添付など)",
    "type": "値の形が、型の決まりに合わない",
    "not_in_quote": "根拠の一節の中に、その値が、決まった形で書かれていない",
    "mixed": "根拠の一節の中に、違う値が混ざっている",
    "unreadable": "読まない書き方(範囲・千円単位など)が入っている",
    "near": "すぐ前後に、範囲や変更を示す印がある",
    "anchor": "根拠の一節に、目印の語が無い",
    "avoid": "根拠の一節か、そのすぐ前に、避ける語がある",
    "other_option": "ほかの選べる値を表す語が入っている",
    "range": "値が、決めた範囲の外",
    "also": "もう一方の根拠が確かめられない",
    "conflict": "出どころによって値が違う",
    "other_value": "同じ出どころの、目印の語のある別の行に、違う値がある。どちらが正しいか、原本を見る",
}


@dataclass
class Source:
    """照らし合わせの相手。text が None なら、文字が取れない場所(画像など)。"""

    label: str
    text: str | None
    breaks: list[int] = field(default_factory=list)
    image_ok: bool = False
    readable: bool = True


@dataclass
class Checked:
    value: str | None  # 台帳に出す値(確かめを通ったか、画像から読んだ値)。出さないなら None
    reasons: list[str] = field(default_factory=list)
    quote_found: bool = False
    claimed: str | None = None  # AI が書いた値(未確認のものを分けて見せるため)
    quote: str | None = None
    label: str = ""
    image: bool = False
    details: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.reasons


def _boundary_ok(hay: str, a: int, b: int, q: str, text_type: bool = False) -> bool:
    if q[0] in _NUMCH and a > 0 and hay[a - 1] in _NUMCH + _UNITS:
        return False
    # 「1億2,000万円」を「億2,000万円」で切る形
    if q[0] in _UNITS and a > 0 and hay[a - 1] in _NUMCH:
        return False
    if q[-1] in _NUMCH + _UNITS and b < len(hay) and hay[b] in _NUMCH + _UNITS + "円":
        return False
    # 文字の項目: 「1-2-3」を「1-2」で止める切り方を通さない(見分けの鍵が、別のものになるため)
    if text_type and q[-1].isdigit() and b + 1 < len(hay) and hay[b] in HYPHENS and hay[b + 1].isalnum():
        return False
    return True


def _near_ok(fld: Field, hay: str, breaks: list[int], a: int, b: int, q: str) -> bool:
    start, end = line_bounds(breaks, a, b, len(hay))
    # 「3,980万円(税込)〜4,280万円」のように、かっこの注記をはさんだ印も見る
    tail = _PAREN_RE.sub("", hay[b:end])
    head = hay[max(start, a - 3) : a]
    words = _TAIL_WORDS + (("台",) if fld.type in ("money", "area") else ())
    if tail.startswith(words) or any(c in tail[:3] for c in _ARROWS + _TILDES) or any(w in tail[:4] for w in _ARROW_WORDS):
        return False
    if len(tail) >= 2 and tail[0] in HYPHENS and tail[1].isdigit():
        return False
    if any(c in head for c in _TILDES):
        return False
    if q[0].isdigit() and a - start >= 2 and hay[a - 1] in HYPHENS and hay[a - 2].isdigit():
        return False
    return True


def _lines(hay: str, breaks: list[int], a: int, b: int) -> list[str]:
    cuts = [a] + [k for k in breaks if a < k < b] + [b]
    return [hay[cuts[i] : cuts[i + 1]] for i in range(len(cuts) - 1)]


def _anchor_line_ok(fld: Field, hay: str, breaks: list[int], a: int, b: int, want: str) -> bool:
    """目印の語と数が、同じ行にあるか(別の行の目印を借りて、別の項目の数を通さないため)。

    「見出しだけの行」の次の行が数で始まる形(表から取り出した文字に多い)は、通す。
    """
    anchors = [w for w in map(norm, fld.anchors) if w]
    segs = _lines(hay, breaks, a, b)
    for i, seg in enumerate(segs):
        if want not in READERS[fld.type](seg):
            continue
        if any(w in seg for w in anchors):
            return True
        prev = segs[i - 1] if i else ""
        label_only = any(w in prev and len(prev) <= len(w) + 8 for w in anchors) and not any(c.isdigit() for c in prev)
        if label_only and seg.lstrip(":¥\\約")[:1].isdigit():
            return True
    return False


def _other_values(fld: Field, src: "Source", want: str) -> bool:
    """同じ出どころに、目印の語のついた、違う値があるか。AI が挙げなかった値を、プログラムが自分で探す。"""
    anchors = [w for w in map(norm, fld.anchors) if w]
    avoid = [w for w in map(norm, fld.avoid) if w]
    for seg in _lines(src.text, src.breaks, 0, len(src.text)):
        if not any(w in seg for w in anchors) or any(w in seg for w in avoid):
            continue
        if any(v not in (want, "?") for v in READERS[fld.type](seg)):
            return True
    return False


def _avoid_before(fld: Field, hay: str, breaks: list[int], a: int, b: int) -> bool:
    start, _ = line_bounds(breaks, a, b, len(hay))
    head = hay[max(start, a - 6) : a]
    return any(w and w in head for w in map(norm, fld.avoid))


def _text_in_quote(value: str, q: str) -> bool:
    v = norm(value)
    edge = "0123456789.," + HYPHENS
    for k in find_all(q, v):
        e = k + len(v)
        if v[0].isdigit() and k > 0 and q[k - 1] in edge:
            continue
        if v[-1].isdigit() and e < len(q) and q[e] in edge:
            continue
        return True
    return False


def _check_one(fld: Field, value, quote, src: Source | None, scan: bool = False) -> Checked:
    res = Checked(value=None, claimed=value if isinstance(value, str) else None)
    res.quote = quote if isinstance(quote, str) else None
    res.label = src.label if src else ""
    if src is None or not src.readable:
        res.reasons.append("source")
        return res
    type_ok = valid_form(fld.type, value, fld.options)
    if src.text is None:
        # 画像: 機械では確かめられない。形と範囲だけ見て、値は人に見せる
        res.image = True
        if not src.image_ok:
            res.reasons.append("image_on_text")
            return res
        if not type_ok:
            res.reasons.append("type")
            return res
        if not in_range(fld.type, value, fld.min, fld.max):
            res.reasons.append("range")
            return res
        res.value = canonical(fld.type, value) if fld.type in NUMERIC else value
        res.reasons.append("image")
        return res

    if not isinstance(quote, str) or not 4 <= len(quote) <= 200:
        res.reasons.append("quote_length")
        return res
    q = norm(quote)
    hits = find_all(src.text, q) if q else []
    if not hits:
        res.reasons.append("quote_missing")
        return res
    good = [a for a in hits if _boundary_ok(src.text, a, a + len(q), q, fld.type == "text")]
    if not good:
        res.reasons.append("quote_cut")
        return res
    res.quote_found = True

    if not type_ok:
        res.reasons.append("type")
    elif fld.type == "text":
        if not _text_in_quote(value, q):
            res.reasons.append("not_in_quote")
    elif fld.type == "choice":
        mine = [norm(w) for w in fld.options[value]]
        if not any(w and w in q for w in mine):
            res.reasons.append("not_in_quote")
        others = [norm(w) for k, ws in fld.options.items() if k != value for w in ws]
        # 自分の語に含まれる語(片方がもう片方を含む組)は、ほかの値の語として数えない
        if any(w and w in q and not any(w in m for m in mine) for w in others):
            res.reasons.append("other_option")
    else:
        found = READERS[fld.type](q)
        want = canonical(fld.type, value)
        if not found or want not in found:
            res.reasons.append("not_in_quote")
        elif any(v != want for v in found):
            res.reasons.append("mixed")
        if fld.type in NUMERIC and has_unreadable(q):
            res.reasons.append("unreadable")

    if fld.anchors and not any(w and w in q for w in map(norm, fld.anchors)):
        res.reasons.append("anchor")
    elif fld.anchors and fld.type in NUMERIC and type_ok and "not_in_quote" not in res.reasons:
        want_n = canonical(fld.type, value)
        if not any(_anchor_line_ok(fld, src.text, src.breaks, a, a + len(q), want_n) for a in good):
            res.reasons.append("anchor")
    # 「すぐ前後」と「直前の避ける語」は、同じ1か所で両方を満たす場所があれば通す(§6.2)
    numeric = fld.type in NUMERIC
    near = {a: (not numeric) or _near_ok(fld, src.text, src.breaks, a, a + len(q), q) for a in good}
    clean = {a: not _avoid_before(fld, src.text, src.breaks, a, a + len(q)) for a in good}
    if any(w and w in q for w in map(norm, fld.avoid)):
        res.reasons.append("avoid")
        if not any(near.values()):
            res.reasons.append("near")
    elif not any(near[a] and clean[a] for a in good):
        if not any(clean.values()):
            res.reasons.append("avoid")
        if not any(near.values()) or any(clean.values()):
            res.reasons.append("near")
    if type_ok and not in_range(fld.type, value, fld.min, fld.max):
        res.reasons.append("range")
    if scan and not res.reasons and fld.anchors and fld.type in NUMERIC and _other_values(fld, src, canonical(fld.type, value)):
        res.reasons.append("other_value")
    if not res.reasons:
        res.value = canonical(fld.type, value) if fld.type in NUMERIC else value
    return res


def check_item(fld: Field, item: dict, resolve, scan: bool = False) -> Checked:
    """項目1つを確かめる。resolve は、出どころ(dict)から Source を返す(無ければ None)。

    scan: 同じ出どころの中の、AI が挙げていない別の値も探すか。1通に記録が1件のときだけ使う
    (複数の記録があるメールでは、ほかの記録の値が必ず見つかるので、役に立たない)。
    """
    if item.get("value") is None:
        return Checked(value=None)
    main = _check_one(fld, item["value"], item.get("quote"), resolve(item.get("source")), scan)
    seen = []
    if main.value is not None:
        seen.append((main.label, main.value))
    for other in item.get("also") or []:
        sub = _check_one(fld, other.get("value"), other.get("quote"), resolve(other.get("source")))
        if sub.value is None:
            if "also" not in main.reasons:
                main.reasons.append("also")
        else:
            seen.append((sub.label, sub.value))
    if len({canonical(fld.type, v) for _, v in seen}) > 1:
        main.reasons.append("conflict")
        main.details = [f"{label}: {v}" for label, v in seen]
    # 画像の値だけは、要確認でも見せる。ほかは、落ちたら空にする(§6.1)
    if main.reasons and not (main.image and main.reasons == ["image"]):
        main.value = None
    return main
