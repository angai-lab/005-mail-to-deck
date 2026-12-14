"""check / build / status(仕様書 §2.1)。"""
from __future__ import annotations

from pathlib import Path

from . import deck, ledger, state as state_mod
from .core import BUILT, Session, number_text
from .fsutil import Lock, sha256_file
from .values import display


def _warnings(s: Session, places: set[str]) -> list[str]:
    out = []
    lost = [f.label for f in s.cfg.fields if f.required and f.key not in places]
    if lost:
        out.append("知らせ: 必須の項目の差し込み先が、ひな形にありません: " + "、".join(lost))
    loose = [f.label for f in s.cfg.fields if f.type in ("money", "area") and (f.min is None or f.max is None)]
    if loose:
        out.append("知らせ: min / max の無い項目があります(桁の打ちまちがいを止められません): " + "、".join(loose))
    return out


def _report(s: Session) -> None:
    sm = s.st["summary"]
    print("メール: " + "、".join(f"{k} {v}" for k, v in sorted(sm["mails"].items())))
    print(f"確認の行: {sm['confirm_rows']}(判断が空 {sm['undecided_rows']})、済んだ行: {sm['done_rows']}")
    print(f"AI が次に読むもの: 振り分け {sm['queue_triage']} 通、読み取り {sm['queue_read']} 通")
    print(f"台帳: {s.ledger_path}")


def check(work: Path, config_folder: Path) -> int:
    with Lock(work):
        s = Session(work, config_folder, "check")
        places = deck.placeholders(s.cfg)
        s.sync_ledger()
        s.evaluate()
        s.write()
        s.log.add("check", "summary", n=len(s.rows))
        s.log.close()
        for line in _warnings(s, places):
            print(line)
        _report(s)
        return 2 if s.attention else 0


def build(work: Path, config_folder: Path) -> int:
    with Lock(work):
        s = Session(work, config_folder, "build")
        deck.placeholders(s.cfg)
        s.sync_ledger()
        s.evaluate()
        made, held, typed, seen = [], [], [], []
        versions = s.st.setdefault("versions", {})
        for r in sorted(s.rows.values(), key=lambda r: r["entry"]["seq"]):
            entry = r["entry"]
            if entry["done"] or entry["human"]["decision"] != ledger.DECISIONS[0]:
                continue
            if r["cant"] or r["missing"]:
                held.append(r["rid"])
                continue
            pending = s.st.setdefault("pending_decks", {})
            left = pending.get(r["rid"])
            if left:
                # 前の回が、資料を置いたあと、記録の前に止まった。同じ番号で作り直して、置きかえる(§9)
                number, version = left["number"], left["version"]
                (s.work / "out" / "decks" / left["name"]).unlink(missing_ok=True)
            else:
                number = s.number_for(r)
                version = versions.get(str(number), 0) + 1
            name = deck.file_stem(s.cfg, number_text(number), version, r["values"]) + ".pptx"
            out = s.work / "out" / "decks" / name
            if out.exists():
                # 記録に無いファイルを、黙って上書きしない(§10.5)
                r["build_cant"] = ["同じ名前のファイルがある。動かすか、消してから、もう一度"]
                held.append(r["rid"])
                continue
            # 作る前に「これから作る」と残す。記録の無いファイルが、自分の作りかけか、人が置いたものかを見分けるため
            pending[r["rid"]] = {"number": number, "version": version, "name": name}
            state_mod.save(s.work, s.st)
            deck.render(s.cfg, r["values"], out)
            entry["number"] = number
            versions[str(number)] = version
            s._finish(r, BUILT, number=number, version=version, file=name, file_hash=sha256_file(out))
            del pending[r["rid"]]
            # 1つ作るごとに状態を残す。途中で止まっても、作った資料の記録が残る
            state_mod.save(s.work, s.st)
            made.append(name)
            for key in r["human_keys"]:
                f = s.cfg.field(key)
                typed.append(f"{name}: {f.label}は人が直した値で {display(f.type, r['values'].get(key))}")
            for key in entry["done"].get("image_keys", []):
                f = s.cfg.field(key)
                seen.append(f"{name}: {f.label}は画像から読んだ値で {display(f.type, r['values'].get(key))}")
            s.log.add("build", "made", r["mid"])
        for rid in held:
            s.log.add("build", "held", rid.split("-")[0])
        s.write()
        s.log.close()
        print(f"できた資料: {len(made)}")
        for name in made:
            print(f"  {name}")
        if typed:
            print("人が直した値で作った資料(見え方を確かめてください):")
            for line in typed:
                print(f"  {line}")
        if seen:
            print("画像から読んだ値で作った資料(機械で確かめていません。原本と見比べてください):")
            for line in seen:
                print(f"  {line}")
        if held:
            print(f"確定だが作れなかった行: {len(held)}(台帳の「作れない理由」を見てください)")
            for rid in held:
                print(f"  {rid}")
        _report(s)
        return 2 if (held or s.attention) else 0


def status(work: Path) -> int:
    st = state_mod.load(work)
    sm = st.get("summary")
    if not sm:
        print("まだ check を動かしていません。")
        return 0
    print("メールの状態: " + "、".join(f"{k} {v}" for k, v in sorted(sm["mails"].items())))
    print("見るべきもの:")
    print(f"  読み取り待ち {sm['queue_read']}、振り分け待ち {sm['queue_triage']}")
    print(f"  判断が空の行 {sm['undecided_rows']}")
    print(f"  対象か分からないメール {sm['unsure_mails']}、読み取れないメール {sm['unreadable_mails']}、検証できないメール {sm['unverifiable_mails']}")
    print(f"  人が確かめる種類の対象外のメール {sm['needs_human_mails']}(対象外の合計 {sm['not_target_mails']})")
    return 0
