"""ファイルの読み書きの小さなツール。

書くときは、同じフォルダに一時の名前で書いてから名前を付け替える。
途中で止まっても、確定したファイルが半分だけ書かれた形で残らないようにするため(§2.4)。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .errors import StopError


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_bytes(path: Path, data: bytes) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def write_text(path: Path, text: str) -> None:
    write_bytes(path, text.encode("utf-8"))


def write_json(path: Path, obj) -> None:
    write_text(path, json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n")


def read_json(path: Path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


class Lock:
    """同時に2つ動かさないための印(§2.4)。"""

    def __init__(self, work: Path):
        self.path = Path(work) / ".lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise StopError(
                "ほかの実行が動いています。動いていないなら、作業フォルダの .lock を消してから、もう一度(§2.4)"
            ) from None
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *exc):
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        return False


def check_folders(work: Path, *others: Path) -> None:
    """作業フォルダが、原本や設定のフォルダと同じ・その中にあるときは止める(§2.1)。"""
    w = Path(work).resolve()
    for o in others:
        o = Path(o).resolve()
        if w == o or o in w.parents:
            raise StopError("作業フォルダが、原本または設定のフォルダと同じか、その中にあります。別の場所にしてください(§2.1)")
