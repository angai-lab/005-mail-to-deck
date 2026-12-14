"""判定のツール(仕様書 §12)。通信はしない。点数から決める所と、送らない既定を確かめる。"""
import triage_judge as tj
from flowenv import Env, body


def test_decide():
    assert tj.decide(0.95, {"a": 0.05, "b": 0.1}) == ("target", "")
    assert tj.decide(0.95, {"a": 0.9, "b": 0.1}) == ("unsure", "")
    assert tj.decide(0.15, {"a": 0.9, "b": 0.1}) == ("not_target", "a")
    assert tj.decide(0.95, {"a": 0.5, "b": 0.1}) == ("unsure", "")
    assert tj.decide(0.6, {"a": 0.1}) == ("unsure", "")
    assert tj.decide(0.1, {"a": 0.1}) == ("unsure", "")
    assert tj.decide(0.1, {"a": 0.8, "b": 0.85}) == ("not_target", "b")


def test_does_not_send_without_the_flag(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path)
    env.add(body=body())
    env.ingest()
    env.check()
    monkeypatch.setattr(tj, "ask", lambda *a: (_ for _ in ()).throw(AssertionError("sent")))
    assert tj.main(["--work", str(env.work), "--config", str(env.config)]) == 0
    assert "聞くメール: 1 通" in capsys.readouterr().out
    assert not (env.work / "triage").exists()


def test_writes_triage_and_hides_key(tmp_path, monkeypatch, capsys):
    env = Env(tmp_path)
    mid = env.add(body=body())
    short = env.add(body="添付をご覧ください。", attachments=[("a.bin", b"x")], subject="ご案内")
    env.ingest()
    env.check()
    assert tj.main(["--work", str(env.work), "--config", str(env.config)]) == 0
    monkeypatch.setenv("TYPESAFE_API_KEY", "secret-key-value")
    sent = []

    def fake(key, state, qs):
        sent.append(state)
        return {"answers": {"q_target": {"noul": 0.97}, **{k: {"noul": 0.02} for k in qs if k != "q_target"}}, "usage": {"total_tokens": 100}}

    monkeypatch.setattr(tj, "ask", fake)
    assert tj.main(["--work", str(env.work), "--config", str(env.config), "--send-mail-text-to-external-service"]) == 0
    printed = capsys.readouterr()
    assert "secret-key-value" not in printed.out + printed.err and "みどり台" not in printed.out + printed.err
    assert len(sent) == 1  # 文字の少ない、添付つきのメールは聞かない
    # 受け取ると決めた設定でなければ、判定のツールの結果は「分からない」として人に回る
    assert env.check() == 0
    assert env.row("メール", mid, "メールID")["状態"].startswith("要確認(対象か分からない")
    biz = env.config / "business.toml"
    biz.write_text(biz.read_text(encoding="utf-8").replace("accept_judge = false", "accept_judge = true"), encoding="utf-8")
    assert env.check() == 0
    assert env.row("メール", mid, "メールID")["状態"] == "読み取り待ち"
    assert env.row("メール", short, "メールID")["状態"].startswith("要確認(対象か分からない")
