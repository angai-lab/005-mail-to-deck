"""検証・重複の判定・台帳づくりの本体(仕様書 §5〜§9)。check と build の両方が使う。"""
from __future__ import annotations

import datetime
import hashlib
import json
import shutil
from pathlib import Path

from . import aifiles, config as config_mod, dedupe, ledger, state as state_mod
from .errors import StopError
from .fsutil import check_folders, read_json, sha256_bytes, sha256_file, write_json
from .ingest import ERRORS as INGEST_ERRORS
from .runlog import RunLog
from .textnorm import find_all, norm, normalize
from .values import NUMERIC, canonical, display, in_range, parse_human, valid_form
from .verify import REASONS, Source, check_item

OK, NEEDS = "問題なし", "要確認"
BUILT, SKIPPED = "資料あり", "作らない"
MAIL_NOTES = {
    "bad_date": "日付が無いか、読めない",
    "nested_too_deep": "入れ子のメールが深すぎて、読んでいない部分がある",
    "too_many_attachments": "添付が多すぎて、読んでいないものがある",
    "same_message_id": "同じ Message-ID の別の写し",
    "html_differs": "メールソフトに出る側(HTML)と、ツールが読んだ側(テキスト)で、数字が違う。メールソフトの表示と見比べる",
    "html_hidden": "HTML に、見えなくしてある文字があった(読んでいない)",
}
ATT_ERRORS = {"encrypted": "暗号", "too_long": "長すぎる", "timeout": "時間切れ", "broken": "壊れている"}
N_CONTENT = "内容が変わったので、判断を外した"
N_READING = "読み取りの形が合わなかった"
N_TRIAGE = "振り分けの形が合わなかった"
N_REREAD = "済んだ記録があるので、読み直せない。一覧で「戻す」を先に"
N_EXCLUDE = "済んだ記録があるので、対象外にできない"
OLD_MEMO = "(前の内容のときのメモ)"
KEEP_GENERATIONS, KEEP_DAYS, KEEP_RETREATS = 10, 30, 200


def _row_entry(mail_id: str, idx: int) -> dict:
    return {"mail_id": mail_id, "idx": idx, "seq": None, "content_hash": None, "kind": None,
            "human": {"decision": "", "values": {}, "bad": {}, "memo": ""}, "done": None, "number": None}


def number_text(n: int) -> str:
    return f"P{n:04d}"


class Session:
    def __init__(self, work: Path, config_folder: Path, command: str):
        self.work = Path(work)
        check_folders(self.work, config_folder)
        self.cfg = config_mod.load(config_folder)
        reserved = set(ledger.confirm_headers(self.cfg)) - {f.label for f in self.cfg.fields}
        reserved |= {ledger.H_RESULT, ledger.H_NUMBER, ledger.H_VERSION, ledger.H_DECK}
        labels = [f.label for f in self.cfg.fields]
        if len(set(labels)) != len(labels) or reserved & set(labels):
            raise StopError("項目の label が重なっているか、台帳の見出しと同じ名前です。別の名前にしてください(§3.1)")
        self.st = state_mod.load(self.work)
        self.ledger_path = self.work / "ledger.xlsx"
        self.log = RunLog(self.work, command)
        self.attention = False
        self.today = datetime.date.today().isoformat()
        self.mails: dict[str, dict] = {}
        self.rows: dict[str, dict] = {}
        self.reread: set[str] = set()
        self.undo: list[str] = []
        self.led_generation: int | None = None
        self.swapped: set[str] = set()

    # ---- 台帳から、人が書いたものを状態に写す(§8.4) ----

    def sync_ledger(self) -> None:
        st = self.st
        led = ledger.read(self.ledger_path, self.cfg)
        if led is None:
            return
        if led["generation"] not in (st["generation"], st["generation"] - 1):
            raise StopError(
                "台帳と state.json の世代が合いません。backup/ から、同じ世代の台帳と state.json の組を戻してください"
                "(その後の書き込みは消えます。§8.7)"
            )
        if st["ledger_hash"] is None or sha256_file(self.ledger_path) != st["ledger_hash"]:
            # 人が台帳を保存した。1回きりの注意は、見てもらえたものとして下ろす
            st["notices"] = []
        self.led_generation = led["generation"]
        self._shifted_columns(led)
        for rid, got in led["confirm"].items():
            row = st["rows"].get(rid)
            if row is None or row["done"]:
                continue
            base = led["control"].get(rid)
            shown = led["hashes"].get(rid)
            if shown and row["content_hash"] and shown != row["content_hash"]:
                # 人がこの台帳で見た中身と、いまの中身が違う(前の回が、台帳を書く前に止まった)。
                # 見ていない値に「確定」を付けないよう、この行の判断と直した値は取り込まない(§8.4・§8.7)
                touched = bool(got["decision"]) or any(
                    kind == "bad" or text != (base or {}).get(key, "") for key, (kind, text) in got["cells"].items()
                )
                if touched:
                    self._notice(rid, N_CONTENT)
                continue
            human = {"decision": got["decision"], "values": {}, "bad": {}, "memo": got["memo"]}
            if base is None:
                human["values"], human["bad"] = row["human"]["values"], row["human"]["bad"]
            else:
                for key, (kind, text) in got["cells"].items():
                    if kind == "bad":
                        human["bad"][key] = text
                    elif text != base.get(key, ""):
                        human["values"][key] = text
            row["human"] = human
        for rid, got in led["list"].items():
            row = st["rows"].get(rid)
            if row is None or not row["done"]:
                continue
            row["human"]["memo"] = got["memo"]
            if got["decision"] == ledger.UNDO:
                self.undo.append(rid)
        for mid, got in led["mails"].items():
            if mid in st["mails"]:
                st["mails"][mid]["human"]["target"] = got["target"]
                if got["reread"]:
                    self.reread.add(mid)
        st["transfer"].update(led["transfer"])

    def _shifted_columns(self, led: dict) -> None:
        """列の一部だけを並べ替えた台帳を見つけて止める(§8.3)。"""
        for f in self.cfg.fields:
            base = {rid: vals.get(f.key, "") for rid, vals in led["control"].items()}
            moved = [(rid, got["cells"][f.key][1]) for rid, got in led["confirm"].items()
                     if rid in base and got["cells"][f.key][0] == "s" and got["cells"][f.key][1] != base[rid]]
            # 直した行どうしで、もとの値が入れかわっているだけ、という形を見る。
            # ほかの行と同じ値を入れただけ(再送の行の空きを埋める、など)は、ここに当たらない
            if len(moved) < 2 or sorted(t for _, t in moved) != sorted(base[rid] for rid, _ in moved):
                continue
            if len(moved) >= 3:
                raise StopError(
                    "台帳の行と値がずれています(列の一部だけを並べ替えた形です)。並べ替えを元に戻すか、"
                    "backup/ の台帳を戻してください(§8.3)"
                )
            # 2行だけの入れかえは、取り違えを人が直した形でもある。止めずに、両方の行に注意を出す
            self.swapped |= {rid for rid, _ in moved}

    # ---- メール1通ぶん ----

    def _notice(self, target: str, text: str) -> None:
        if not any(n["target"] == target and n["text"] == text for n in self.st["notices"]):
            self.st["notices"].append({"target": target, "text": text})

    def _notices(self, target: str) -> list[str]:
        return [n["text"] for n in self.st["notices"] if n["target"] == target]

    def _retreat(self, kind: str, mid: str) -> None:
        src = self.work / ("readings" if kind == "reading" else "triage") / f"{mid}.json"
        if not src.exists():
            return
        folder = self.work / "backup"
        folder.mkdir(parents=True, exist_ok=True)
        n = 0
        while True:
            dst = folder / f"{'readings' if kind == 'reading' else 'triage'}-{mid}-{self.st['generation']:06d}-{n}.json"
            if not dst.exists():
                break
            n += 1
        shutil.move(str(src), str(dst))

    def _has_done(self, mid: str) -> bool:
        return any(r["done"] for r in self.st["rows"].values() if r["mail_id"] == mid)

    def _sources(self, mid: str, doc: dict):
        folder = self.work / "mails" / mid
        cache: dict = {}
        atts = {a["name"]: a for a in doc["attachments"]}

        def text_source(label: str, name: str) -> Source:
            if name not in cache:
                cache[name] = normalize((folder / name).read_text(encoding="utf-8"))
            text, breaks = cache[name]
            return Source(label, text, breaks)

        def resolve(src):
            if not isinstance(src, dict):
                return None
            if src.get("kind") == "body":
                return text_source("本文", "body.txt")
            att = atts.get(src.get("name"))
            if att is None:
                return None
            page = src.get("page")
            label = f"添付 {att['name']}" + (f" の {page} ページ" if page else "")
            if att["error"]:
                return Source(label, None, readable=False)
            is_image_place = att["kind"] in ("png", "jpeg") or page in att["image_pages"]
            if src.get("kind") == "image":
                return Source(label + "(画像)", None, image_ok=is_image_place)
            if is_image_place:
                return Source(label, "", [])
            return text_source(label, f"{att['name']}.p{page:03d}.txt")

        return resolve

    def _load_ai(self, kind: str, mid: str, doc: dict):
        path = self.work / ("readings" if kind == "reading" else "triage") / f"{mid}.json"
        if not path.exists():
            return None
        try:
            got = aifiles.load_strict(path)
            if kind == "reading":
                return aifiles.validate_reading(got, mid, self.cfg, doc)
            return aifiles.validate_triage(got, mid, self.cfg, doc)
        except aifiles.Shape as e:
            self._retreat(kind, mid)
            self.st["mails"][mid]["retreats"][kind] += 1
            self._notice(mid, N_READING if kind == "reading" else N_TRIAGE)
            self.log.add("check", "shape", mid, f"{kind}:{e.code}")
            self.attention = True
            return None

    def _mail(self, mid: str) -> dict:
        entry = self.st["mails"][mid]
        folder = self.work / "mails" / mid
        view = {"mid": mid, "doc": None, "status": "", "reason": "", "notes": [], "queue": None, "records": None}
        try:
            doc = read_json(folder / "mail.json")
        except (OSError, ValueError):
            doc = None
        tampered = doc is None
        for name, sha in entry["files"].items():
            p = folder / name
            if not p.is_file() or sha256_bytes(p.read_bytes()) != sha:
                tampered = True
        view["doc"] = doc or {"file": "", "date": "", "date_utc": None, "from": "", "subject": "", "attachments": [], "notes": []}
        if tampered:
            view["status"] = "検証できない(取り込んだファイルが変わっている)"
            self.attention = True
            self.log.add("check", "tampered", mid)
            return view
        if entry["error"]:
            view["status"] = f"取り込めない({INGEST_ERRORS.get(entry['error'], entry['error'])})"
            return view
        view["notes"] = [MAIL_NOTES.get(n, n) for n in doc["notes"]]
        has_done = self._has_done(mid)
        human_target = entry["human"]["target"]

        if mid in self.reread:
            if has_done:
                self._notice(mid, N_REREAD)
            else:
                self._retreat("reading", mid)
                entry["retreats"]["reading"] = 0
        triage = self._load_ai("triage", mid, doc)
        reading = entry["fixed_reading"] or self._load_ai("reading", mid, doc)
        decision = None
        if triage is not None:
            decision = triage["decision"]
            method = "読み取り" if triage["method"] == "reader" else "判定のツール"
            word = {"target": "対象", "not_target": "対象外", "unsure": "分からない"}.get(decision, decision)
            view["reason"] = f"{method}: {triage['category'] or word}"
            if triage["method"] != "reader" and not self.cfg.accept_judge:
                # 判定のツールの結果は、根拠の一節を持たない。使うと決めた設定のときだけ受け取る(§5.2)
                decision = "unsure"
                view["reason"] += "(判定のツールの結果を受け取らない設定)"
            elif triage["method"] == "reader":
                src = self._sources(mid, doc)(triage.get("source"))
                raw = triage.get("reason_quote") or ""
                q = norm(raw)
                if src is None or src.text is None or not 4 <= len(raw) <= 200 or not q or not find_all(src.text, q):
                    decision = "unsure"
                    view["reason"] += "(理由の一節が原文に無い)"
                else:
                    view["reason"] += f"「{triage['reason_quote']}」"

        if has_done:
            if human_target == "対象外":
                self._notice(mid, N_EXCLUDE)
            view["status"] = "読み取り済み"
            path = self.work / "readings" / f"{mid}.json"
            if path.exists():
                try:
                    if aifiles.load_strict(path) != entry["fixed_reading"]:
                        view["notes"].append("済んだ記録があるので、読み直しを使っていない")
                except aifiles.Shape:
                    view["notes"].append("済んだ記録があるので、読み直しを使っていない")
            view["records"] = entry["fixed_reading"]["records"]
        elif human_target == "対象外":
            view["status"] = "対象外(人が指定)"
        elif reading is not None and (decision == "target" or human_target == "対象" or entry["was_read"]):
            view["status"] = "読み取り済み"
            view["records"] = reading["records"]
            entry["was_read"] = True
            if not reading["records"]:
                view["notes"].append("読んだが、記録が無い")
        elif entry["retreats"]["reading"] >= 2:
            view["status"] = "要確認(読み取れない。人が見る)"
        elif human_target == "対象" or decision == "target":
            view["status"], view["queue"] = "読み取り待ち", "read"
        elif entry["retreats"]["triage"] >= 2:
            view["status"] = "要確認(対象か分からない)"
        elif triage is None:
            view["status"], view["queue"] = "振り分け待ち", "triage"
        elif decision == "not_target":
            cat = self.cfg.category(triage["category"])
            if cat is not None and cat.needs_human:
                view["status"] = f"対象外({cat.name}。人が確かめる)"
                view["needs_human"] = True
            else:
                view["status"] = "対象外"
        else:
            view["status"] = "要確認(対象か分からない)"
        view["reading_doc"] = entry["fixed_reading"] or reading
        return view

    # ---- 記録1件ぶん ----

    def _content(self, mid: str, doc: dict, rec: dict, many: bool) -> dict:
        resolve = self._sources(mid, doc)
        items = {}
        for f in self.cfg.fields:
            got = check_item(f, rec["items"].get(f.key) or {"value": None}, resolve, scan=not many)
            items[f.key] = {
                "value": got.value, "reasons": got.reasons, "details": got.details,
                "quote": got.quote if got.quote_found else None,
                "claimed": got.claimed if (got.quote_found and got.reasons and valid_form(f.type, got.claimed, f.options)) else None,
                "label": got.label, "image": got.image and got.value is not None,
            }
        missing = [f.label for f in self.cfg.fields if f.required and items[f.key]["value"] is None]
        notes = []
        if missing:
            notes.append("必須の項目が無い: " + "、".join(missing))
        if many:
            notes.append("1通に複数の記録。取り違えに注意")
        basis = json.dumps({k: [v["value"], sorted(v["reasons"])] for k, v in items.items()}, ensure_ascii=False, sort_keys=True)
        return {"items": items, "notes": notes, "hash": hashlib.sha256(basis.encode("utf-8")).hexdigest()}

    def _effective(self, row: dict) -> None:
        """人が直した値を重ねる。型と範囲だけを確かめる(§8.3)。"""
        human, content = row["entry"]["human"], row["content"]
        row["values"], row["human_keys"], row["cant"] = {}, [], []
        for f in self.cfg.fields:
            value = content["items"][f.key]["value"]
            if f.key in human["bad"]:
                row["cant"].append(f"「{f.label}」のセルが{human['bad'][f.key]}。文字で入れ直す")
            elif f.key in human["values"]:
                text = human["values"][f.key]
                row["human_keys"].append(f.key)
                if text == "":
                    value = None
                else:
                    parsed = text if (f.type == "choice" and text in f.options) else (None if f.type == "choice" else parse_human(f.type, text))
                    if parsed is None:
                        example = {"money": "39800000、3,980万円", "area": "70.5", "integer": "3", "date": "2026-12-14"}.get(f.type)
                        hint = "選べる値: " + "、".join(f.options) if f.type == "choice" else (f"例: {example}" if example else "1〜200字")
                        row["cant"].append(f"「{f.label}」に入れた値が、型の決まりに合わない({hint})")
                        value = None
                    elif not in_range(f.type, parsed, f.min, f.max):
                        row["cant"].append(f"「{f.label}」に入れた値が、決めた範囲の外")
                        value = None
                    else:
                        value = parsed
            row["values"][f.key] = value
        missing = [f.label for f in self.cfg.fields if f.required and row["values"][f.key] is None]
        row["missing"] = missing

    def evaluate(self) -> None:
        st = self.st
        # 「戻す」: 済んだ行を、確認に戻す(§8.4)
        for rid in self.undo:
            row = st["rows"][rid]
            row["human"] = {"decision": "", "values": dict(row["done"].get("human_values", {})), "bad": {}, "memo": row["human"]["memo"]}
            row["done"] = None
            mid = row["mail_id"]
            if not self._has_done(mid) and st["mails"][mid]["fixed_reading"] is not None:
                path = self.work / "readings" / f"{mid}.json"
                if not path.exists():
                    write_json(path, st["mails"][mid]["fixed_reading"])
                st["mails"][mid]["fixed_reading"] = None

        for mid in sorted(st["mails"]):
            try:
                view = self._mail(mid)
                contents = []
                if view["records"] is not None:
                    many = len(view["records"]) > 1
                    for idx, rec in enumerate(view["records"], 1):
                        rid = f"{mid}-{idx:02d}"
                        entry = st["rows"].get(rid)
                        contents.append((rid, idx, None if (entry and entry["done"]) else self._content(mid, view["doc"], rec, many)))
            except StopError:
                raise
            except Exception as e:  # noqa: BLE001 1通のせいで、全部の台帳を止めない(§9)
                view = {"mid": mid, "doc": {"file": "", "date": "", "date_utc": None, "from": "", "subject": "", "attachments": [], "notes": []},
                        "status": f"検証できない(プログラムの誤り: {type(e).__name__})", "reason": "", "notes": [], "queue": None, "records": None}
                contents = []
                self.attention = True
                self.log.add("check", "error", mid, type(e).__name__)
            self.mails[mid] = view
            have = {rid for rid, _, _ in contents}
            for rid, entry in st["rows"].items():
                # 済んだ行は固定した中身を持つ。メールが検証できなくなっても、一覧と写し用から消さない(§8.4)
                if entry["mail_id"] == mid and entry["done"] and rid not in have:
                    contents.append((rid, entry["idx"], None))
            for rid, idx, content in contents:
                entry = st["rows"].setdefault(rid, _row_entry(mid, idx))
                self.rows[rid] = {"rid": rid, "mid": mid, "idx": idx, "entry": entry, "content": content, "notes": []}

        # 通し番号(§4.4): 初めて台帳に出る記録に、メールの順で付ける
        def mail_order(mid: str):
            d = self.mails[mid]["doc"].get("date_utc")
            return (0, d, mid) if d else (1, "", mid)

        fresh = [r for r in self.rows.values() if r["entry"]["seq"] is None]
        for r in sorted(fresh, key=lambda r: (mail_order(r["mid"]), r["idx"])):
            r["entry"]["seq"] = st["next_seq"]
            st["next_seq"] += 1

        for r in self.rows.values():
            entry = r["entry"]
            if entry["done"]:
                r["values"] = entry["done"]["values"]
                continue
            new_hash = r["content"]["hash"]
            if entry["content_hash"] is not None and entry["content_hash"] != new_hash:
                h = entry["human"]
                if h["decision"] or h["values"] or h["bad"]:
                    self._notice(r["rid"], N_CONTENT)
                memo = h["memo"]
                if memo and not memo.startswith(OLD_MEMO):
                    memo = OLD_MEMO + memo
                entry["human"] = {"decision": "", "values": {}, "bad": {}, "memo": memo}
            entry["content_hash"] = new_hash
            self._effective(r)
        self._dedupe()
        for r in self.rows.values():
            entry = r["entry"]
            if not entry["done"] and entry["human"]["decision"] == ledger.DECISIONS[2]:
                self._finish(r, SKIPPED)

    def _dedupe(self) -> None:
        cfg = self.cfg
        ordered = sorted(self.rows.values(), key=lambda r: r["entry"]["seq"])
        keys = {r["rid"]: dedupe.record_key(cfg, r["values"]) for r in ordered}
        same_mail: dict = {}
        for r in ordered:
            if keys[r["rid"]] is not None:
                same_mail[(r["mid"], keys[r["rid"]])] = same_mail.get((r["mid"], keys[r["rid"]]), 0) + 1
        seen: dict[str, list] = {}
        for r in ordered:
            entry, key = r["entry"], keys[r["rid"]]
            if entry["done"]:
                r["kind"], r["prev"] = entry["done"]["kind"], entry["done"]["prev"]
            else:
                r["kind"], r["prev"] = dedupe.NEW, ""
                if key is None:
                    r["notes"].append("同じものかを見分けられない(見分けに使う項目が空)")
                else:
                    other = next((o for o in reversed(seen.get(key, [])) if o["mid"] != r["mid"]), None)
                    if other is not None:
                        kind, names, blind = dedupe.compare(cfg, r["values"], other["values"])
                        r["kind"], r["prev"] = kind, other["rid"]
                        if blind:
                            r["notes"].append("比べられない項目がある")
                        diff = []
                        for f in cfg.fields:
                            a, b = other["values"].get(f.key), r["values"].get(f.key)
                            if not f.identity and a and b and canonical(f.type, a) != canonical(f.type, b):
                                diff.append(f"{f.label}({display(f.type, a)}→{display(f.type, b)})")
                        if diff:
                            r["notes"].append("前の行と違う: " + "、".join(diff))
                        sender = self.mails[r["mid"]]["doc"].get("from")
                        before = self.mails[other["mid"]]["doc"].get("from") if other["mid"] in self.mails else None
                        if sender and before and sender != before:
                            r["notes"].append("前の行と差出人が違う")
                        mine = self.mails[r["mid"]]["doc"].get("date_utc")
                        theirs = self.mails[other["mid"]]["doc"].get("date_utc") if other["mid"] in self.mails else None
                        if mine and theirs and mine < theirs:
                            r["notes"].append("前の行より古い日付のメール(古い案内かもしれない)")
                    if same_mail.get((r["mid"], key), 0) > 1:
                        r["notes"].append("同じメールの中に、同じ鍵の記録がある(別の部屋・棟・区画かもしれない)")
                if entry["kind"] is not None and entry["kind"] != r["kind"] and entry["human"]["decision"]:
                    self._notice(r["rid"], f"種類が変わった(前は「{entry['kind']}」)")
                entry["kind"] = r["kind"]
            if key is not None:
                seen.setdefault(key, []).append(r)
        self.keys = keys

    def _finish(self, r: dict, result: str, **extra) -> None:
        entry = r["entry"]
        status = NEEDS if (r["content"]["notes"] or any(i["reasons"] for i in r["content"]["items"].values())) else OK
        entry["done"] = {
            "result": result, "values": dict(r["values"]), "kind": r["kind"], "prev": r["prev"], "status": status,
            "notes": list(r["content"]["notes"]) + list(r["notes"]), "human_keys": list(r["human_keys"]),
            "image_keys": [k for k, it in r["content"]["items"].items() if it["image"] and k not in r["human_keys"]],
            "human_values": dict(entry["human"]["values"]), "number": None, "version": None, "file": None, "file_hash": None,
            **extra,
        }
        entry["human"]["decision"] = ""
        mail = self.st["mails"][r["mid"]]
        if mail["fixed_reading"] is None:
            mail["fixed_reading"] = self.mails[r["mid"]]["reading_doc"]

    def number_for(self, r: dict) -> int:
        """資料の番号: 前の行をたどって、はじめに見つかった番号。無ければ新しい番号(§7.3)。"""
        if r["entry"]["number"]:
            return r["entry"]["number"]
        visited, rid = set(), r["prev"]
        while rid and rid not in visited:
            visited.add(rid)
            other = self.st["rows"].get(rid)
            if other is None:
                break
            if other["number"]:
                return other["number"]
            rid = (other["done"] or {}).get("prev") or (self.rows[rid]["prev"] if rid in self.rows else "")
        n = self.st["next_property"]
        self.st["next_property"] += 1
        return n

    # ---- 台帳の中身を組み立てて、書く ----

    def _overflow(self, values: dict) -> str:
        out = []
        for f in self.cfg.fields:
            if f.max_chars and values.get(f.key):
                shown = display(f.type, values[f.key])
                width = sum(0.5 if ch.isascii() else 1 for ch in shown)
                if width > f.max_chars:
                    out.append(f.label)
        return "、".join(out)

    def model(self) -> dict:
        cfg, st = self.cfg, self.st
        confirm, basis, done_rows, control = [], [], [], []
        number_keys: dict = {}
        for r in self.rows.values():
            d = r["entry"]["done"]
            if d and d["number"] and self.keys.get(r["rid"]):
                number_keys.setdefault(self.keys[r["rid"]], set()).add(d["number"])
        for r in sorted(self.rows.values(), key=lambda r: r["entry"]["seq"]):
            entry, doc = r["entry"], self.mails[r["mid"]]["doc"]
            d = entry["done"]
            if d:
                notes = list(d["notes"]) + self._notices(r["rid"])
                if d["human_keys"]:
                    parts = [f"{cfg.field(k).label}({display(cfg.field(k).type, d['values'].get(k))})" for k in d["human_keys"]]
                    notes.append(("人が直した値で作った: " if d["result"] == BUILT else "人が直した値: ") + "、".join(parts))
                if d.get("image_keys"):
                    parts = [f"{cfg.field(k).label}({display(cfg.field(k).type, d['values'].get(k))})" for k in d["image_keys"]]
                    notes.append(("画像から読んだ値で作った: " if d["result"] == BUILT else "画像から読んだ値: ") + "、".join(parts))
                if d["file"] and not (self.work / "out" / "decks" / d["file"]).exists():
                    notes.append("資料のファイルが無い")
                others = number_keys.get(self.keys.get(r["rid"]), set()) - {d["number"]}
                if d["number"] and others:
                    notes.append("同じ鍵の記録に、別の番号の資料がある(" + "、".join(number_text(n) for n in sorted(others)) + ")")
                r["final_notes"] = notes
                done_rows.append({
                    ledger.H_ROW: r["rid"], ledger.H_RESULT: d["result"],
                    ledger.H_NUMBER: number_text(d["number"]) if d["number"] else "", ledger.H_VERSION: f"v{d['version']}" if d["version"] else "",
                    ledger.H_DECK: d["file"] or "", ledger.H_KIND: d["kind"], ledger.H_NOTES: " / ".join(notes), ledger.H_PREV: d["prev"],
                    ledger.H_FILE: doc.get("file", ""), ledger.H_SUBJECT: doc.get("subject", ""),
                    **{f.label: d["values"].get(f.key) for f in cfg.fields},
                    ledger.H_OVERFLOW: self._overflow(d["values"]), ledger.H_MEMO: entry["human"]["memo"],
                })
                continue
            items = r["content"]["items"]
            status = NEEDS if (r["content"]["notes"] or any(i["reasons"] for i in items.values())) else OK
            notes = list(r["content"]["notes"]) + r["notes"] + self._notices(r["rid"])
            # 確かめを通っていない値は、「確定」の前から、この列で見えるようにする
            typed = [f"{cfg.field(k).label}({display(cfg.field(k).type, r['values'][k]) if r['values'][k] else '空'})" for k in r["human_keys"]]
            if typed:
                notes.append("人が直した値(原文と照らしていない): " + "、".join(typed))
            seen_image = [cfg.field(k).label for k, it in items.items() if it["image"] and k not in r["human_keys"]]
            if seen_image:
                notes.append("画像から読んだ値(機械で確かめていない): " + "、".join(seen_image))
            if r["rid"] in self.swapped:
                notes.append("ほかの行と値が入れかわっている(列だけを並べ替えていないか確かめる)")
            cant = list(r["cant"])
            if entry["human"]["decision"] == ledger.DECISIONS[0] and r["missing"]:
                cant.append("必須の項目が無い: " + "、".join(r["missing"]))
            cant += r.get("build_cant", [])
            human = entry["human"]["values"]
            confirm.append({
                ledger.H_DECISION: entry["human"]["decision"], ledger.H_ROW: r["rid"], ledger.H_STATUS: status,
                ledger.H_KIND: r["kind"], ledger.H_NOTES: " / ".join(notes), ledger.H_PREV: r["prev"],
                ledger.H_FILE: doc.get("file", ""), ledger.H_SUBJECT: doc.get("subject", ""),
                # 人が打った文字は、そのまま返す(勝手に直すと、次の回に「直していない」に見える)
                **{f.label: (human[f.key] if f.key in human else items[f.key]["value"]) for f in cfg.fields},
                ledger.H_OVERFLOW: self._overflow(r["values"]), ledger.H_CANT: " / ".join(cant), ledger.H_MEMO: entry["human"]["memo"],
            })
            control.append({"rid": r["rid"], "hash": r["content"]["hash"], "values": {k: v["value"] for k, v in items.items()}})
            for f in cfg.fields:
                it = items[f.key]
                if f.key in r["human_keys"]:
                    kind = "人が直した値"
                elif it["image"]:
                    kind = "画像から読んだ値"
                elif it["value"] is not None:
                    kind = "確かめた値"
                else:
                    kind = ""
                why = [REASONS[c] for c in it["reasons"]] + it["details"]
                if not (it["quote"] or why or r["values"][f.key] or f.key in r["human_keys"]):
                    continue
                basis.append({
                    "行の番号": r["rid"], "項目": f.label,
                    "値の見え方": display(f.type, r["values"][f.key]) if r["values"][f.key] else "",
                    "値の種類": kind, "根拠の一節": it["quote"] or "",
                    "未確認の読み取り": display(f.type, canonical(f.type, it["claimed"]) if f.type in NUMERIC else it["claimed"]) if it["claimed"] else "",
                    "出どころ": it["label"], "要確認の理由": " / ".join(why),
                })
        mails = []
        for mid in sorted(self.mails, key=lambda m: (self.mails[m]["doc"].get("date_utc") or "9", m)):
            v = self.mails[mid]
            doc = v["doc"]
            atts = []
            for a in doc.get("attachments", []):
                extra = f"開けない添付({ATT_ERRORS.get(a['error'], a['error'])})" if a["error"] else ("読まない添付" if a["kind"] == "other" else "")
                if a.get("image_pages"):
                    extra = (extra + " " if extra else "") + "画像のページ: " + ",".join(map(str, a["image_pages"]))
                atts.append(f"{a['name']} {a['original']} [{a['kind']}]" + (f" {extra}" if extra else ""))
            mails.append({
                "メールID": mid, "ファイルの名前": doc.get("file", ""), "日付": doc.get("date", ""), "差出人": doc.get("from", ""),
                "件名": doc.get("subject", ""), "添付": " / ".join(atts), "状態": v["status"], "理由": v["reason"],
                "注意": " / ".join(v["notes"] + self._notices(mid)), "対象の指定": st["mails"][mid]["human"]["target"], "読み直し": "",
            })
        latest: dict = {}
        for r in self.rows.values():
            d = r["entry"]["done"]
            if d and d["result"] == BUILT and (d["number"] not in latest or latest[d["number"]][0]["version"] < d["version"]):
                latest[d["number"]] = (d, r)
        transfer = []
        for n in sorted(latest):
            d, r = latest[n]
            tag = f"{number_text(n)}-v{d['version']}"
            notes = [t for t in r.get("final_notes", []) if "別の番号" in t]
            transfer.append({
                ledger.H_NUMBER: number_text(n), ledger.H_VERSION: f"v{d['version']}",
                **{label: d["values"].get(key) for key, label in cfg.transfer},
                ledger.H_NOTES: " / ".join(notes), ledger.H_DONE: st["transfer"].get(tag, ""),
            })
        st["transfer"] = {k: v for k, v in st["transfer"].items() if any(k == f"{number_text(n)}-v{latest[n][0]['version']}" for n in latest)}
        return {"confirm": confirm, "basis": basis, "list": done_rows, "transfer": transfer, "mails": mails, "control": control}

    def _summary(self, model: dict) -> dict:
        statuses: dict[str, int] = {}
        for v in self.mails.values():
            key = v["status"].split("(")[0]
            statuses[key] = statuses.get(key, 0) + 1
        return {
            "mails": statuses,
            "queue_read": sum(1 for v in self.mails.values() if v["queue"] == "read"),
            "queue_triage": sum(1 for v in self.mails.values() if v["queue"] == "triage"),
            "undecided_rows": sum(1 for row in model["confirm"] if not row[ledger.H_DECISION]),
            "confirm_rows": len(model["confirm"]),
            "done_rows": len(model["list"]),
            "unsure_mails": sum(1 for v in self.mails.values() if v["status"].startswith("要確認(対象")),
            "unreadable_mails": sum(1 for v in self.mails.values() if v["status"].startswith("要確認(読み取れない")),
            "unverifiable_mails": sum(1 for v in self.mails.values() if v["status"].startswith("検証できない")),
            "needs_human_mails": sum(1 for v in self.mails.values() if v.get("needs_human")),
            "not_target_mails": sum(1 for v in self.mails.values() if v["status"].startswith("対象外")),
        }

    def _prune(self) -> None:
        folder = self.work / "backup"
        pairs: dict = {}
        for p in folder.glob("*-*-*.*"):
            parts = p.stem.split("-")
            if parts[0] in ("ledger", "state") and len(parts) == 5:
                pairs.setdefault((int(parts[4]), "-".join(parts[1:4])), []).append(p)
        gens = sorted(pairs, reverse=True)
        keep = set(gens[:KEEP_GENERATIONS])
        days: dict = {}
        for g, day in gens:
            days.setdefault(day, (g, day))
        keep |= set(sorted(days.values(), key=lambda x: x[1], reverse=True)[:KEEP_DAYS])
        for key in gens:
            if key not in keep:
                for p in pairs[key]:
                    p.unlink()
        retreats = sorted((p for p in folder.glob("*.json") if p.name.startswith(("readings-", "triage-"))), key=lambda p: p.stat().st_mtime, reverse=True)
        for p in retreats[KEEP_RETREATS:]:
            p.unlink()

    def write(self) -> dict:
        st = self.st
        model = self.model()
        ledger.check_closed(self.ledger_path)
        backup = self.work / "backup"
        backup.mkdir(parents=True, exist_ok=True)
        old = st["generation"]
        behind = self.led_generation is not None and self.led_generation == old - 1
        # 台帳が1つ前(前の回が、台帳を書く前に止まった)なら、その組はもう控えにある。世代も進めない
        if not behind:
            if self.ledger_path.exists():
                shutil.copy2(self.ledger_path, backup / f"ledger-{self.today}-{old:06d}.xlsx")
            if state_mod.path(self.work).exists():
                shutil.copy2(state_mod.path(self.work), backup / f"state-{self.today}-{old:06d}.json")
            st["generation"] = old + 1
        st["summary"] = self._summary(model)
        # 書く順: 状態 → 台帳。台帳の前で止まっても、次の回は「台帳が1つ前」として続けられる(§8.7)
        state_mod.save(self.work, st)
        ledger.write(self.ledger_path, self.cfg, model, st["generation"])
        st["ledger_hash"] = sha256_file(self.ledger_path)
        state_mod.save(self.work, st)
        write_json(self.work / "queue.json", {
            "triage": sorted(m for m, v in self.mails.items() if v["queue"] == "triage"),
            "read": sorted(m for m, v in self.mails.items() if v["queue"] == "read"),
        })
        self._prune()
        return model
