"""状態のファイル(仕様書 §9)。台帳は、この状態と取り込んだファイルから作り直せる。"""
from __future__ import annotations

import json
from pathlib import Path

from .errors import StopError
from .fsutil import write_json

SCHEMA = 1


def empty() -> dict:
    return {
        "schema": SCHEMA,
        "generation": 0,
        "ledger_hash": None,
        "next_seq": 1,
        "next_property": 1,
        "mails": {},
        "rows": {},
        "notices": [],
        "transfer": {},
    }


def path(work: Path) -> Path:
    return Path(work) / "state.json"


def load(work: Path) -> dict:
    p = path(work)
    if not p.exists():
        return empty()
    try:
        with open(p, encoding="utf-8") as fh:
            st = json.load(fh)
        if st.get("schema") != SCHEMA or not isinstance(st.get("mails"), dict):
            raise ValueError
    except (ValueError, OSError):
        raise StopError(
            "state.json が読めません。backup/ から、同じ世代の台帳と state.json の組を戻してください"
            "(その後の書き込みは消えます。§8.7)"
        ) from None
    for key, value in empty().items():
        st.setdefault(key, value)
    return st


def save(work: Path, st: dict) -> None:
    write_json(path(work), st)


def mail_entry() -> dict:
    return {
        "sha": None,
        "files": {},
        "error": None,
        "retreats": {"reading": 0, "triage": 0},
        "was_read": False,
        "fixed_reading": None,
        "human": {"target": "", "seen_target": ""},
    }
