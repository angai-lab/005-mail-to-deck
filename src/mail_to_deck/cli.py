"""コマンドの入口(仕様書 §2)。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import commands, ingest
from .errors import StopError


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="mail-to-deck", description="保存したメールから、確認用の台帳と資料を作る")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, needs in (("ingest", ("inbox", "work", "config")), ("check", ("work", "config")),
                        ("build", ("work", "config")), ("status", ("work",))):
        p = sub.add_parser(name)
        for arg in needs:
            p.add_argument(f"--{arg}", required=True, type=Path)
    try:
        args = parser.parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    try:
        if args.command == "ingest":
            return ingest.run(args.inbox, args.work, args.config)
        if args.command == "check":
            return commands.check(args.work, args.config)
        if args.command == "build":
            return commands.build(args.work, args.config)
        return commands.status(args.work)
    except StopError as e:
        print(f"止めました: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 例外の文には中身が入りうるので、クラスの名前だけ出す(§2.3)
        print(f"想定していない誤りで止まりました({type(e).__name__})。確定したファイルは壊れていません。もう一度動かしてください", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
