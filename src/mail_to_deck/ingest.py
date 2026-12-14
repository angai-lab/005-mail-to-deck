"""取り込み(仕様書 §4)。保存したメールを読み、決まった形でメールごとのフォルダに置く。

原本のフォルダには書き込まない。メールの中の文は、すべてデータとして扱う。
"""
from __future__ import annotations

import datetime
import email
import email.policy
import email.utils
import json
import os
import re
import subprocess
import sys
import unicodedata
from html.parser import HTMLParser
from pathlib import Path

from . import state as state_mod
from .fsutil import Lock, check_folders, sha256_bytes, write_bytes, write_json, write_text
from .runlog import RunLog

MAX_EML = 25 * 1024 * 1024
MAX_DEPTH = 10
MAX_PARTS = 200
MAX_NESTED = 3
MAX_ATTACH = 20
MAX_PAGES = 50
PDF_SECONDS = 30
MAX_CHARS = 200_000
MAX_SHOW = 200
MIN_PLAIN = 40
MIN_PAGE_CHARS = 10
FORWARD_MARK = "--- 転送されたメール ---"

ERRORS = {
    "too_big": "大きすぎる",
    "program": "プログラムの誤り。手で扱う",
    "too_complex": "形が複雑すぎる",
    "not_mail": "メールの形でない",
    "charset": "文字コード",
    "too_long": "長すぎる",
}
_BLOCK_TAGS = {"br", "p", "div", "tr", "td", "th", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"}


class Unreadable(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


_VOID_TAGS = {"br", "img", "hr", "input", "meta", "link", "area", "base", "col", "embed", "source", "track", "wbr"}
_HIDDEN_RE = re.compile(r"display:none|visibility:hidden|font-size:0(?![.\d])|opacity:0(?![.\d])")


class _HtmlText(HTMLParser):
    """HTML から文字を取り出す。表のセルや段落の切れ目は改行にして、数字どうしがつながらないようにする。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self._skip = 0
        self._hidden: list = []  # [タグの名前, 同じタグの入れ子の数]
        self.hidden_found = False

    def handle_starttag(self, tag, attrs):
        if self._hidden:
            if tag == self._hidden[0]:
                self._hidden[1] += 1
            return
        if tag in ("script", "style"):
            self._skip += 1
            return
        style = "".join((dict(attrs).get("style") or "").lower().split())
        # 人には見えないのに、機械には読める文字(送り主が仕込める)。読まずに、あったことだけ覚える
        if tag not in _VOID_TAGS and (_HIDDEN_RE.search(style) or "hidden" in dict(attrs)):
            self._hidden = [tag, 1]
            self.hidden_found = True
            return
        if tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if self._hidden:
            if tag == self._hidden[0]:
                self._hidden[1] -= 1
                if self._hidden[1] == 0:
                    self._hidden = []
            return
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        elif tag in _BLOCK_TAGS:
            self.out.append("\n")

    def handle_data(self, data):
        if not self._skip and not self._hidden:
            self.out.append(data)


def html_to_text(html: str) -> str:
    return html_read(html)[0]


def html_read(html: str) -> tuple[str, bool]:
    """HTML から取り出した文字と、「見えなくしてある文字があったか」。"""
    p = _HtmlText()
    p.feed(html)
    p.close()
    lines = [" ".join(line.split()) for line in "".join(p.out).splitlines()]
    return "\n".join(line for line in lines if line), p.hidden_found


def clean(text: str) -> str:
    """タブと改行のほかの制御の文字を取り除く。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # サロゲートと U+FFFE / U+FFFF も落とす。ファイルにも Excel にも書けず、1通のせいで全体が止まるため
    return "".join(
        ch for ch in text
        if ch in "\t\n" or (ord(ch) >= 32 and ord(ch) != 127 and not 0x80 <= ord(ch) <= 0x9F
                             and not 0xD800 <= ord(ch) <= 0xDFFF and ord(ch) not in (0xFFFE, 0xFFFF))
    )


def show(text) -> str:
    return " ".join(clean(str(text or "")).split())[:MAX_SHOW]


def decode(data: bytes, declared: str | None) -> str:
    """書かれている文字コードで読む。だめなら、決まった順に試す(§4.2)。"""
    tried = []
    if declared:
        tried.append(declared)
    if b"\x1b" in data:
        tried += ["iso2022_jp_ext", "iso2022_jp_2004"]
    tried += ["utf-8", "cp932"]
    for enc in tried:
        try:
            text = data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
        if "�" not in text:
            return text
    raise Unreadable("charset")


def _kind(data: bytes) -> str:
    if data.startswith(b"%PDF"):
        return "pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    return "other"


class _Walk:
    def __init__(self):
        self.parts = 0
        self.plain: list[str] = []
        self.html: list[str] = []
        self.nested: list[tuple[str, str]] = []
        self.attachments: list[tuple[str, bytes]] = []
        self.notes: list[str] = []

    def walk(self, msg, depth: int, nested: int, sink: "_Walk | None" = None) -> None:
        self.parts += 1
        if depth > MAX_DEPTH or self.parts > MAX_PARTS:
            raise Unreadable("too_complex")
        ctype = msg.get_content_type()
        if msg.is_multipart() and ctype != "message/rfc822":
            for part in msg.iter_parts():
                self.walk(part, depth + 1, nested)
            return
        if ctype == "message/rfc822":
            if nested >= MAX_NESTED:
                if "nested_too_deep" not in self.notes:
                    self.notes.append("nested_too_deep")
                return
            inner = _Walk()
            inner.parts = self.parts
            for part in msg.iter_parts():
                inner.walk(part, depth + 1, nested + 1)
            self.parts = inner.parts
            body, _ = inner.body()
            self.nested.append((body, ""))
            self.nested += inner.nested
            self.attachments += inner.attachments
            self.notes += [n for n in inner.notes if n not in self.notes]
            return
        data = msg.get_payload(decode=True) or b""
        disposition = msg.get_content_disposition()
        name = msg.get_filename()
        if ctype in ("text/plain", "text/html") and disposition != "attachment" and not name:
            text = clean(decode(data, msg.get_content_charset()))
            (self.plain if ctype == "text/plain" else self.html).append(text)
            return
        self.attachments.append((show(name) or "(名前なし)", data))

    def body(self) -> tuple[str, str]:
        plain = "\n".join(self.plain).strip()
        parts, hidden = [], False
        for h in self.html:
            got, hid = html_read(h)
            parts.append(got)
            hidden = hidden or hid
        text = "\n".join(parts).strip()
        if hidden:
            self.notes.append("html_hidden")
        long_plain = len("".join(plain.split())) >= MIN_PLAIN
        if long_plain and text:
            # メールソフトは HTML の側を見せる。ツールが読む側と数字が違えば、人に知らせる
            def numbers(s: str) -> set:
                return set(re.findall(r"\d{3,}", unicodedata.normalize("NFKC", s).replace(",", "")))

            if numbers(plain) != numbers(text):
                self.notes.append("html_differs")
        if long_plain or not self.html:
            return plain, ("plain" if plain else "none")
        # text/plain が「HTML でご覧ください」だけのメールがあるので、短いときは HTML を使う
        return (text, "html") if text else (plain, "plain" if plain else "none")


def _pdf_pages(path: Path) -> dict:
    env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent))
    try:
        done = subprocess.run(
            [sys.executable, "-m", "mail_to_deck.pdfworker", path.name, str(MAX_PAGES)],
            capture_output=True, timeout=PDF_SECONDS, env=env, cwd=str(path.parent),
        )
        return json.loads(done.stdout.decode("utf-8"))
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except (ValueError, OSError):
        return {"error": "broken"}


def _date(msg) -> tuple[str, str | None]:
    raw = msg.get("Date")
    if not raw:
        return "", None
    try:
        dt = email.utils.parsedate_to_datetime(str(raw))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        dt = dt.astimezone(datetime.timezone.utc)
        if not 2000 <= dt.year <= 2100:
            return show(raw), None
        return show(raw), dt.isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return show(raw), None


def _read_one(data: bytes, folder: Path) -> dict:
    """メール1通を読み、フォルダにファイルを書く。mail.json の中身(files を除く)を返す。"""
    info = {
        "date": "", "date_utc": None, "from": "", "subject": "", "message_id": "",
        "body_source": "none", "notes": [], "error": None, "attachments": [],
    }
    if len(data) > MAX_EML:
        raise Unreadable("too_big")
    try:
        msg = email.message_from_bytes(data, policy=email.policy.default)
        headers = {h: msg.get(h) for h in ("From", "Date", "Subject")}
    except Exception:  # noqa: BLE001 壊れたヘッダは、形でないメールとして扱う
        raise Unreadable("not_mail") from None
    if not any(headers.values()):
        raise Unreadable("not_mail")
    info["from"], info["subject"] = show(headers["From"]), show(headers["Subject"])
    info["message_id"] = show(msg.get("Message-ID"))
    info["date"], info["date_utc"] = _date(msg)
    if info["date_utc"] is None:
        info["notes"].append("bad_date")

    w = _Walk()
    try:
        w.walk(msg, 0, 0)
    except Unreadable:
        raise
    except Exception:  # noqa: BLE001
        raise Unreadable("not_mail") from None
    body, source = w.body()
    for inner, _ in w.nested:
        body = f"{body}\n{FORWARD_MARK}\n{inner}".strip()
    if w.nested and source == "none" and body:
        source = "plain"
    if not body and not w.attachments:
        raise Unreadable("not_mail")
    if len(body) > MAX_CHARS:
        raise Unreadable("too_long")
    info["body_source"] = source
    info["notes"] += w.notes
    write_text(folder / "body.txt", body + ("\n" if body else ""))

    for i, (name, payload) in enumerate(w.attachments, 1):
        if i > MAX_ATTACH:
            info["notes"].append("too_many_attachments")
            break
        kind = _kind(payload)
        att = {"name": f"a{i:02d}", "original": name, "kind": kind, "size": len(payload),
               "pages": None, "image_pages": [], "error": None}
        if kind == "other":
            info["attachments"].append(att)
            continue
        ext = {"pdf": "pdf", "png": "png", "jpeg": "jpg"}[kind]
        path = folder / f"{att['name']}.{ext}"
        write_bytes(path, payload)
        if kind == "pdf":
            got = _pdf_pages(path)
            if "error" in got:
                att["error"] = got["error"]
            elif sum(len(p) for p in got["pages"]) > MAX_CHARS:
                att["error"] = "too_long"
            else:
                att["pages"] = len(got["pages"])
                for n, text in enumerate(got["pages"], 1):
                    text = clean(text)
                    if len("".join(text.split())) < MIN_PAGE_CHARS:
                        att["image_pages"].append(n)
                        text = ""
                    write_text(folder / f"{att['name']}.p{n:03d}.txt", text)
        info["attachments"].append(att)
    return info


def run(inbox: Path, work: Path, config_folder: Path) -> int:
    inbox, work = Path(inbox), Path(work)
    check_folders(work, inbox, config_folder)
    from .errors import StopError

    if not inbox.is_dir():
        raise StopError("原本のフォルダがありません。--inbox を確かめてください(§2.1)")
    from . import config as config_mod

    config_mod.load(config_folder)  # 使わないが、誤った設定のまま進めない(§3.3)
    with Lock(work):
        st = state_mod.load(work)
        log = RunLog(work, "ingest")
        files = sorted(p for p in inbox.iterdir() if p.is_file() and not p.name.startswith("."))
        emls = [p for p in files if p.suffix.lower() == ".eml"]
        skipped_files = len(files) - len(emls)
        new, failed, same = 0, 0, 0
        message_ids = {m.get("message_id"): k for k, m in st["mails"].items() if m.get("message_id")}
        for path in emls:
            data = path.read_bytes()
            sha = sha256_bytes(data)
            mail_id = sha[:16]
            known = st["mails"].get(mail_id)
            if known is not None:
                if known.get("sha") != sha:
                    raise StopError(f"メールID {mail_id} が、中身の違う2つのメールで重なりました。起きないはずのことです(§4.1)")
                same += 1
                continue
            folder = work / "mails" / mail_id
            info = None
            try:
                info = _read_one(data, folder)
            except Unreadable as e:
                info = {"date": "", "date_utc": None, "from": "", "subject": "", "message_id": "",
                        "body_source": "none", "notes": [], "error": e.code, "attachments": []}
                for leftover in folder.glob("*") if folder.exists() else []:
                    leftover.unlink()
                failed += 1
                log.add("ingest", "unreadable", mail_id, e.code)
            except Exception as e:  # noqa: BLE001 1通のせいで、後ろのメールを止めない
                info = {"date": "", "date_utc": None, "from": "", "subject": "", "message_id": "",
                        "body_source": "none", "notes": [], "error": "program", "attachments": []}
                for leftover in folder.glob("*") if folder.exists() else []:
                    leftover.unlink()
                failed += 1
                log.add("ingest", "error", mail_id, type(e).__name__)
            else:
                new += 1
                log.add("ingest", "ok", mail_id, n=len(info["attachments"]))
            if info["message_id"] and info["message_id"] in message_ids:
                info["notes"].append("same_message_id")
            elif info["message_id"]:
                message_ids[info["message_id"]] = mail_id
            hashes = {p.name: sha256_bytes(p.read_bytes()) for p in sorted(folder.glob("*"))} if folder.exists() else {}
            doc = {"schema": 1, "mail_id": mail_id, "file": show(path.name), **info, "files": hashes}
            write_json(folder / "mail.json", doc)
            # mail.json そのもののハッシュも持つ。画像のページの一覧を書きかえて、確かめを避けるのを見つけるため(§4.5)
            hashes = dict(hashes, **{"mail.json": sha256_bytes((folder / "mail.json").read_bytes())})
            entry = state_mod.mail_entry()
            entry.update(sha=sha, files=hashes, error=info["error"], message_id=info["message_id"])
            st["mails"][mail_id] = entry
            # 1通ごとに状態を残す。途中で止まっても、済んだメールをやり直さない
            state_mod.save(work, st)
        state_mod.save(work, st)
        log.add("ingest", "summary", reason="", n=new)
        log.close()
        print(f"取り込み: 新しいメール {new} 通、取り込めないメール {failed} 通、すでにあるメール {same} 通、読まなかったファイル {skipped_files} 個")
        return 2 if failed else 0
