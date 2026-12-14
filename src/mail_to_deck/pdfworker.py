"""PDF の文字を、ページごとに取り出す。別のプロセスとして動かす(§4.2)。

なぜ別のプロセスか: 壊れた PDF や細工された PDF で読み取りが終わらなくなっても、
親の側で時間を切って、その添付だけを「開けない」にできるようにするため。
結果は JSON で標準出力に出す。中身の文字のほかは何も出さない。
"""
from __future__ import annotations

import json
import sys


def main(path: str, max_pages: int) -> int:
    from pypdf import PdfReader

    try:
        reader = PdfReader(path)
        if reader.is_encrypted:
            print(json.dumps({"error": "encrypted"}))
            return 0
        n = len(reader.pages)
        if n > max_pages:
            print(json.dumps({"error": "too_long"}))
            return 0
        pages = [(page.extract_text() or "") for page in reader.pages]
    except Exception as e:  # noqa: BLE001 どんな壊れ方でも、その添付だけの問題にする
        print(json.dumps({"error": "broken", "cls": type(e).__name__}))
        return 0
    print(json.dumps({"pages": pages}))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], int(sys.argv[2])))
