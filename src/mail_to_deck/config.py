"""設定の読み込みと検査(仕様書 §3)。

業務ごとの語は、すべて設定のフォルダにある。このパッケージの中には書かない。
"""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .errors import StopError
from .values import NUMERIC, TYPES

_KEY_RE = re.compile(r"f_[a-z0-9_]+")
NORMALIZERS = ("plain", "address_ja")


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    type: str
    required: bool = False
    identity: bool = False
    watch: bool = False
    normalize: str = "plain"
    anchors: tuple[str, ...] = ()
    avoid: tuple[str, ...] = ()
    min: str | None = None
    max: str | None = None
    max_chars: int | None = None
    options: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Category:
    name: str
    description: str
    needs_human: bool = False


@dataclass(frozen=True)
class Config:
    folder: Path
    fields: tuple[Field, ...]
    template: Path
    name_field: str | None
    target_description: str
    categories: tuple[Category, ...]
    transfer: tuple[tuple[str, str], ...]
    lint_words: tuple[str, ...]
    accept_judge: bool = False

    def field(self, key: str) -> Field:
        return self._by_key[key]

    @property
    def _by_key(self) -> dict:
        return {f.key: f for f in self.fields}

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(f.key for f in self.fields)

    def category(self, name: str) -> Category | None:
        return next((c for c in self.categories if c.name == name), None)


def _toml(path: Path) -> dict:
    try:
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except FileNotFoundError:
        raise StopError(f"設定のファイルがありません: {path.name}。設定のフォルダを確かめてください(§3)") from None
    except tomllib.TOMLDecodeError as e:
        raise StopError(f"設定のファイルが読めません: {path.name}({getattr(e, 'lineno', '?')} 行めのあたり)。TOML の書き方を直してください(§3)") from None


def _num(text, where: str) -> str | None:
    if text is None:
        return None
    try:
        Decimal(str(text))
    except InvalidOperation:
        raise StopError(f"設定の {where} が数として読めません。数を文字で書いてください(§3.1)") from None
    return str(text)


def load(folder: Path) -> Config:
    folder = Path(folder)
    raw = _toml(folder / "fields.toml")
    fields: list[Field] = []
    seen: set[str] = set()
    for i, f in enumerate(raw.get("field", []), 1):
        key = f.get("key", "")
        where = f"fields.toml の {i} 番めの項目"
        if not isinstance(key, str) or not _KEY_RE.fullmatch(key):
            raise StopError(f"{where}: key は f_ で始まる英小文字・数字・_ にしてください(§3.1)")
        if key in seen:
            raise StopError(f"{where}: key「{key}」が重なっています(§3.1)")
        seen.add(key)
        ftype = f.get("type")
        if ftype not in TYPES:
            raise StopError(f"{where}({key}): type は {' / '.join(TYPES)} のどれかにしてください(§3.1)")
        options = {str(k): tuple(str(x) for x in v) for k, v in (f.get("options") or {}).items()}
        if ftype == "choice" and not options:
            raise StopError(f"{where}({key}): choice には options が要ります(§3.1)")
        normalize = f.get("normalize", "plain")
        if normalize not in NORMALIZERS:
            raise StopError(f"{where}({key}): normalize は {' / '.join(NORMALIZERS)} のどちらかです(§7.2)")
        lo, hi = _num(f.get("min"), f"{key} の min"), _num(f.get("max"), f"{key} の max")
        if (lo or hi) and ftype not in NUMERIC:
            raise StopError(f"{where}({key}): min / max は money / area / integer だけに書けます(§3.1)")
        if lo and hi and Decimal(lo) > Decimal(hi):
            raise StopError(f"{where}({key}): min が max より大きくなっています(§3.3)")
        fields.append(
            Field(
                key=key,
                label=str(f.get("label", key)),
                type=ftype,
                required=bool(f.get("required", False)),
                identity=bool(f.get("identity", False)),
                watch=bool(f.get("watch", False)),
                normalize=normalize,
                anchors=tuple(str(x) for x in f.get("anchors", ())),
                avoid=tuple(str(x) for x in f.get("avoid", ())),
                min=lo,
                max=hi,
                max_chars=f.get("max_chars"),
                options=options,
            )
        )
    if not fields:
        raise StopError("fields.toml に項目がありません(§3.1)")
    if not any(f.identity for f in fields):
        raise StopError("identity = true の項目が1つも無いので、同じものを見分けられません。1つ以上に付けてください(§3.3)")

    biz = _toml(folder / "business.toml")
    template = biz.get("template", {}).get("path")
    if not template:
        raise StopError("business.toml に [template] path がありません(§3.2)")
    template_path = (folder / template).resolve()
    if not template_path.is_file():
        raise StopError(f"ひな形がありません: {template}(§3.2)")
    name_field = biz.get("deck", {}).get("name_field")
    if name_field is not None and name_field not in seen:
        raise StopError("[deck] name_field が、項目の定義にありません(§3.3)")
    tri = biz.get("triage", {})
    cats = tuple(
        Category(str(c.get("name", "")), str(c.get("description", "")), bool(c.get("needs_human", False)))
        for c in tri.get("categories", [])
    )
    if any(not c.name for c in cats) or len({c.name for c in cats}) != len(cats):
        raise StopError("[triage] の種類の name が空か、重なっています(§3.2)")
    transfer = []
    for col in biz.get("transfer", {}).get("columns", []):
        if col.get("field") not in seen:
            raise StopError("[transfer] columns に、項目の定義に無い項目があります(§3.3)")
        transfer.append((col["field"], str(col.get("label", col["field"]))))
    return Config(
        folder=folder,
        fields=tuple(fields),
        template=template_path,
        name_field=name_field,
        target_description=str(tri.get("target", "")),
        categories=cats,
        transfer=tuple(transfer),
        lint_words=tuple(str(w) for w in biz.get("lint", {}).get("words", [])),
        accept_judge=tri.get("accept_judge", False) is True,
    )
