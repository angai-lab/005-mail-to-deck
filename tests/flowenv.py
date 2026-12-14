"""通しのテストのためのツール。人が台帳に書く動きは、openpyxl でセルを書いて再現する。"""
import hashlib
import json
import shutil
from pathlib import Path

from openpyxl import load_workbook

from conftest import make_eml
from mail_to_deck import cli

SAMPLE = Path(__file__).resolve().parent.parent / "sample-data" / "config"


def body(addr="みどり台1丁目2番3号", price="3,980万円", name="みどり台ハイツ", area="72.45㎡", extra=""):
    return (f"種別:マンション\n物件名:{name}\n所在地:{addr}\n価格:{price}(税込)\n"
            f"専有面積:{area}\n間取り:3LDK\n{extra}")


def record(addr="みどり台1丁目2番3号", price=("39800000", "3,980万円"), name="みどり台ハイツ", area=("72.45", "72.45㎡"), **more):
    src = {"kind": "body"}
    items = {
        "f_type": {"value": "マンション", "quote": "種別:マンション", "source": src},
        "f_name": {"value": name, "quote": f"物件名:{name}", "source": src},
        "f_address": {"value": addr, "quote": f"所在地:{addr}", "source": src},
        "f_price": {"value": price[0], "quote": f"価格:{price[1]}", "source": src},
        "f_floor_area": {"value": area[0], "quote": f"専有面積:{area[1]}", "source": src},
        "f_layout": {"value": "3LDK", "quote": "間取り:3LDK", "source": src},
    }
    items.update(more)
    return {"items": items}


class Env:
    def __init__(self, tmp_path):
        self.inbox, self.work, self.config = tmp_path / "inbox", tmp_path / "work", tmp_path / "config"
        self.inbox.mkdir()
        shutil.copytree(SAMPLE, self.config)
        self.n = 0

    def add(self, **kw) -> str:
        self.n += 1
        data = make_eml(**kw)
        (self.inbox / f"m{self.n:03d}.eml").write_bytes(data)
        return hashlib.sha256(data).hexdigest()[:16]

    def run(self, command: str) -> int:
        args = [command, "--work", str(self.work)]
        if command != "status":
            args += ["--config", str(self.config)]
        if command == "ingest":
            args += ["--inbox", str(self.inbox)]
        return cli.main(args)

    def ingest(self):
        return self.run("ingest")

    def check(self):
        return self.run("check")

    def build(self):
        return self.run("build")

    def triage(self, mid, decision="target", category="", quote="所在地:", method="reader"):
        doc = {"schema": 1, "mail_id": mid, "decision": decision, "method": method, "category": category}
        if method == "reader":
            doc.update(reason_quote=quote, source={"kind": "body"})
        self.write_ai("triage", mid, doc)

    def reading(self, mid, records):
        self.write_ai("readings", mid, {"schema": 1, "mail_id": mid, "records": records})

    def write_ai(self, folder, mid, doc):
        p = self.work / folder / f"{mid}.json"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")

    def ready(self, mid, records):
        """取り込みから読み取りまでを済ませる。"""
        self.ingest()
        self.triage(mid)
        self.reading(mid, records)
        return self.check()

    @property
    def ledger(self):
        return self.work / "ledger.xlsx"

    def sheet(self, name):
        ws = load_workbook(self.ledger)[name]
        head = [c.value for c in ws[1]]
        return [{h: ("" if v is None else v) for h, v in zip(head, [c.value for c in row])} for row in ws.iter_rows(min_row=2)
                if any(c.value is not None for c in row)]

    def row(self, name, rid, key="行の番号"):
        return next(r for r in self.sheet(name) if r[key] == rid)

    def edit(self, name, rid, key="行の番号", **cells):
        wb = load_workbook(self.ledger)
        ws = wb[name]
        head = {c.value: i for i, c in enumerate(ws[1], 1)}
        for row in ws.iter_rows(min_row=2):
            if row[head[key] - 1].value == rid:
                for h, v in cells.items():
                    ws.cell(row=row[0].row, column=head[h]).value = v
                break
        else:
            raise AssertionError(f"row {rid} not found")
        wb.save(self.ledger)

    def queue(self):
        return json.loads((self.work / "queue.json").read_text(encoding="utf-8"))

    def state(self):
        return json.loads((self.work / "state.json").read_text(encoding="utf-8"))

    def decks(self):
        return sorted(p.name for p in (self.work / "out" / "decks").glob("*.pptx")) if (self.work / "out" / "decks").exists() else []

    def formulas(self):
        wb = load_workbook(self.ledger)
        return [c.coordinate for ws in wb for row in ws.iter_rows() for c in row if c.data_type == "f"]
