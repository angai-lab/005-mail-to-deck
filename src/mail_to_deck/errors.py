"""終了コードに対応する誤り(仕様書 §2.2)。"""
from __future__ import annotations


class StopError(Exception):
    """処理の前に見つけて止める誤り(終了コード 1)。文には、中身の文字を入れない(§2.3)。"""
