"""ひな形に値を差し込んで、資料を作る(仕様書 §10)。

図形の数・位置・書体・色は変えない。文字の中の {{key}} だけを置きかえる。
"""
from __future__ import annotations

import re
from pathlib import Path

from pptx import Presentation

from .config import Config
from .errors import StopError
from .values import display

_PLACE_RE = re.compile(r"\{\{([a-z0-9_]+)\}\}")


def _shapes(shapes):
    for shape in shapes:
        if shape.shape_type == 6:  # グループ
            yield from _shapes(shape.shapes)
        else:
            yield shape


def _paragraphs(prs):
    for slide in prs.slides:
        for shape in _shapes(slide.shapes):
            if shape.has_text_frame:
                yield from shape.text_frame.paragraphs
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        yield from cell.text_frame.paragraphs


def _raw_text(part) -> str:
    return "".join(t.text or "" for t in part.element.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t"))


def placeholders(cfg: Config) -> set[str]:
    """ひな形にある差し込み先。定義に無いものや、差し込まない場所にあるものは止める(§3.3)。"""
    try:
        prs = Presentation(str(cfg.template))
    except Exception:  # noqa: BLE001
        raise StopError("ひな形が開けません。.pptx のファイルか確かめてください(§3.3)") from None
    for layout in list(prs.slide_layouts) + list(prs.slide_masters):
        if "{{" in _raw_text(layout):
            raise StopError("ひな形のレイアウトかマスターに {{ があります。差し込み先は、スライドの上に置いてください(§10.2)")
    found = set()
    for par in _paragraphs(prs):
        text = "".join(r.text for r in par.runs)
        found |= set(_PLACE_RE.findall(text))
        if "{{" in _PLACE_RE.sub("", text):
            raise StopError("ひな形に、形の合わない差し込み先があります。`{{key}}` は、空白なし・小文字の英数字で書いてください(§3.3)")
    unknown = found - set(cfg.keys)
    if unknown:
        raise StopError(f"ひな形に、項目の定義に無い差し込み先があります({len(unknown)} 個)。fields.toml の key と合わせてください(§3.3)")
    return found


def _fill(par, mapping: dict) -> None:
    runs = list(par.runs)
    full = "".join(r.text for r in runs)
    hits = list(_PLACE_RE.finditer(full))
    if not hits:
        return
    starts, pos = [], 0
    for r in runs:
        starts.append(pos)
        pos += len(r.text)

    def run_at(offset: int) -> int:
        k = 0
        for i, s in enumerate(starts):
            if s <= offset:
                k = i
        return k

    # 後ろから置きかえる。差し込んだ値の中に {{ があっても、もう一度は置きかえない
    for m in reversed(hits):
        value = mapping.get(m.group(1), "—")
        i, j = run_at(m.start()), run_at(m.end() - 1)
        head = runs[i].text[: m.start() - starts[i]]
        tail = runs[j].text[m.end() - starts[j] :]
        if i == j:
            runs[i].text = head + value + tail
        else:
            # 書式の切れ目をまたぐ差し込み先は、はじめの切れ目の書式にまとめる
            runs[i].text = head + value
            for k in range(i + 1, j):
                runs[k].text = ""
            runs[j].text = tail


def render(cfg: Config, values: dict, out: Path) -> None:
    mapping = {}
    for f in cfg.fields:
        shown = display(f.type, values.get(f.key))
        # 改行と制御の文字は、空白にする(文字の入れ物の中に改行の字を置くと、行は分かれず、壊れた見え方になる)
        mapping[f.key] = "".join(
            " " if ord(ch) < 32 else ch for ch in shown
            if not 0xD800 <= ord(ch) <= 0xDFFF and ord(ch) not in (0xFFFE, 0xFFFF)
        ).strip()
    prs = Presentation(str(cfg.template))
    for par in _paragraphs(prs):
        _fill(par, mapping)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".tmp")
    prs.save(str(tmp))
    tmp.replace(out)


def file_stem(cfg: Config, number: str, version: int, values: dict) -> str:
    stem = f"{number}-v{version}"
    if cfg.name_field and values.get(cfg.name_field):
        extra = "".join(ch for ch in values[cfg.name_field] if ch.isalnum())[:30]
        if extra:
            stem += "_" + extra
    return stem
