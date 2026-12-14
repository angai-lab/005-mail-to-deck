"""処理の記録(仕様書 §11)。メールの中身・値・名前は書かない(§2.3)。"""
from __future__ import annotations

import datetime
import json
from pathlib import Path


class RunLog:
    def __init__(self, work: Path, command: str):
        folder = Path(work) / "log"
        folder.mkdir(parents=True, exist_ok=True)
        n = 1 + max((int(p.stem.split("-")[1]) for p in folder.glob("run-*.jsonl") if p.stem.split("-")[1].isdigit()), default=0)
        self.path = folder / f"run-{n:05d}.jsonl"
        self.command = command
        self._fh = open(self.path, "a", encoding="utf-8")

    def add(self, stage: str, result: str, mail_id: str = "", reason: str = "", n: int | None = None) -> None:
        rec = {
            "time": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "command": self.command,
            "mail_id": mail_id,
            "stage": stage,
            "result": result,
            "reason": reason,
        }
        if n is not None:
            rec["n"] = n
        self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()
