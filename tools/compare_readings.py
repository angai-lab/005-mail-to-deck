"""台帳の「確認」のシートの値を、正解の表と比べる。

出すのは3つ: 正しい / 誤り(違う値が台帳に出た) / 空(正しい値があるのに、台帳では空。人が埋める)。
「誤り」が、いちばん困る。空は、手間が増えるだけで、まちがった資料にはならない。

使い方: python tools/compare_readings.py --work work --answers sample-data/dev-answers-readings.csv
"""
import argparse
import csv
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path

from openpyxl import load_workbook


def same(a: str, b: str) -> bool:
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return a == b


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--answers", required=True, type=Path)
    args = ap.parse_args(argv)
    ws = load_workbook(args.work / "ledger.xlsx")["確認"]
    head = [c.value for c in ws[1]]
    rows = {}
    for row in ws.iter_rows(min_row=2, values_only=True):
        d = dict(zip(head, row))
        if d.get("行の番号"):
            rows[(d["ファイルの名前"], int(str(d["行の番号"]).rsplit("-", 1)[1]))] = d
    right = wrong = empty = extra = missing = 0
    for a in csv.DictReader(args.answers.open(encoding="utf-8")):
        d = rows.get((a["file"], int(a["record"])))
        where = f"{a['file']} の {a['record']} 件め {a['field']}"
        if d is None:
            missing += 1
            print(f"  行が無い {where}")
            continue
        got = "" if d.get(a["field"]) is None else str(d[a["field"]])
        if a["value"] == "":
            if got == "":
                right += 1
            else:
                extra += 1
                print(f"  空のはずが値あり {where}: {got}")
        elif got == "":
            empty += 1
            print(f"  空 {where}(正解 {a['value']})")
        elif same(got, a["value"]):
            right += 1
        else:
            wrong += 1
            print(f"  誤り {where}: 正解 {a['value']} / 台帳 {got}")
    print(f"正しい {right}、誤り {wrong}、空のはずが値あり {extra}、空(人が埋める) {empty}、行が無い {missing}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
