"""同じものかを見分ける(仕様書 §7.2)。決めるのは人。ここは候補を出すだけ。"""
from __future__ import annotations

import re
import unicodedata

from .config import Config
from .textnorm import HYPHENS, SEP
from .values import canonical

NEW, DUP, UPDATE = "新規", "重複の候補", "更新の候補"
_HY_RE = re.compile("[" + re.escape(HYPHENS) + "ｰ]")
_KANJI = "一二三四五六七八九"
_KANJI_RE = re.compile(r"([一二三四五六七八九十]{1,3})丁目")


def _kanji_number(text: str) -> str | None:
    if "十" not in text:
        return str(_KANJI.index(text) + 1) if len(text) == 1 else None
    left, _, right = text.partition("十")
    if len(left) > 1 or len(right) > 1 or "十" in right:
        return None
    tens = _KANJI.index(left) + 1 if left else 1
    ones = _KANJI.index(right) + 1 if right else 0
    return str(tens * 10 + ones)


def normalize_key(value: str, how: str) -> str:
    s = unicodedata.normalize("NFKC", value)
    s = "".join(s.split()).lower()
    s = _HY_RE.sub("-", s)
    if how == "address_ja":
        s = _KANJI_RE.sub(lambda m: (_kanji_number(m.group(1)) or m.group(1)) + "丁目", s)
        s = re.sub(r"(\d)丁目", r"\1-", s)
        s = re.sub(r"(\d)番地", r"\1-", s)
        s = re.sub(r"(\d)[番号](?=\d|$)", r"\1-", s)
    return s.rstrip("-")


def record_key(cfg: Config, values: dict) -> str | None:
    parts = []
    for f in cfg.fields:
        if not f.identity:
            continue
        v = values.get(f.key)
        if not v:
            return None
        parts.append(normalize_key(v, f.normalize))
    return SEP.join(parts)


def compare(cfg: Config, mine: dict, theirs: dict) -> tuple[str, list[str], bool]:
    """種類、違う項目の名前、比べられない項目があるか。"""
    for f in cfg.fields:
        if f.watch and bool(mine.get(f.key)) != bool(theirs.get(f.key)):
            return UPDATE, [], True
    differ = []
    for f in cfg.fields:
        if f.identity:
            continue
        a, b = mine.get(f.key), theirs.get(f.key)
        if a and b and canonical(f.type, a) != canonical(f.type, b):
            differ.append(f)
    if not differ:
        return DUP, [], False
    names = [] if all(f.watch for f in differ) else [f.label for f in differ]
    return UPDATE, names, False
