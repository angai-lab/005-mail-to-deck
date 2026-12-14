"""確認用のメールで、台帳の出来を測る(仕様書 §13)。

正解の表(file,key,field,value,triage,category,kind,conflict)と、台帳を比べる。
記録は、順番ではなく、鍵(見分けに使う項目。同じ鍵が複数あるときは「 #部屋番号」つき)で合わせる。
いちばん大事な数は「見逃した誤り」(台帳の値が正解と違い、要確認でない)。

使い方: python tools/measure.py --work work --config sample-data/config --answers sample-data/eval-answers.csv
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from openpyxl import load_workbook  # noqa: E402

from mail_to_deck import config as config_mod  # noqa: E402
from mail_to_deck.dedupe import normalize_key  # noqa: E402
from mail_to_deck.textnorm import norm  # noqa: E402

NUMERIC = {"money", "area", "integer"}
KINDS = {"新規": "新規", "重複": "重複の候補", "更新": "更新の候補"}


def sheet(wb, name):
    ws = wb[name]
    head = [c.value for c in ws[1]]
    return [dict(zip(head, ["" if v is None else str(v) for v in row])) for row in ws.iter_rows(min_row=2, values_only=True)
            if any(v is not None for v in row)]


def same(ftype: str, a: str, b: str) -> bool:
    if ftype in NUMERIC:
        try:
            return Decimal(a) == Decimal(b)
        except InvalidOperation:
            return False
    return norm(a) == norm(b)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--answers", required=True, type=Path)
    ap.add_argument("--unit-field", default=None, help="同じ鍵の記録を分ける項目の label(正解の鍵の「 #…」に当たる)")
    args = ap.parse_args(argv)
    cfg = config_mod.load(args.config)
    by_label = {f.label: f for f in cfg.fields}
    ident = [f for f in cfg.fields if f.identity]
    wb = load_workbook(args.work / "ledger.xlsx")
    rows = sheet(wb, "確認") + sheet(wb, "一覧")
    flagged, image = set(), set()
    for b in sheet(wb, "根拠"):
        if b["要確認の理由"]:
            flagged.add((b["行の番号"], b["項目"]))
        if b["値の種類"] == "画像から読んだ値":
            image.add((b["行の番号"], b["項目"]))
    mails = {m["ファイルの名前"]: m for m in sheet(wb, "メール")}

    def row_key(r) -> str:
        return "␟".join(normalize_key(r[f.label], f.normalize) for f in ident)

    def answer_key(text: str) -> tuple[str, str]:
        base, _, unit = text.partition(" #")
        return normalize_key(base, ident[0].normalize), unit.strip()

    answers = defaultdict(lambda: defaultdict(dict))
    triage, kinds = {}, {}
    for a in csv.DictReader(args.answers.open(encoding="utf-8")):
        triage[a["file"]] = (a["triage"], a["category"])
        if a["key"]:
            answers[a["file"]][a["key"]][a["field"]] = (a["value"], a.get("conflict", "0") == "1")
            kinds[(a["file"], a["key"])] = a["kind"]

    # 振り分け
    t = Counter()
    for file, (want, cat) in sorted(triage.items()):
        status = mails.get(file, {}).get("状態", "(無い)")
        if status.startswith("要確認(対象") or status == "振り分け待ち":
            got = "unsure"
        elif status.startswith("対象外"):
            got = "not_target"
        elif status.startswith(("読み取り", "要確認(読み取れない")):
            got = "target"
        else:
            got = "other"
        if got == "unsure":
            t["人に回す"] += 1
        elif got == want and (want == "target" or cat in status or status == "対象外"):
            t["正しい"] += 1
        else:
            t["誤り"] += 1
            print(f"  振り分けの誤り {file}: 正解 {want} / 台帳 {status}")
    print("振り分け: " + "、".join(f"{k} {t[k]}" for k in ("正しい", "誤り", "人に回す")) + f"(分母 {len(triage)})")

    total, per_type = Counter(), defaultdict(Counter)
    missing_records = extra_records = by_order = 0
    kind_right = kind_wrong = 0
    for file, recs in sorted(answers.items()):
        mine = [r for r in rows if r["ファイルの名前"] == file]
        used = set()
        # 1回め: 鍵で合わせる。2回め: 鍵が台帳で空の行(鍵の項目を止めた行)を、同じ値の多さ、次に並びの順で合わせる
        pairs = {}
        for key in recs:
            base, unit = answer_key(key)
            cand = [r for r in mine if r["行の番号"] not in used and row_key(r) == base
                    and (not unit or not args.unit_field or norm(r.get(args.unit_field, "")) == norm(unit))]
            if cand:
                pairs[key] = cand[0]
                used.add(cand[0]["行の番号"])
        for key, fields in recs.items():
            if key in pairs:
                continue
            rest = [r for r in mine if r["行の番号"] not in used and not row_key(r)]
            if rest:
                def score(r):
                    return sum(1 for label, (want, _c) in fields.items()
                               if label in by_label and r.get(label, "") and want and same(by_label[label].type, r[label], want))
                best = max(rest, key=score)  # 同点なら、台帳の並びで先の行
                pairs[key] = best
                used.add(best["行の番号"])
                by_order += 1
        for key, fields in recs.items():
            r = pairs.get(key)
            if r is None:
                missing_records += 1
                print(f"  欠けた記録 {file}: {key}")
                continue
            want_kind = KINDS.get(kinds[(file, key)], kinds[(file, key)])
            if r["種類"] == want_kind:
                kind_right += 1
            else:
                kind_wrong += 1
                print(f"  種類が違う {file}: {key}: 正解 {want_kind} / 台帳 {r['種類']}")
            for label, (want, _conflict) in fields.items():
                f = by_label.get(label)
                if f is None:
                    continue
                got = r.get(label, "")
                is_flagged = (r["行の番号"], label) in flagged
                equal = (got == "" and want == "") or (got != "" and want != "" and same(f.type, got, want))
                if (r["行の番号"], label) in image:
                    cls = "画像の値(正解と同じ)" if equal else "画像の値(正解と違う)"
                elif is_flagged:
                    # 空で止めた項目は、人が埋める手間になるもの(正解に値がある)と、もともと空が正解のものに分ける
                    cls = ("止めた(空。正解には値がある)" if want else "止めた(空。正解も空)") if got == "" else ("止めた(正解と同じ)" if equal else "止めた(正解と違う)")
                elif equal:
                    cls = "一致"
                elif got == "":
                    cls = "読み落とし"
                else:
                    cls = "見逃した誤り"
                total[cls] += 1
                per_type[f.type][cls] += 1
                if cls in ("見逃した誤り", "読み落とし", "画像の値(正解と違う)"):
                    print(f"  {cls} {file}: {key}: {label}: 正解「{want}」/ 台帳「{got}」")
        extra = [r for r in mine if r["行の番号"] not in used]
        extra_records += len(extra)
        for r in extra:
            print(f"  余分な記録 {file}: 行 {r['行の番号']}")
    order = ["一致", "止めた(空。正解には値がある)", "止めた(空。正解も空)", "止めた(正解と同じ)", "止めた(正解と違う)", "画像の値(正解と同じ)", "画像の値(正解と違う)", "読み落とし", "見逃した誤り"]
    n = sum(total.values())
    print(f"項目(分母 {n}): " + "、".join(f"{k} {total[k]}" for k in order))
    for ftype in sorted(per_type):
        c = per_type[ftype]
        print(f"  {ftype}(分母 {sum(c.values())}): " + "、".join(f"{k} {c[k]}" for k in order if c[k]))
    print(f"記録: 欠けた {missing_records}、余分 {extra_records}(鍵が空で、値と並びで合わせた {by_order})。種類: 正しい {kind_right}、違う {kind_wrong}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
