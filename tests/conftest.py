"""テストで使う、架空のメールと設定の組み立て。会社・人・住所はすべて架空。"""
import sys
from email.message import EmailMessage
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))


def make_eml(subject="物件のご案内", body="本文", sender="sato@fudosan-a.example", date="Mon, 07 Dec 2026 10:00:00 +0900",
             html=None, attachments=(), message_id=None, charset="utf-8", nested=None) -> bytes:
    msg = EmailMessage()
    if sender:
        msg["From"] = sender
    msg["To"] = "info@midoridai.example"
    if subject is not None:
        msg["Subject"] = subject
    if date:
        msg["Date"] = date
    if message_id:
        msg["Message-ID"] = message_id
    if body is not None:
        msg.set_content(body, charset=charset)
    if html is not None:
        if body is None:
            msg.set_content(html, subtype="html")
        else:
            msg.add_alternative(html, subtype="html")
    for name, data in attachments:
        main, sub = ("application", "pdf") if name.endswith(".pdf") else ("application", "octet-stream")
        msg.add_attachment(data, maintype=main, subtype=sub, filename=name)
    if nested is not None:
        import email
        import email.policy

        msg.add_attachment(email.message_from_bytes(nested, policy=email.policy.default))
    return msg.as_bytes()


@pytest.fixture
def pdf_bytes(tmp_path):
    from fakepdf import text_pdf

    def build(pages):
        p = tmp_path / "_tmp.pdf"
        text_pdf(p, pages)
        return p.read_bytes()

    return build


@pytest.fixture
def dirs(tmp_path):
    inbox, work, config = tmp_path / "inbox", tmp_path / "work", tmp_path / "config"
    inbox.mkdir()
    import shutil

    shutil.copytree(Path(__file__).resolve().parent.parent / "sample-data" / "config", config)
    return inbox, work, config
