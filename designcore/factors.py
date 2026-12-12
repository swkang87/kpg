"""노선별 원수량과 토량 변화율을 적용한 참고 수량을 구분한다."""
from itertools import groupby
from math import isfinite

from .model import Result, Row, Section


def _finite(value):
    try:
        return type(value) in (int, float) and isfinite(value)
    except OverflowError:
        return False


def _factor(policy, key):
    if key not in policy:
        return None
    value = policy[key]
    if not _finite(value) or value <= 0:
        raise ValueError(f"토량 변화율 {key}에는 0보다 큰 유한한 숫자를 입력하세요")
    return value


def _convert(volume, factor, key, *, divide=False):
    if volume is None or factor is None:
        return None
    converted = volume / factor if divide else volume * factor
    if not _finite(converted) or (volume and not converted):
        raise ValueError(f"토량 변화율 {key} 적용 결과가 수치 범위를 벗어났습니다")
    return converted


def _alignment(row):
    if not isinstance(row, Row) or not isinstance(row.section, Section):
        raise ValueError("노선별로 계산한 단면 행이 필요합니다")
    key = row.section.alignment_id
    if not isinstance(key, str) or not key.strip():
        raise ValueError("계산한 단면의 노선 ID를 확인하세요")
    return key


def _totals(rows):
    """본표의 마지막 누가를 그대로 사용한다. 첫 행의 빈 구간량은 정상이다."""
    complete, positive_length = True, False
    for i, row in enumerate(rows):
        values = (row.cut_m2, row.fill_m2, row.cumulative_cut_m3, row.cumulative_fill_m3)
        interval = (row.length_m, row.cut_m3, row.fill_m3)
        if any(v is not None and (not _finite(v) or v < 0) for v in values + interval):
            raise ValueError("단면적·거리·물량은 유한한 0 이상의 숫자여야 합니다")
        if row.issue or None in values or (i and None in interval):
            complete = False
        if i and row.length_m:
            positive_length = True
    if not complete or not positive_length:
        return None, None
    return row.cumulative_cut_m3, row.cumulative_fill_m3


def summarize(result: Result, policy: dict) -> list[dict]:
    """미입력 계수를 추정하지 않는다. C는 다짐/자연, L은 느슨한 상태/자연이다."""
    if not isinstance(result, Result) or not result.rows:
        raise ValueError("노선별로 계산한 결과가 필요합니다")
    if not isinstance(policy, dict):
        raise ValueError("토량 변화율 설정을 확인하세요")
    compaction = _factor(policy, "C")
    loosening = _factor(policy, "L")
    totals = {}
    for alignment, rows in groupby(result.rows, _alignment):
        if alignment in totals:
            raise ValueError(f"노선 {alignment}의 단면이 연속되지 않습니다")
        cut, fill = _totals(rows)
        totals[alignment] = {
            "alignment_id": alignment,
            "cut_m3": cut,
            "fill_m3": fill,
            "simple_difference_m3": None if cut is None else cut-fill,
            "compact_cut_m3": _convert(cut, compaction, "C"),
            "loose_cut_m3": _convert(cut, loosening, "L"),
            "bank_for_fill_m3": _convert(fill, compaction, "C", divide=True),
            "C": compaction, "L": loosening,
            "C_status": "미검토" if compaction is None else "입력됨",
            "L_status": "미검토" if loosening is None else "입력됨",
        }
    return list(totals.values())
