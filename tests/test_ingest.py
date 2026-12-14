"""仕様書 §4 と §14 の 1〜5、42、68(取り込み)。"""
import json
from pathlib import Path

import pytest

from conftest import make_eml
from mail_to_deck import ingest
from mail_to_deck.errors import StopError


def mails(work):
    return {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in (work / "mails").glob("*/mail.json")}


def only(work):
    (doc,) = mails(work).values()
    return doc


def test_01_empty_inbox(dirs):
    inbox, work, config = dirs
    assert ingest.run(inbox, work, config) == 0
    assert not (work / "mails").exists()


def test_02_same_content_twice_is_one_mail(dirs):
    inbox, work, config = dirs
    data = make_eml()
    (inbox / "a.eml").write_bytes(data)
    (inbox / "b.EML").write_bytes(data)
    (inbox / "memo.txt").write_text("x")
    assert ingest.run(inbox, work, config) == 0
    assert only(work)["file"] == "a.eml"
    assert ingest.run(inbox, work, config) == 0
    assert len(mails(work)) == 1


def test_original_is_not_touched(dirs):
    inbox, work, config = dirs
    data = make_eml()
    (inbox / "a.eml").write_bytes(data)
    before = {p.name: p.stat().st_mtime_ns for p in inbox.iterdir()}
    ingest.run(inbox, work, config)
    assert {p.name: p.stat().st_mtime_ns for p in inbox.iterdir()} == before
    assert (inbox / "a.eml").read_bytes() == data


def test_03_no_date(dirs):
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml(date=None))
    ingest.run(inbox, work, config)
    doc = only(work)
    assert doc["date_utc"] is None and "bad_date" in doc["notes"]


def test_date_is_converted_to_utc(dirs):
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml())
    ingest.run(inbox, work, config)
    assert only(work)["date_utc"] == "2026-12-07T01:00:00+00:00"


def test_04_unreadable_charset(dirs):
    inbox, work, config = dirs
    raw = (b"From: a@b.example\r\nSubject: x\r\nDate: Mon, 07 Dec 2026 10:00:00 +0900\r\n"
           b"Content-Type: text/plain; charset=utf-8\r\nContent-Transfer-Encoding: 8bit\r\n\r\n\xff\xfe\x81\r\n")
    (inbox / "a.eml").write_bytes(raw)
    assert ingest.run(inbox, work, config) == 2
    assert only(work)["error"] == "charset"
    # 前の回に取り込めなかったものは、次の回のコードに数えない
    assert ingest.run(inbox, work, config) == 0


def test_undeclared_cp932_and_iso2022jp(dirs):
    inbox, work, config = dirs
    head = b"From: a@b.example\r\nSubject: x\r\nDate: Mon, 07 Dec 2026 10:00:00 +0900\r\nContent-Type: text/plain\r\n\r\n"
    (inbox / "a.eml").write_bytes(head + "価格 3,980万円です".encode("cp932"))
    (inbox / "b.eml").write_bytes(head + "専有面積 72平米".encode("iso2022_jp"))
    assert ingest.run(inbox, work, config) == 0
    texts = sorted((work / "mails" / k / "body.txt").read_text(encoding="utf-8").strip() for k in mails(work))
    assert texts == ["価格 3,980万円です", "専有面積 72平米"]


def test_not_a_mail(dirs):
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(b"this is not a mail at all")
    assert ingest.run(inbox, work, config) == 2
    assert only(work)["error"] == "not_mail"


def test_05_encrypted_pdf(dirs, pdf_bytes, tmp_path):
    from pypdf import PdfReader, PdfWriter

    plain = tmp_path / "p.pdf"
    plain.write_bytes(pdf_bytes([["価格 3,980万円 所在地 みどり台1-2-3"]]))
    w = PdfWriter()
    w.append(PdfReader(plain))
    w.encrypt("secret", algorithm="RC4-128")
    locked = tmp_path / "locked.pdf"
    w.write(locked)
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml(body="添付をご覧ください。", attachments=[("zumen.pdf", locked.read_bytes())]))
    assert ingest.run(inbox, work, config) == 0
    doc = only(work)
    assert doc["error"] is None and doc["attachments"][0]["error"] == "encrypted"
    assert "添付をご覧ください" in (work / "mails" / doc["mail_id"] / "body.txt").read_text(encoding="utf-8")


def test_pdf_pages_and_image_page(dirs, pdf_bytes):
    inbox, work, config = dirs
    pdf = pdf_bytes([["販売図面", "価格 3,980万円", "専有面積 72.45㎡"], []])
    (inbox / "a.eml").write_bytes(make_eml(attachments=[("図面.pdf", pdf), ("memo.docx", b"PK\x03\x04zip")]))
    assert ingest.run(inbox, work, config) == 0
    doc = only(work)
    a1, a2 = doc["attachments"]
    assert (a1["name"], a1["kind"], a1["pages"], a1["image_pages"]) == ("a01", "pdf", 2, [2])
    assert a1["original"] == "図面.pdf"
    assert (a2["name"], a2["kind"]) == ("a02", "other")
    folder = work / "mails" / doc["mail_id"]
    assert "価格 3,980万円" in (folder / "a01.p001.txt").read_text(encoding="utf-8")
    assert not (folder / "a02.docx").exists()
    assert set(doc["files"]) == {"body.txt", "a01.pdf", "a01.p001.txt", "a01.p002.txt"}


def test_kind_is_decided_by_content_not_name(dirs):
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml(attachments=[("photo.pdf", b"\x89PNG\r\n\x1a\n" + b"0" * 20)]))
    ingest.run(inbox, work, config)
    assert only(work)["attachments"][0]["kind"] == "png"


def test_42_html_table_cells_do_not_join(dirs):
    inbox, work, config = dirs
    html = "<html><body><table><tr><td>2</td><td>3,980万円</td></tr></table><script>var x='9,999万円'</script></body></html>"
    (inbox / "a.eml").write_bytes(make_eml(body=None, html=html))
    ingest.run(inbox, work, config)
    doc = only(work)
    body = (work / "mails" / doc["mail_id"] / "body.txt").read_text(encoding="utf-8")
    assert doc["body_source"] == "html"
    assert "23,980" not in body and "9,999" not in body and "3,980万円" in body


def test_68_short_plain_falls_back_to_html(dirs):
    inbox, work, config = dirs
    html = "<p>所在地 みどり台1丁目2番3号</p><p>価格 3,980万円(税込)でご案内いたします。</p>"
    (inbox / "a.eml").write_bytes(make_eml(body="HTML でご覧ください。", html=html))
    (inbox / "b.eml").write_bytes(make_eml(subject="b", body="価格は 3,980万円 です。所在地は みどり台1丁目2番3号 です。よろしくお願いいたします。", html="<p>別の文</p>"))
    ingest.run(inbox, work, config)
    by_subject = {d["subject"]: d for d in mails(work).values()}
    assert by_subject["物件のご案内"]["body_source"] == "html"
    assert by_subject["b"]["body_source"] == "plain"


def test_nested_mail_is_appended(dirs, pdf_bytes):
    inbox, work, config = dirs
    inner = make_eml(subject="元のメール", body="価格 3,980万円", attachments=[("z.pdf", pdf_bytes([["所在地 みどり台1丁目2番3号 専有面積 70.00㎡"]]))])
    (inbox / "a.eml").write_bytes(make_eml(subject="Fw: 元のメール", body="転送します。", nested=inner))
    ingest.run(inbox, work, config)
    doc = only(work)
    body = (work / "mails" / doc["mail_id"] / "body.txt").read_text(encoding="utf-8")
    assert body.index("転送します") < body.index(ingest.FORWARD_MARK) < body.index("価格 3,980万円")
    assert doc["attachments"][0]["kind"] == "pdf"


def test_control_characters_are_removed(dirs):
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml(subject="案内\x07です", body="価格\x0b 3,980万円\x00"))
    ingest.run(inbox, work, config)
    doc = only(work)
    body = (work / "mails" / doc["mail_id"] / "body.txt").read_text(encoding="utf-8")
    assert "\x0b" not in body and "\x00" not in body and "\x07" not in doc["subject"]


def test_too_big(dirs, monkeypatch):
    inbox, work, config = dirs
    monkeypatch.setattr(ingest, "MAX_EML", 100)
    (inbox / "a.eml").write_bytes(make_eml(body="あ" * 200))
    assert ingest.run(inbox, work, config) == 2
    assert only(work)["error"] == "too_big"


def test_same_message_id_other_copy(dirs):
    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml(body="一通め", message_id="<x1@fudosan-a.example>"))
    (inbox / "b.eml").write_bytes(make_eml(body="二通め", message_id="<x1@fudosan-a.example>"))
    ingest.run(inbox, work, config)
    notes = sorted(tuple(d["notes"]) for d in mails(work).values())
    assert notes == [(), ("same_message_id",)]


def test_work_inside_inbox_is_refused(dirs):
    inbox, work, config = dirs
    with pytest.raises(StopError):
        ingest.run(inbox, inbox / "work", config)


def test_67_lock(dirs):
    inbox, work, config = dirs
    work.mkdir()
    (work / ".lock").write_text("1")
    with pytest.raises(StopError):
        ingest.run(inbox, work, config)


def test_log_has_no_content(dirs):
    inbox, work, config = dirs
    (inbox / "ひみつの名前.eml").write_bytes(make_eml(subject="ひみつの件名", body="ひみつの本文 3,980万円"))
    ingest.run(inbox, work, config)
    log = "".join(p.read_text(encoding="utf-8") for p in (work / "log").glob("*.jsonl"))
    assert "ひみつ" not in log and "3,980" not in log


def test_relative_work_folder_reads_pdf(dirs, pdf_bytes, monkeypatch):
    """作業フォルダを相対の経路で渡しても、添付の PDF が読める(Skill を実際に動かして見つけた誤り)。"""
    import json

    from mail_to_deck import ingest

    inbox, work, config = dirs
    (inbox / "a.eml").write_bytes(make_eml(body="添付をご覧ください。", attachments=[("a.pdf", pdf_bytes([["価格:3,980万円"]]))]))
    monkeypatch.chdir(work.parent)
    assert ingest.run(Path("inbox"), Path("work"), Path("config")) == 0
    (doc,) = [json.loads(p.read_text(encoding="utf-8")) for p in work.glob("mails/*/mail.json")]
    assert doc["attachments"][0]["error"] is None and doc["attachments"][0]["pages"] == 1
