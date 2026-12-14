"""AI が書いたファイルの形を確かめる(仕様書 §5)。

形が合わないファイルは、中身を1つも使わない。AI の出力は、信用せずに受け取る。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from .config import Config

MAX_BYTES = 1024 * 1024
# 見本の形(records → items → 項目 → also → source)が入る深さ。数え方: いちばん外の {} が 0、入るたびに 1
MAX_DEPTH = 8
MAX_RECORDS = 20
MAX_ALSO = 5
_NAME_RE = re.compile(r"a[0-9]{2}")
DECISIONS = ("target", "not_target", "unsure")
METHODS = ("reader", "judge")


class Shape(Exception):
    """形が合わない。code は種類だけ(知らないキーの名前などは持たない。§2.3)。"""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _pairs(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise Shape("duplicate_key")
        out[k] = v
    return out


def _walk(obj, depth: int) -> None:
    if depth > MAX_DEPTH:
        raise Shape("too_deep")
    if isinstance(obj, str):
        for ch in obj:
            o = ord(ch)
            if (o < 32 and ch not in "\t\n") or o == 127 or 0x80 <= o <= 0x9F or 0xD800 <= o <= 0xDFFF:
                raise Shape("bad_character")
    elif isinstance(obj, dict):
        for k, v in obj.items():
            _walk(k, depth + 1)
            _walk(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            _walk(v, depth + 1)


def load_strict(path: Path) -> dict:
    data = Path(path).read_bytes()
    if len(data) > MAX_BYTES:
        raise Shape("too_big")
    try:
        doc = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise Shape("not_json") from None
    if not isinstance(doc, dict):
        raise Shape("not_object")
    _walk(doc, 0)
    return doc


def _only(d, allowed: set, required: set) -> None:
    if not isinstance(d, dict):
        raise Shape("wrong_type")
    if set(d) - allowed:
        raise Shape("unknown_key")
    if required - set(d):
        raise Shape("missing_key")


def _source(src, mail: dict) -> None:
    _only(src, {"kind", "name", "page"}, {"kind"})
    kind = src["kind"]
    if kind == "body":
        if len(src) != 1:
            raise Shape("source")
        return
    if kind not in ("attachment", "image"):
        raise Shape("source")
    name = src.get("name")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise Shape("source")
    att = next((a for a in mail["attachments"] if a["name"] == name), None)
    if att is None or att["kind"] == "other":
        raise Shape("source")
    if att["kind"] == "pdf":
        page = src.get("page")
        if type(page) is not int or page < 1 or (att["pages"] is not None and page > att["pages"]):
            raise Shape("source")
    else:
        # 画像の添付には、文字が無い。文字として引くことはできない
        if "page" in src or kind != "image":
            raise Shape("source")


def _value_quote_source(d, mail: dict, allow_null: bool) -> None:
    if not isinstance(d, dict) or "value" not in d:
        raise Shape("missing_key")
    if d["value"] is None:
        if not allow_null or set(d) != {"value"}:
            raise Shape("null_with_extras")
        return
    if not isinstance(d["value"], str) or not isinstance(d.get("quote"), str):
        raise Shape("wrong_type")
    if "source" not in d:
        raise Shape("missing_key")
    _source(d["source"], mail)


def validate_reading(doc: dict, mail_id: str, cfg: Config, mail: dict) -> dict:
    _only(doc, {"schema", "mail_id", "records"}, {"schema", "mail_id", "records"})
    if doc["schema"] != 1 or type(doc["schema"]) is not int or doc["mail_id"] != mail_id:
        raise Shape("header")
    recs = doc["records"]
    if not isinstance(recs, list) or len(recs) > MAX_RECORDS:
        raise Shape("records")
    keys = set(cfg.keys)
    for rec in recs:
        _only(rec, {"items"}, {"items"})
        items = rec["items"]
        if not isinstance(items, dict) or set(items) - keys:
            raise Shape("unknown_key")
        for item in items.values():
            if not isinstance(item, dict) or set(item) - {"value", "quote", "source", "also"}:
                raise Shape("unknown_key")
            also = item.get("also", [])
            _value_quote_source({k: v for k, v in item.items() if k != "also"}, mail, allow_null=True)
            if not isinstance(also, list) or len(also) > MAX_ALSO or (item["value"] is None and "also" in item):
                raise Shape("also")
            for other in also:
                if not isinstance(other, dict) or set(other) - {"value", "quote", "source"}:
                    raise Shape("unknown_key")
                _value_quote_source(other, mail, allow_null=False)
    return doc


def validate_triage(doc: dict, mail_id: str, cfg: Config, mail: dict) -> dict:
    _only(doc, {"schema", "mail_id", "decision", "method", "category", "reason_quote", "source"},
          {"schema", "mail_id", "decision", "method", "category"})
    if doc["schema"] != 1 or type(doc["schema"]) is not int or doc["mail_id"] != mail_id:
        raise Shape("header")
    if doc["decision"] not in DECISIONS or doc["method"] not in METHODS:
        raise Shape("wrong_value")
    cat = doc["category"]
    if not isinstance(cat, str) or (cat and cfg.category(cat) is None):
        raise Shape("category")
    quote = doc.get("reason_quote")
    if doc["method"] == "reader" and not isinstance(quote, str):
        raise Shape("missing_key")
    if quote is not None:
        if not isinstance(quote, str) or "source" not in doc:
            raise Shape("missing_key")
        _source(doc["source"], mail)
    elif "source" in doc:
        raise Shape("source")
    return doc
