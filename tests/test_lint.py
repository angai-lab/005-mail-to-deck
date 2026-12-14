"""仕様書 §14 の 20: プログラムの本体に、業務の言葉と項目の名前を書かない。"""
import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_20_src_has_no_business_words():
    words = tomllib.loads((ROOT / "sample-data" / "config" / "business.toml").read_text(encoding="utf-8"))["lint"]["words"]
    assert words
    bad = []
    for path in sorted((ROOT / "src").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        bad += [f"{path.name}: {w}" for w in words if w in text]
        bad += [f"{path.name}: {m}" for m in set(re.findall(r"\bf_[a-z0-9_]+", text))]
    assert bad == []
