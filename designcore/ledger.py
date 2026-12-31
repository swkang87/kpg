"""측점별 공종 수량을 산정한다. 철거 후 단면과 공제 전 되메우기를 입력으로 사용한다."""
from decimal import Context, Decimal, ROUND_DOWN, ROUND_HALF_UP, localcontext
from itertools import groupby
from math import isfinite
from operator import itemgetter
from sys import float_info


MEASURES = {
    "cut_m2": "cut_m3", "fill_m2": "fill_m3",
    "soil_m2": "soil_m3", "ripping_m2": "ripping_m3", "blasting_m2": "blasting_m3",
    "subgrade_m2": "subgrade_m3", "embankment_m2": "embankment_m3",
    "topsoil_m2": "topsoil_m3", "removal_m2": "removal_m3", "clearing_m": "clearing_m2",
    "excavation_m2": "excavation_m3", "backfill_m2": "backfill_m3", "sand_m2": "sand_m3",
    "excavation_soil_m2": "excavation_soil_m3",
    "excavation_ripping_m2": "excavation_ripping_m3",
    "excavation_blasting_m2": "excavation_blasting_m3",
}
_PARTS = {
    "cut_m2": ("soil_m2", "ripping_m2", "blasting_m2"),
    "fill_m2": ("subgrade_m2", "embankment_m2"),
    "excavation_m2": ("excavation_soil_m2", "excavation_ripping_m2", "excavation_blasting_m2"),
}
_META = {"alignment_id", "station_id", "station_m", "face", "distance_m", "source",
         "ground_z_m", "design_z_m", "ground_note", "interval_hold"}
_NOTES = {"standard", "edition", "contract", "reviewer", "note"}
_ROUND = {"round": ROUND_HALF_UP, "truncate": ROUND_DOWN, "none": None}


def _validate(policy):
    if not isinstance(policy, dict) or policy.keys() - _NOTES - {
            "ground_state", "digits", "rounding", "total_digits"}:
        raise ValueError("수량 산정 조건과 지원 항목을 확인하세요")
    if policy.get("ground_state") not in ("post_demo", "unknown"):
        raise ValueError("지반 상태는 철거 후(post_demo) 또는 미확인(unknown)으로 지정하세요")
    if not isinstance(policy.get("rounding"), str) or policy["rounding"] not in _ROUND:
        raise ValueError("구간 계산은 round, truncate, none 중에서 선택하세요")
    for field in ("digits", "total_digits"):
        digits = policy.get(field)
        if field == "total_digits" and digits is None:
            continue
        if type(digits) is not int or not 0 <= digits <= 6:
            raise ValueError(f"{field}는 0~6 사이의 정수로 지정하세요")
    if any(not isinstance(policy[field], str) for field in policy.keys() & _NOTES):
        raise ValueError("설계 기준과 검토 근거는 문자열로 지정하세요")


def _value(x, name, *, signed=False):
    if type(x) not in (int, float) or not -float_info.max <= x <= float_info.max:
        raise ValueError(f"{name}에 유한한 수를 지정하세요")
    if not signed and x < 0:
        raise ValueError(f"{name}에 음수를 사용할 수 없습니다")
    return Decimal(str(x))


def _out(value):
    if value is None:
        return None
    number = float(value)
    if not isfinite(number) or (value and not number):
        raise ValueError("계산 값이 출력 가능한 수치 범위를 벗어났습니다")
    return number


def _columns(sections):
    if not isinstance(sections, list) or not sections:
        raise ValueError("단면 목록이 필요합니다")
    active = {"cut_m2", "fill_m2"}
    for i, row in enumerate(sections, 1):
        if not isinstance(row, dict) or row.keys() - _META - MEASURES.keys():
            raise ValueError(f"{i}행에 지원하지 않는 단면 항목이 있습니다")
        for field in ("ground_note", "interval_hold"):
            if field in row and (not isinstance(row[field], str) or not row[field].isprintable()):
                raise ValueError(f"{i}행 {field} 문자열을 확인하세요")
        for field in ("alignment_id", "station_id", "source"):
            name = row.get(field)
            if not isinstance(name, str) or not name.strip() or not name.isprintable():
                raise ValueError(f"{i}행 {field} 문자열을 확인하세요")
        active.update(row.keys() & MEASURES.keys())
    for field, parts in _PARTS.items():
        if active.intersection(parts):
            active.add(field)
            active.update(parts)
    return {k: v for k, v in MEASURES.items() if k in active}


def _distance(row, previous, name):
    """첫 행에는 구간이 없다. 단면의 직전·직후만 0 m로 연결한다."""
    station = _value(row.get("station_m"), name+" 측점", signed=True)
    face = row["face"]
    if face not in ("single", "before", "after"):
        raise ValueError(f"{name} 단면 구분을 확인하세요")
    if previous is None:
        if row.get("distance_m") is not None:
            raise ValueError(f"{name} 첫 단면에는 구간 거리를 지정할 수 없습니다")
        return None
    step = station - Decimal(str(previous["station_m"]))
    if step < 0 or (step == 0) != (previous["face"] == "before") or (step == 0) != (face == "after"):
        raise ValueError(f"{name} 측점 순서와 같은 측점의 직전·직후 쌍을 확인하세요")
    if "distance_m" not in row:
        return step
    distance = _value(row["distance_m"], name+" 구간 거리")
    if (distance == 0) != (step == 0):
        raise ValueError(f"{name} 직전에서 직후로 가는 구간만 거리 0 m여야 합니다")
    if abs(distance-step) > Decimal("1e-9"):
        row["issues"].append(f"명시한 거리 {distance} m와 측점 차 {step} m가 달라 명시한 거리 적용")
    return distance


def _ordered(sections, kind):
    seen = set()
    for alignment, group in groupby(sections, key=itemgetter("alignment_id")):
        if alignment in seen:
            raise ValueError(f"{alignment} 같은 노선의 단면을 연속해서 입력하세요")
        seen.add(alignment)
        stations = set()
        previous = None
        for section in group:
            row = dict(section, face=section.get("face", "single"), issues=[])
            name = f"{alignment}/{row['station_id']}/{row['face']}"
            distance = _distance(row, previous, name)
            if previous is None:
                site_edge = kind == "site" and row["face"] == "after"
                if row["face"] == "after" and not site_edge:
                    raise ValueError(f"{name} 첫 행의 직후 단면은 단지 시점에서만 가능합니다")
            identity = row["station_id"], row["face"]
            if identity in stations:
                raise ValueError(f"{name} 측점 번호와 직전·직후 구분이 중복됩니다")
            stations.add(identity)
            yield row, name, distance
            previous = row
        if len(stations) < 2 or site_edge != (previous["face"] == "before"):
            raise ValueError(f"{alignment} 단면 개수와 시종점의 직전·직후 구분을 확인하세요")


def _values(row, columns, name):
    for field in ("ground_z_m", "design_z_m"):
        if row.get(field) is not None:
            _value(row[field], name+" "+field, signed=True)
    values = {}
    for field in columns:
        if row.setdefault(field, None) is None:
            values[field] = None
            row["issues"].append(f"{field} 미확인. 해당 구간과 공종 합계 보류")
        else:
            values[field] = _value(row[field], name+" "+field)
    for field, parts in _PARTS.items():
        if parts[0] not in values or values[field] is None:
            continue
        known = [values[k] for k in parts if values[k] is not None]
        diff = sum(known) - values[field]
        if diff > Decimal("1e-9") or (len(known) == len(parts) and diff < Decimal("-1e-9")):
            raise ValueError(f"{name} {field}와 세부 분류 면적 합이 다릅니다")
    return values


def _interval(left, right, distance, quantum, rounding):
    if left is None or right is None:
        return None
    amount = (left+right)*distance/2
    return amount.quantize(quantum, rounding=rounding) if rounding else amount


def _check_amounts(amounts, issues, label):
    for field, parts in _PARTS.items():
        total = amounts.get(MEASURES[field])
        values = [amounts.get(MEASURES[k]) for k in parts]
        if total is None or None in values:
            continue
        diff = sum(values) - total
        if abs(diff) > Decimal("1e-9"):
            issues.append(f"{label}세부 분류 합과 {MEASURES[field]} 차이 {diff} ㎥. 각각의 수량 유지")


def _totals(sums, digits=None, issues=None):
    if digits is not None:
        unit = Decimal(1).scaleb(-digits)
        sums = {k: v.quantize(unit, rounding=ROUND_HALF_UP) if v is not None else None
                for k, v in sums.items()}
        _check_amounts(sums, issues, "표시 합계 반올림 후 ")
    cut, fill = sums["cut_m3"], sums["fill_m3"]
    net = None if cut is None or fill is None else cut - fill
    return {k: _out(v) for k, v in dict(sums, net_m3=net).items()}


def _calculate(sections, policy, kind):
    columns = _columns(sections)
    quantum = Decimal(1).scaleb(-policy["digits"])
    rounding = _ROUND[policy["rounding"]]
    label = {"round": "구간 반올림 후 ", "truncate": "구간 절사 후 ", "none": "구간 "}[policy["rounding"]]
    sums = {key: Decimal(0) for key in columns.values()}
    rows, issues = [], []
    if policy["ground_state"] == "unknown":
        issues.append("철거 후 지반 여부 미확인. 아스콘 철거량을 별도로 차감하지 않았습니다")
    prior = None
    for row, name, distance in _ordered(sections, kind):
        if distance is None:
            prior = None
        values = _values(row, columns, name)
        amounts = {}
        for field, key in columns.items():
            amount = None if prior is None or row.get("interval_hold") else _interval(
                prior[field], values[field], distance, quantum, rounding)
            amounts[key] = amount
            if prior is not None and sums[key] is not None:
                sums[key] = sums[key] + amount if amount is not None else None
        if row.get("interval_hold") and prior is not None:
            row["issues"].append("앞 구간 빠짐. " + row["interval_hold"])
        _check_amounts(amounts, row["issues"], label)
        row["distance_m"] = _out(distance)
        row["amounts"] = {k: _out(v) for k, v in amounts.items()}
        rows.append(row)
        issues.extend(f"{name} {message}" for message in row["issues"])
        prior = values
    return dict(rows=rows, totals=_totals(sums),
                display_totals=_totals(sums, policy.get("total_digits"), issues), issues=issues)


def calculate(sections, policy, *, kind="road"):
    """노선별 양단면평균을 구하고 선택한 구간 처리 후 공종별 합계를 낸다."""
    if kind not in ("road", "site"):
        raise ValueError("설계 종류는 도로(road) 또는 단지(site)로 지정하세요")
    _validate(policy)
    # 유한한 float 양끝 범위의 곱과 차까지 십진수로 보존한다.
    with localcontext(Context(prec=1300)):
        return _calculate(sections, policy, kind)
