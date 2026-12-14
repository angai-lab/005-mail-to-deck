"""型ごとの、値の形・抜き書きからの読み取り・見せ方(仕様書 §6.3、§10.2)。

数は Decimal で扱う。浮動小数は、金額で 1 円の誤差を生むので使わない。
"""
from __future__ import annotations

import datetime
import re
from decimal import Decimal, InvalidOperation

from .textnorm import HYPHENS, norm

TYPES = ("text", "choice", "money", "area", "date", "integer")
NUMERIC = ("money", "area", "integer")

_NUM = r"(?:\d{1,3}(?:,\d{3})+|\d+)"
_HY = "[" + re.escape(HYPHENS) + "]"
_MONEY_RE = re.compile(
    rf"(?P<yen>¥(?P<y>{_NUM}))"
    rf"|(?P<oku>(?P<o>{_NUM})億(?:(?P<om>{_NUM}(?:\.\d+)?)万)?円?)"
    rf"|(?P<man>(?P<m>{_NUM}(?:\.\d+)?)万円?)"
    rf"|(?P<en>(?P<e>{_NUM})円)",
    re.ASCII,
)
_AREA_RE = re.compile(rf"(?<![\d.,])({_NUM}(?:\.\d+)?)㎡", re.ASCII)
_INT_RE = re.compile(rf"(?<![\d.,])({_NUM}(?:\.\d+)?)(?![\d,])", re.ASCII)
_DATE_RES = (
    re.compile(r"(?<!\d)(\d{4})年(\d{1,2})月(\d{1,2})日", re.ASCII),
    re.compile(r"(?<!\d)(\d{4})([/.\-])(\d{1,2})\2(\d{1,2})(?!\d)", re.ASCII),
    re.compile(r"令和(元|\d{1,2})年(\d{1,2})月(\d{1,2})日", re.ASCII),
)
_UNREADABLE = (
    re.compile(r"\d[千百]", re.ASCII),
    re.compile(r"\d\.\d+億", re.ASCII),
    re.compile(r"(?:\d|円|万|億|㎡)(?:~|〜|から|より|以上|以下|程度|前後)", re.ASCII),
    re.compile(r"(?:円|万|億|㎡)台"),
    re.compile(rf"\d{_HY}\d", re.ASCII),
)
_FORMS = {
    "money": re.compile(r"[0-9]{1,15}"),
    "area": re.compile(r"[0-9]{1,7}(?:\.[0-9]{1,2})?"),
    "integer": re.compile(r"[0-9]{1,9}"),
    "date": re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}"),
}


def _dec(text: str) -> Decimal:
    return Decimal(text.replace(",", ""))


def valid_form(ftype: str, value: str, options: dict | None = None) -> bool:
    """AI や人が書いた値が、その型の決まった形か。"""
    if not isinstance(value, str):
        return False
    if ftype == "text":
        return 1 <= len(value) <= 200
    if ftype == "choice":
        return bool(options) and value in options
    if not _FORMS[ftype].fullmatch(value):
        return False
    if ftype == "date":
        try:
            d = datetime.date.fromisoformat(value)
        except ValueError:
            return False
        return 2000 <= d.year <= 2100
    return True


def canonical(ftype: str, value: str) -> str:
    """比べるための形。85.3 と 85.30 を同じにする。"""
    if ftype == "area":
        d = Decimal(value).normalize()
        return format(d, "f")
    if ftype in ("money", "integer"):
        return str(int(value))
    if ftype in ("text", "choice"):
        return norm(value)
    return value


def read_money(text: str) -> list[str]:
    out = []
    for m in _MONEY_RE.finditer(text):
        try:
            if m.group("yen"):
                v = _dec(m.group("y"))
            elif m.group("oku"):
                v = _dec(m.group("o")) * 100_000_000
                if m.group("om"):
                    v += _dec(m.group("om")) * 10_000
            elif m.group("man"):
                v = _dec(m.group("m")) * 10_000
            else:
                v = _dec(m.group("e"))
        except InvalidOperation:
            out.append("?")
            continue
        # 円で割り切れない書き方(3,980.55555万円)は、読めないものとして数える
        out.append(str(int(v)) if v == v.to_integral_value() else "?")
    return out


def read_area(text: str) -> list[str]:
    return [format(_dec(m.group(1)).normalize(), "f") for m in _AREA_RE.finditer(text)]


def read_integer(text: str) -> list[str]:
    out = []
    for m in _INT_RE.finditer(text):
        v = _dec(m.group(1))
        out.append(str(int(v)) if v == v.to_integral_value() else "?")
    return out


def read_date(text: str) -> list[str]:
    found: list[tuple[int, str]] = []
    for k, rx in enumerate(_DATE_RES):
        for m in rx.finditer(text):
            g = m.groups()
            if k == 0:
                y, mo, d = int(g[0]), int(g[1]), int(g[2])
            elif k == 1:
                y, mo, d = int(g[0]), int(g[2]), int(g[3])
            else:
                y = 2018 + (1 if g[0] == "元" else int(g[0]))
                mo, d = int(g[1]), int(g[2])
            try:
                found.append((m.start(), datetime.date(y, mo, d).isoformat()))
            except ValueError:
                found.append((m.start(), "?"))
    return [v for _, v in sorted(found)]


READERS = {"money": read_money, "area": read_area, "integer": read_integer, "date": read_date}


def has_unreadable(text: str) -> bool:
    return any(rx.search(text) for rx in _UNREADABLE)


def in_range(ftype: str, value: str, lo: str | None, hi: str | None) -> bool:
    if ftype not in NUMERIC:
        return True
    v = Decimal(value)
    if lo is not None and v < Decimal(lo):
        return False
    if hi is not None and v > Decimal(hi):
        return False
    return True


def parse_human(ftype: str, text: str) -> str | None:
    """人が台帳に打った値を、決まった形に直す。直せなければ None。"""
    t = text.strip()
    if ftype == "money":
        n = norm(t)
        if _FORMS["money"].fullmatch(n):
            return str(int(n))
        plain = n.removesuffix("円").replace(",", "")
        # 「39,800,000」「39800000円」のように打つ人が多い。桁区切りの位置が正しいものだけ受け取る
        if re.fullmatch(r"[1-9]\d{0,2}(,\d{3})+円?|[1-9]\d*円", n) and _FORMS["money"].fullmatch(plain):
            return str(int(plain))
        got = read_money(n)
        m = _MONEY_RE.fullmatch(n)
        return got[0] if m and len(got) == 1 and got[0] != "?" else None
    if ftype == "area":
        n = norm(t).rstrip("㎡").replace(",", "")
        return format(Decimal(n).normalize(), "f") if _FORMS["area"].fullmatch(n) else None
    if ftype == "integer":
        n = norm(t).replace(",", "")
        return str(int(n)) if _FORMS["integer"].fullmatch(n) else None
    if ftype == "date":
        n = norm(t)
        if valid_form("date", n):
            return n
        got = read_date(n)
        return got[0] if len(got) == 1 and got[0] != "?" and valid_form("date", got[0]) else None
    return t if 1 <= len(t) <= 200 else None


def display(ftype: str, value: str | None) -> str:
    """資料と「根拠」のシートでの見せ方。"""
    if value is None or value == "":
        return "—"
    if ftype == "money":
        v = int(value)
        if v % 10_000:
            return f"{v:,}円"
        man = v // 10_000
        oku, rest = divmod(man, 10_000)
        if oku and rest:
            return f"{oku:,}億{rest:,}万円"
        if oku:
            return f"{oku:,}億円"
        return f"{man:,}万円"
    if ftype == "area":
        return f"{value}㎡"
    if ftype == "date":
        d = datetime.date.fromisoformat(value)
        return f"{d.year}年{d.month}月{d.day}日"
    return value
