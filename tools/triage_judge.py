"""振り分けを、判定専用の AI(TypeSafe の Jev)に聞くツール。プログラムの本体からは呼ばない。

注意: このツールは、メールの件名・本文・添付の文字を、外のサービス(api.typesafe.ai)に送る。
だから、送ると明記した引数を付けないと、送らない。鍵は --key-file でファイルから読む(環境変数 TYPESAFE_API_KEY でもよい。
コマンドの行に鍵そのものを書くと、シェルの履歴や会話の記録に残るので、書かない)。
鍵・送った文・返ってきた全文・通信の誤りの文は、画面にもファイルにも出さない。

使い方:
  python tools/triage_judge.py --work work --config sample-data/config            # 送る通数だけを出す
  python tools/triage_judge.py --work work --config sample-data/config --send-mail-text-to-external-service
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from mail_to_deck import config as config_mod  # noqa: E402
from mail_to_deck.fsutil import read_json, write_json  # noqa: E402

API_URL = "https://api.typesafe.ai/v1/systemone"
HIGH, LOW = 0.8, 0.2
SHORT_BODY = 40
MAX_CHARS = 6000


def decide(target: float, others: dict[str, float]) -> tuple[str, str]:
    """点数から、振り分けと種類の名前を決める。あいだの点は、人に回す。"""
    if others:
        name, top = max(others.items(), key=lambda kv: kv[1])
        if top >= HIGH:
            # 対象らしさも残っているメール(案内と広告が1通に入っている、など)は、対象外にしない
            return ("not_target", name) if target <= LOW else ("unsure", "")
    if target >= HIGH and all(v <= LOW for v in others.values()):
        return "target", ""
    return "unsure", ""


def questions(cfg) -> dict:
    qs = {"q_target": {"type": "noul", "instructions": f"このメールは、次に当たる: {cfg.target_description}"}}
    for i, cat in enumerate(cfg.categories):
        qs[f"q_cat{i}"] = {"type": "noul", "instructions": f"このメールは、次に当たる: {cat.description}"}
    return qs


def mail_text(folder: Path, doc: dict) -> tuple[str, bool, bool]:
    """送る文字、「聞かずに人に回すか」、「長くて切ったか」。画像は送れないので、文字の少ないメールは聞かない。"""
    body = (folder / "body.txt").read_text(encoding="utf-8")
    parts = [f"件名: {doc['subject']}", body]
    for att in doc["attachments"]:
        for page in sorted(folder.glob(f"{att['name']}.p*.txt")):
            parts.append(page.read_text(encoding="utf-8"))
    skip = len("".join(body.split())) < SHORT_BODY and bool(doc["attachments"])
    whole = "\n".join(parts)
    return whole[:MAX_CHARS], skip, len(whole) > MAX_CHARS


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None


def ask(key: str, state: str, qs: dict) -> dict:
    body = json.dumps({"state": state, "model": "jev-latest", "questions": qs}).encode("utf-8")
    req = urllib.request.Request(API_URL, data=body, method="POST",
                                 headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    # 転送に従わない。鍵のついた見出しを、別の行き先に送らないため
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=30) as res:
        return json.load(res)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--work", required=True, type=Path)
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--out", type=Path, help="書く先(省くと work/triage)。比べるときは、別のフォルダを指す")
    ap.add_argument("--all", action="store_true", help="振り分け待ちに限らず、取り込めたメールをすべて聞く(比べるとき用)")
    ap.add_argument("--send-mail-text-to-external-service", dest="send", action="store_true")
    ap.add_argument("--key-file", type=Path, help="鍵だけを書いたファイル")
    args = ap.parse_args(argv)

    cfg = config_mod.load(args.config)
    state = read_json(args.work / "state.json")
    if args.all:
        ids = sorted(m for m, e in state["mails"].items() if not e["error"])
    else:
        ids = read_json(args.work / "queue.json")["triage"]
    print(f"聞くメール: {len(ids)} 通。1通につき質問 {len(cfg.categories) + 1} 個")
    if not args.send:
        print("送っていません。送るには --send-mail-text-to-external-service を付けます(メールの文字が外のサービスに送られます)")
        return 0
    key = os.environ.get("TYPESAFE_API_KEY")
    if not key and args.key_file:
        try:
            key = args.key_file.expanduser().read_text(encoding="utf-8").strip()
        except OSError:
            key = None
    if not key:
        print("止めました: 鍵がありません。--key-file で、鍵だけを書いたファイルを指してください", file=sys.stderr)
        return 1

    out = args.out or (args.work / "triage")
    qs = questions(cfg)
    counts = {"target": 0, "not_target": 0, "unsure": 0}
    failed, skipped, seconds, usage = 0, 0, [], {}
    for mid in ids:
        folder = args.work / "mails" / mid
        doc = read_json(folder / "mail.json")
        text, skip, cut = mail_text(folder, doc)
        if skip:
            decision, category = "unsure", ""
            skipped += 1
        else:
            t0 = time.monotonic()
            try:
                res = ask(key, text, qs)
                answers = res["answers"]
                target = float(answers["q_target"]["noul"])
                others = {c.name: float(answers[f"q_cat{i}"]["noul"]) for i, c in enumerate(cfg.categories)}
            except urllib.error.HTTPError as e:
                # 誤りの文には、送った文や鍵が入りうる。状態の番号だけを出す
                print(f"  {mid}: 通信の誤り(状態 {e.code})", file=sys.stderr)
                failed += 1
                continue
            except Exception as e:  # noqa: BLE001
                print(f"  {mid}: 誤り({type(e).__name__})", file=sys.stderr)
                failed += 1
                continue
            seconds.append(time.monotonic() - t0)
            for k, v in (res.get("usage") or {}).items():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    usage[k] = usage.get(k, 0) + v
            decision, category = decide(target, others)
            if cut and decision == "not_target":
                # 送っていない後ろの部分に、案内があるかもしれない
                decision, category = "unsure", ""
        counts[decision] += 1
        write_json(out / f"{mid}.json", {"schema": 1, "mail_id": mid, "decision": decision, "method": "judge", "category": category})
    print("結果: " + "、".join(f"{k} {v}" for k, v in counts.items()) + f"、聞かずに人に回した {skipped}、誤り {failed}")
    if seconds:
        print(f"時間: 1通あたり平均 {sum(seconds) / len(seconds):.2f} 秒(最大 {max(seconds):.2f} 秒、{len(seconds)} 通)")
    if usage:
        print("使った量(合計): " + "、".join(f"{k}={round(v, 6)}" for k, v in sorted(usage.items())))
    return 2 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
