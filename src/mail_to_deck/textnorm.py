"""原文と抜き書きを、同じ決まりでそろえる(仕様書 §6.2)。

なぜそろえるか: 全角と半角、空白、改行、単位の書き方の違いで「原文に無い」と
誤って落とさないため。一方で、囲みの数字などが普通の数字に化けて、原文に無い数が
「ある」ことにならないよう、そういう字は先に区切りの印に変える。
"""
from __future__ import annotations

import unicodedata
from bisect import bisect_left, bisect_right

SEP = "␟"
HYPHENS = "-‐‑–—―−ー"
_DIGITS = "0123456789０１２３４５６７８９"
_ASCII_DIGITS = "0123456789"
_SQUARE_M = "㎡"


def _is_digit(ch: str) -> bool:
    return ch in _ASCII_DIGITS


def _step1(text: str) -> str:
    out = []
    for i, ch in enumerate(text):
        if ch in _DIGITS or ch == _SQUARE_M or ch.isascii():
            out.append(ch)
            continue
        if ch == "²" and i > 0 and text[i - 1] in "mｍ":
            out.append(ch)
            continue
        folded = unicodedata.normalize("NFKC", ch)
        out.append(SEP if any(c in _ASCII_DIGITS for c in folded) else ch)
    return "".join(out)


def normalize(text: str) -> tuple[str, list[int]]:
    """そろえた文字と、行の切れ目の場所(そろえた文字の中の位置)を返す。"""
    s = unicodedata.normalize("NFKC", _step1(text))
    for old in ("m2", "平方メートル", "平米"):
        s = s.replace(old, _SQUARE_M)
    out: list[str] = []
    breaks: list[int] = []
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if not ch.isspace():
            out.append(ch)
            i += 1
            continue
        j = i
        has_newline = False
        while j < n and s[j].isspace():
            has_newline = has_newline or s[j] in "\n\r"
            j += 1
        # 数字と数字の間の空白は、つなげると別の数になるので、印を残す
        if out and _is_digit(out[-1]) and j < n and _is_digit(s[j]):
            out.append(SEP)
        if has_newline and (not breaks or breaks[-1] != len(out)):
            breaks.append(len(out))
        i = j
    return "".join(out), breaks


def norm(text: str) -> str:
    return normalize(text)[0]


def find_all(hay: str, needle: str) -> list[int]:
    if not needle:
        return []
    found, start = [], 0
    while True:
        k = hay.find(needle, start)
        if k < 0:
            return found
        found.append(k)
        start = k + 1


def line_bounds(breaks: list[int], a: int, b: int, total: int) -> tuple[int, int]:
    """位置 a〜b を含む行の、始まりと終わり。"""
    k = bisect_right(breaks, a)
    start = breaks[k - 1] if k else 0
    k = bisect_left(breaks, b)
    end = breaks[k] if k < len(breaks) else total
    return start, end
