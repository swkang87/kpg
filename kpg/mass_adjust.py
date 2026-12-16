"""한 공종 수동 입력, 엑셀, 구간 조정의 공통 적용과 선택분 재계산."""
from decimal import DecimalException
from math import isfinite

from designcore.road_mass import ledger
from designcore.road_materials import ITEMS
from designcore.road_slopes import positive

FACE = {"single": "일반", "before": "직전", "after": "직후"}


def caption(row):
    return f"{row['station_label']} {FACE[row['face']]}"


def updated(values, changes):
    manual = dict(values)
    for key, value in changes.items():
        if key not in ITEMS:
            raise ValueError("수정할 공종을 확인하세요.")
        if value is None:
            manual.pop(key, None)
        else:
            manual[key] = positive(value, "수동 면적", zero=True)
    return manual


def apply_edits(data, rows, changes, note, *, preserve_reason=False):
    """새 입력 사본에만 적용한다. 같은 단면의 표준횡단과 다른 공종은 유지한다."""
    edits = data.setdefault("edits", [])
    by_key = {(e["station_m"], e["face"]): e for e in edits}
    for i, patch in sorted(changes.items()):
        row = rows[i]
        pos = row["station_m"], row["face"]
        entry = by_key.get(pos)
        if entry is None:
            entry = dict(station_m=pos[0], face=pos[1])
            edits.append(entry)
        previous = row["manual_m2"]
        keep = preserve_reason and any(k not in patch and v is not None for k, v in previous.items())
        reason = row["note"] if keep else note
        if keep and note != reason:
            from .design_road import _label
            reason = _label(reason+" / "+note, "기존 사유와 추가 사유")
        entry.update(manual_m2=updated(previous, patch), note=reason)
    return data


def preview(data, rows, changes):
    """선택한 변경을 함께 적산한다. 인접 단면의 공통 구간과 공제를 한 번만 계산한다."""
    revised = [row.copy() for row in rows]
    for i, patch in changes.items():
        row = revised[i]
        row.update(manual_m2=updated(row["manual_m2"], patch), note="선택분 검토")
    try:
        totals = ledger(revised, data["policy"], data["alignment_id"])
        if not all(isfinite(totals[k]) for k in ("cut_m3", "fill_m3", "net_m3")):
            raise OverflowError
        if any(not isfinite(r["cumulative_m3"]) for r in revised if r["cumulative_m3"] is not None):
            raise OverflowError
    except (DecimalException, OverflowError) as exc:
        raise ValueError("면적 또는 환산 수량이 계산 범위를 벗어났습니다.") from exc
    return revised, totals


def range_changes(rows, start, end, method, first, second=None, target=None):
    """당초 채택값을 기준으로 양 끝 단면까지 조정 후보를 만든다."""
    from decimal import Decimal
    if not 0 <= start <= end < len(rows):
        raise ValueError("시작 단면이 끝 단면보다 뒤에 있습니다. 직전·직후 순서를 확인하세요.")
    count = {"zero": 1, "clear": 1, "swap": 2, "add": 3, "subtract": 3}.get(method)
    if count is None:
        raise ValueError("토공량조정 방법을 확인하세요.")
    keys = (first, second, target)[:count]
    if len(set(keys)) != count or not set(keys) <= ITEMS.keys():
        raise ValueError("서로 다른 공종을 선택하세요.")
    changes = {}
    for i in range(start, end+1):
        row = rows[i]
        area = row["area_m2"]
        if method == "clear":
            patch = {first: None}
        elif method == "zero":
            patch = {first: 0.}
        elif method == "swap":
            if area[first] == area[second]:
                continue
            patch = {first: area[second], second: area[first]}
        else:
            a, b = Decimal(str(area[first])), Decimal(str(area[second]))
            value = a + b if method == "add" else a - b
            if value < 0 or not isfinite(float(value)):
                raise ValueError(f"{caption(row)}  {ITEMS[target]} 결과가 음수이거나 너무 큽니다.")
            patch = {target: float(value)}
        diff = {k:v for k,v in patch.items() if v != row["manual_m2"].get(k)}
        if diff:
            changes[i] = diff
    return changes
