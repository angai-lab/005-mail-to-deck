"""振り分けの結果を、正解の表と比べる。出すのは、正しい数・誤った数・人に回した数。

使い方: python tools/compare_triage.py --work work --answers sample-data/dev-mails/answers-triage.csv [--triage work/triage]
"""
import argparse
import csv
import json
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--answers", required=True, type=Path)
    ap.add_argument("--triage", type=Path)
    args = ap.parse_args(argv)
    folder = args.triage or (args.work / "triage")
    by_file = {}
    for mail in sorted((args.work / "mails").glob("*/mail.json")):
        doc = json.loads(mail.read_text(encoding="utf-8"))
        by_file[doc["file"]] = doc["mail_id"]
    right = wrong = unsure = missing = 0
    for row in csv.DictReader(args.answers.open(encoding="utf-8")):
        path = folder / f"{by_file.get(row['file'], '-')}.json"
        if not path.exists():
            missing += 1
            print(f"  無い     {row['file']}")
            continue
        got = json.loads(path.read_text(encoding="utf-8"))
        same = got["decision"] == row["triage"] and (got["decision"] != "not_target" or got["category"] == row["category"])
        if got["decision"] == "unsure":
            unsure += 1
            mark = "人に回す"
        elif same:
            right += 1
            mark = "正しい  "
        else:
            wrong += 1
            mark = "誤り    "
        print(f"  {mark} {row['file']}: 正解 {row['triage']} {row['category']} / 結果 {got['decision']} {got['category']}")
    print(f"正しい {right}、誤り {wrong}、人に回す {unsure}、結果が無い {missing}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
