"""공종 계산판의 토공경계와 재계산 대상. 편집 전 입력과 수동 원값은 보존한다."""
from copy import deepcopy

from designcore.road_mass import rounded
from designcore.road_slopes import positive
from .mass_adjust import apply_edits, preview


def _span(rows, first, last):
    if not 0 <= first <= last < len(rows):
        raise ValueError("계산할 시작 단면과 끝 단면의 순서를 확인하세요.")
    return range(first, last + 1)


def restore_plan(project, rows, first, last):
    """현재 단면과 명시적으로 고른 구간에서만 수동 토사절토를 해제한다."""
    changes = {i: {"soil": None} for i in _span(rows, first, last)
               if rows[i]["manual_m2"].get("soil") is not None or rows[i].get("hold_soil")}
    calculated, total = preview(project, rows, changes)
    return changes, calculated, total


def set_modes(project, rows, changes):
    """현재 단면 계산과 자동 복원을 메뉴와 입력창에서 같은 상태로 저장한다."""
    if not changes:
        return project
    data = _stations(project, rows)
    for i, hold in changes.items():
        if hold:
            data["stations"][i]["hold_soil"] = True
        else:
            data["stations"][i].pop("hold_soil", None)
    return data


def _apply_soil(data, rows, changes, note):
    """같은 측점의 다른 수동 공종에 이미 붙은 변경 사유는 남긴다."""
    if changes:
        apply_edits(data, rows, changes, note)
        reasons = {(r["station_m"], r["face"]): r["note"] for i, r in enumerate(rows)
                   if i in changes and any(k != "soil" and v is not None for k, v in r["manual_m2"].items())}
        for entry in data["edits"]:
            pos = entry["station_m"], entry["face"]
            if pos in reasons:
                entry["note"] = reasons[pos]


def restore(project, rows, first, last, *, note="선택 구간 토사절토 자동값 복원"):
    changes, _, _ = restore_plan(project, rows, first, last)
    modes = {i: False for i in changes if rows[i].get("hold_soil")}
    data = set_modes(project, rows, modes) if modes else deepcopy(project)
    _apply_soil(data, rows, changes, note)
    return data


def current(project, rows, index):
    """현재횡단 자동계산은 한 번만 채택한다. 수동 상태까지 해제하지 않는다."""
    data = restore(project, rows, index, index, note="현재횡단토공량 자동계산")
    row = rows[index]
    if row.get("hold_soil") or row["manual_m2"].get("soil") is not None:
        return set_modes(data, rows, {index: True})
    return data


def _stations(project, rows):
    # 자동 측점인 공종판은 편집하는 사본에만 현재 측점 목록을 고정한다.
    data = deepcopy(project)
    if "stations" not in data:
        data["stations"] = [dict(station_m=r["station_m"], face=r["face"]) for r in rows]
    if (len(data["stations"]) != len(rows) or
            any((s["station_m"], s.get("face", "single")) != (r["station_m"], r["face"])
                for s, r in zip(data["stations"], rows))):
        raise ValueError("원 계산판의 측점과 전후 구분을 다시 확인하세요.")
    return data


def _retain_soil(data, rows, selected):
    """수동 상태에서 한 번 계산한 토사 파일값을 다음 형상 변경 전 고정한다."""
    edits = {}
    for i in selected:
        row = rows[i]
        if not row.get("hold_soil") or row["manual_m2"].get("soil") is not None:
            continue
        value = row["area_m2"]["soil"]
        if rounded(value, data["policy"].get("soil_manual_digits")) != value:
            raise ValueError("파일값이 수동 자릿수보다 정밀합니다. 구간 자동값 복원 후 조건을 변경하세요.")
        edits[i] = {"soil": value}
    _apply_soil(data, rows, edits, "조건 변경 전 토사 파일값 유지")


def boundary(project, rows, index, direction, distance):
    """중심부터의 양의 거리. 해제 시 계획선 원형으로 다시 계산한다."""
    if direction not in ("left", "right", "both") or not 0 <= index < len(rows):
        raise ValueError("경계를 적용할 측점과 방향을 확인하세요.")
    data = _stations(project, rows)
    station = data["stations"][index]
    limits = station.setdefault("earthwork_limit", {})
    if distance is None and direction != "both" and direction not in limits:
        raise ValueError("해당 방향에 지정된 토공경계가 없습니다.")
    for side in (("left", "right") if direction == "both" else (direction,)):
        if distance is None:
            limits.pop(side, None)
        else:
            limits[side] = positive(distance, "토공경계 거리")
    if not limits:
        station.pop("earthwork_limit")
    if limits != rows[index].get("earthwork_limit", {}):
        _retain_soil(data, rows, [index])
    return data


def pavement(project, rows, first, last, strip):
    """철거 전 측량에만 한 띠의 기존 포장을 적용한다. 복수 철거 띠는 덮어쓰지 않는다."""
    selected = _span(rows, first, last)
    if strip is not None:
        if project["ground_state"] != "pre_demo":
            raise ValueError("철거 후 지반에는 기존 아스콘을 중복 공제할 수 없습니다.")
        left, right, depth = strip
        layer = dict(start_m=-positive(left, "좌측 철거 폭", zero=True),
                     end_m=positive(right, "우측 철거 폭", zero=True),
                     depth_m=positive(depth, "기존 아스콘 두께"))
        if layer["start_m"] >= layer["end_m"]:
            raise ValueError("좌우 철거 폭을 확인하세요.")
    data = _stations(project, rows)
    changed = []
    for i in selected:
        station = data["stations"][i]
        if len(station.get("removal", [])) > 1:
            raise ValueError("철거 띠가 여러 개인 단면입니다. 각 구간을 따로 확인하세요.")
        if station.get("removal", []) != ([] if strip is None else [layer]):
            changed.append(i)
        if strip is None:
            station.pop("removal", None)
        else:
            station["removal"] = [layer.copy()]
    _retain_soil(data, rows, changed)
    return data
