"""台帳(Excel)の読み書き(仕様書 §8)。

どのセルも、文字のセルとして書く。件名や抜き書きは、送り主が決められる文字なので、
「=」で始まっても数式にしない。人が書いた列は、読んで状態のファイルに写す。
"""
from __future__ import annotations

import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .config import Config
from .errors import StopError

S_CONFIRM, S_BASIS, S_LIST, S_TRANSFER, S_MAIL, S_GUIDE, S_CONTROL = (
    "確認", "根拠", "一覧", "写し用", "メール", "読み方", "控え",
)
DECISIONS = ("確定", "保留", "作らない")
UNDO = "戻す"
TARGETS = ("対象", "対象外")
MARK = "○"

H_DECISION, H_ROW, H_STATUS, H_KIND, H_NOTES, H_PREV, H_FILE, H_SUBJECT = (
    "判断", "行の番号", "状態", "種類", "注意", "前の行", "ファイルの名前", "件名",
)
H_OVERFLOW, H_CANT, H_MEMO = "あふれの注意", "作れない理由", "メモ"
H_RESULT, H_NUMBER, H_VERSION, H_DECK = "結果", "資料の番号", "版", "資料のファイル"
H_DONE = "写した"
MAIL_HEADERS = ("メールID", "ファイルの名前", "日付", "差出人", "件名", "添付", "状態", "理由", "注意", "対象の指定", "読み直し")
BASIS_HEADERS = ("行の番号", "項目", "値の見え方", "値の種類", "根拠の一節", "未確認の読み取り", "出どころ", "要確認の理由")

_HEAD_FILL = PatternFill("solid", fgColor="DCE2D5")
_INPUT_FILL = PatternFill("solid", fgColor="F2F0E9")

GUIDE = (
    "この台帳の読み方",
    "",
    "・「確認」: まだ済んでいない記録。1件1行。値を原文(「根拠」のシート)と見比べて、「判断」に 確定 / 保留 / 作らない を入れる。",
    "・人が書いてよい列は、色の付いた列だけ: 「判断」、項目の値、「メモ」、「メール」の「対象の指定」「読み直し」、「写し用」の「写した」。",
    "・値を直したら、その値で資料が作られる。直した値は、原文と照らされない。型と範囲だけが確かめられる。",
    "・「状態」の「問題なし」は、「機械の確かめを通った」という意味。正しいという意味ではない。別の項目の数字を拾う誤りは、機械では見つけられない。",
    "・「要確認」で値が空の項目は、機械が確かめられなかったもの。原本を見て、値を入れる。",
    "・「要確認」でも値が入っている項目がある。画像から読んだ値(「注意」に出る)で、機械では確かめていない。原本と見比べる。",
    "・「根拠」の一節は、ツールが読んだ文字の抜き書き。メールソフトの見え方と違うことがある。新しい差出人、更新の候補、金額は、メールソフトの表示とも見比べる。",
    "・「メール」のシートで、状態が「対象外」のメールも、ときどき見る。案内を取りこぼしていないかを確かめるため。",
    "・「種類」の「重複の候補」「更新の候補」は、同じものが前に届いている、という知らせ。「前の行」が相手。決めるのは人。",
    "・「一覧」: 済んだ記録。「判断」に 戻す と書くと、次の回に「確認」に戻る。作った資料は消えない。",
    "・「メール」: 届いたメール1通につき1行。「対象の指定」に 対象 / 対象外、「読み直し」に ○ を書ける。",
    "・列やシートを足しても、次の回には残らない。書き込みは「メモ」に。色・幅・絞り込みも残らない。",
    "・行ごとの並べ替えはしてよい。列の一部だけを並べ替えると、行と値がずれるので、しない。",
    "・このファイルを開いたままでは、ツールは動かない。閉じてから頼む。",
)


def confirm_headers(cfg: Config) -> list[str]:
    return [H_DECISION, H_ROW, H_STATUS, H_KIND, H_NOTES, H_PREV, H_FILE, H_SUBJECT,
            *[f.label for f in cfg.fields], H_OVERFLOW, H_CANT, H_MEMO]


def list_headers(cfg: Config) -> list[str]:
    return [H_DECISION, H_ROW, H_RESULT, H_NUMBER, H_VERSION, H_DECK, H_KIND, H_NOTES, H_PREV, H_FILE, H_SUBJECT,
            *[f.label for f in cfg.fields], H_OVERFLOW, H_MEMO]


def transfer_headers(cfg: Config) -> list[str]:
    return [H_NUMBER, H_VERSION, *[label for _, label in cfg.transfer], H_NOTES, H_DONE]


def _clean(text) -> str | None:
    if text is None or text == "":
        return None
    # Excel が受け取らない制御の文字を落とす。落とさないと、1件のせいで台帳が書けなくなる
    return "".join(
        ch for ch in str(text)
        if ch in "\t\n" or (ord(ch) >= 32 and not 0xD800 <= ord(ch) <= 0xDFFF and ord(ch) not in (0xFFFE, 0xFFFF))
    )[:32000]


def _put(ws, row: int, col: int, text, fill=None) -> None:
    cell = ws.cell(row=row, column=col)
    value = _clean(text)
    cell.value = value
    if value is not None:
        cell.data_type = "s"
    cell.number_format = "@"
    cell.alignment = Alignment(vertical="top", wrap_text=False)
    if fill is not None:
        cell.fill = fill


def _sheet(wb, title: str, headers, rows, input_cols=(), widths=None):
    ws = wb.create_sheet(title)
    for c, h in enumerate(headers, 1):
        _put(ws, 1, c, h, _HEAD_FILL)
        ws.cell(row=1, column=c).font = Font(bold=True)
        ws.column_dimensions[get_column_letter(c)].width = (widths or {}).get(h, 16)
    for r, row in enumerate(rows, 2):
        for c, h in enumerate(headers, 1):
            _put(ws, r, c, row.get(h), _INPUT_FILL if h in input_cols else None)
    ws.freeze_panes = "A2"
    return ws


def write(path: Path, cfg: Config, model: dict, generation: int) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    labels = [f.label for f in cfg.fields]
    wide = {H_NOTES: 50, H_SUBJECT: 30, H_CANT: 40, H_MEMO: 30, H_ROW: 22, H_PREV: 22, H_FILE: 24,
            "根拠の一節": 50, "要確認の理由": 50, "メールID": 20, "理由": 40, "添付": 30, "差出人": 28}
    ws = _sheet(wb, S_CONFIRM, confirm_headers(cfg), model["confirm"], {H_DECISION, H_MEMO, *labels}, wide)
    dv = DataValidation(type="list", formula1='"' + ",".join(DECISIONS) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"A2:A{max(2, len(model['confirm']) + 1)}")
    _sheet(wb, S_BASIS, BASIS_HEADERS, model["basis"], (), wide)
    _sheet(wb, S_LIST, list_headers(cfg), model["list"], {H_DECISION, H_MEMO}, wide)
    _sheet(wb, S_TRANSFER, transfer_headers(cfg), model["transfer"], {H_DONE}, wide)
    _sheet(wb, S_MAIL, MAIL_HEADERS, model["mails"], {"対象の指定", "読み直し"}, wide)
    g = wb.create_sheet(S_GUIDE)
    for r, line in enumerate(GUIDE, 1):
        _put(g, r, 1, line)
    g.column_dimensions["A"].width = 120
    ctl = wb.create_sheet(S_CONTROL)
    _put(ctl, 1, 1, "generation")
    _put(ctl, 1, 2, str(generation))
    for c, h in enumerate([H_ROW, "hash", *cfg.keys], 1):
        _put(ctl, 2, c, h)
    for r, row in enumerate(model["control"], 3):
        _put(ctl, r, 1, row["rid"])
        _put(ctl, r, 2, row["hash"])
        for c, key in enumerate(cfg.keys, 3):
            _put(ctl, r, c, row["values"].get(key))
    ctl.sheet_state = "hidden"
    tmp = path.with_name(path.name + ".tmp")
    wb.save(tmp)
    tmp.replace(path)


def check_closed(path: Path) -> None:
    if path.with_name("~$" + path.name).exists():
        raise StopError(
            "台帳が開かれています。台帳を閉じてから、もう一度。Excel が落ちたあとで "
            f"~${path.name} が残っているなら、それを消してください(§8.7)"
        )


def _cell(cell) -> tuple[str, str]:
    """セルの中身を (種類, 文字) で返す。種類は s(文字として使える) か bad。"""
    v = cell.value
    if cell.data_type == "f":
        return "bad", "数式"
    if v is None:
        return "s", ""
    if isinstance(v, bool):
        return "bad", "真偽の値"
    if isinstance(v, (datetime.datetime, datetime.date, datetime.time)):
        return "bad", "日付に変わっている"
    if isinstance(v, int):
        return "s", str(v)
    if isinstance(v, float):
        return ("s", str(int(v))) if v.is_integer() else ("bad", "小数の数")
    return "s", str(v).strip()


def _table(wb, title: str, need: list[str]):
    if title not in wb.sheetnames:
        raise StopError(f"台帳に「{title}」のシートがありません。backup/ から台帳を戻してください(その後の書き込みは消えます。§8.7)")
    ws = wb[title]
    head = {}
    for c in range(1, ws.max_column + 1):
        _, text = _cell(ws.cell(row=1, column=c))
        if text and text not in head:
            head[text] = c
    missing = [h for h in need if h not in head]
    if missing:
        raise StopError(
            f"台帳の「{title}」の見出しが欠けています: {'、'.join(missing)}。"
            "backup/ から台帳を戻してください(その後の書き込みは消えます。§8.7)"
        )
    rows = []
    for r in range(2, ws.max_row + 1):
        row = {h: _cell(ws.cell(row=r, column=c)) for h, c in head.items() if h in need}
        if any(text for _, text in row.values()):
            rows.append(row)
    return rows


def _choice(row, header: str, allowed, where: str) -> str:
    kind, text = row[header]
    if kind == "bad" or (text and text not in allowed):
        raise StopError(f"{where} の「{header}」に、決まりにない文字があります。{' / '.join(allowed)} か、空にしてください(§8.4)")
    return text


def read(path: Path, cfg: Config) -> dict | None:
    """台帳から、人が書いたものと控えを読む。台帳が無ければ None。"""
    if not path.exists():
        return None
    check_closed(path)
    try:
        wb = load_workbook(path)
    except Exception:  # noqa: BLE001
        raise StopError("台帳が開けません。backup/ から台帳を戻してください(その後の書き込みは消えます。§8.7)") from None
    labels = [f.label for f in cfg.fields]
    out = {"confirm": {}, "list": {}, "mails": {}, "transfer": {}, "control": {}, "hashes": {}}
    if S_CONTROL not in wb.sheetnames:
        raise StopError("台帳に「控え」のシートがありません。backup/ から台帳を戻してください(§8.7)")
    ctl = wb[S_CONTROL]
    try:
        out["generation"] = int(_cell(ctl.cell(row=1, column=2))[1])
    except ValueError:
        raise StopError("台帳の世代の番号が読めません。backup/ から台帳を戻してください(§8.7)") from None
    keys = [_cell(ctl.cell(row=2, column=c))[1] for c in range(3, ctl.max_column + 1)]
    for r in range(3, ctl.max_row + 1):
        rid = _cell(ctl.cell(row=r, column=1))[1]
        if rid:
            out["hashes"][rid] = _cell(ctl.cell(row=r, column=2))[1]
            out["control"][rid] = {k: _cell(ctl.cell(row=r, column=c))[1] for c, k in enumerate(keys, 3) if k}

    for row in _table(wb, S_CONFIRM, [H_DECISION, H_ROW, *labels, H_MEMO]):
        rid = row[H_ROW][1]
        if not rid:
            continue
        if rid in out["confirm"]:
            raise StopError(f"台帳の「確認」に、同じ行の番号が2行あります: {rid}。片方を消してください(§8.4)")
        out["confirm"][rid] = {
            "decision": _choice(row, H_DECISION, DECISIONS, f"「確認」の行 {rid}"),
            "cells": {f.key: row[f.label] for f in cfg.fields},
            "memo": row[H_MEMO][1],
        }
    for row in _table(wb, S_LIST, [H_DECISION, H_ROW, H_MEMO]):
        rid = row[H_ROW][1]
        if not rid:
            continue
        if rid in out["list"] or rid in out["confirm"]:
            raise StopError(f"台帳に、同じ行の番号が2行あります: {rid}。片方を消してください(§8.4)")
        out["list"][rid] = {"decision": _choice(row, H_DECISION, (UNDO,), f"「一覧」の行 {rid}"), "memo": row[H_MEMO][1]}
    for row in _table(wb, S_MAIL, ["メールID", "対象の指定", "読み直し"]):
        mid = row["メールID"][1]
        if mid:
            out["mails"][mid] = {
                "target": _choice(row, "対象の指定", TARGETS, f"「メール」の行 {mid}"),
                "reread": _choice(row, "読み直し", (MARK,), f"「メール」の行 {mid}") == MARK,
            }
    for row in _table(wb, S_TRANSFER, [H_NUMBER, H_VERSION, H_DONE]):
        if row[H_NUMBER][1]:
            out["transfer"][f"{row[H_NUMBER][1]}-{row[H_VERSION][1]}"] = row[H_DONE][1]
    return out
