"""도로·단지 설계의 반올림 전 수량을 읽기 전용으로 점검한다."""
from bisect import bisect_left, bisect_right
from decimal import Decimal
from fractions import Fraction
from math import isclose
from sys import float_info

from .quantity import _volume


_ITEMS = (("cut", "절토"), ("fill", "성토"))
_LIMITS = {"cut_m3": "구간 절토량", "fill_m3": "구간 성토량",
           "max_gap_m": "측점 간격", "area_jump_m2": "단면적 변화"}


def _number(value):
    return type(value) in (int, float) and -float_info.max <= value <= float_info.max


def validate_limits(limits=None) -> dict:
    """지정한 양수 한계만 사용한다. 공종별 기본 경고값은 두지 않는다."""
    if limits is None:
        return {}
    if not isinstance(limits, dict) or limits.keys() - _LIMITS.keys():
        raise ValueError("수량 경고 항목은 절토량, 성토량, 측점 간격, 단면적 변화만 지원합니다")
    result = {}
    for key, value in limits.items():
        if not _number(value) or value <= 0:
            raise ValueError(f"{_LIMITS[key]} 경고값에는 유한한 양수를 지정하세요")
        result[key] = float(value)
    return result


def _matches(value, expected):
    if expected is None:
        return value is None
    return _number(value) and isclose(value, expected, rel_tol=1e-11)


def _difference(end, start):
    # 도로와 단지 계산기처럼 표기 측점의 십진 차를 쓴다.
    return float(Decimal(str(end)) - Decimal(str(start)))


def _road_marks(data, rows, marks):
    """도로에서 지정 측점이 없을 때만 종단 변화점도 자동 생성된다."""
    if not marks and "stations" not in data:
        a, b = rows[0].get("station_m"), rows[-1].get("station_m")
        if _number(a) and _number(b):
            for point in data.get("profile", []):
                s, length = point.get("station_m"), point.get("curve_length_m", 0)
                if _number(s) and _number(length):
                    center, half = Fraction(str(s)), Fraction(str(length)) / 2
                    marks.extend(float(p) for p in (center-half, center, center+half) if a <= p <= b)
    marks.extend(r["station_m"] for r in data.get("overrides", []) if _number(r.get("station_m")))
    for feature in data.get("ground_features", []):
        marks.extend(r["station_m"] for r in feature.get("profiles", []) if _number(r.get("station_m")))


def _expected(rows, start, stop, marks, changes, warn):
    """확인 가능한 예정 측점만 대조한다. 누락은 바로 뒤의 단면을 가리킨다."""
    positions = {}
    for i in range(start, stop):
        value = rows[i].get("station_m")
        if _number(value):
            positions.setdefault(value, i)
    if not positions:
        return
    actual = sorted(positions)
    for station in sorted(set(marks).union(changes)):
        index = positions.get(station)
        if index is None:
            nearest = actual[min(bisect_left(actual, station), len(actual)-1)]
            warn(positions[nearest], "expected_station", f"예정 측점 {station:g} m의 단면이 없습니다")
        elif station in changes and rows[index].get("face") != "before":
            warn(index, "face", f"표준횡단 변경 측점 {station:g} m의 직전·직후 구분을 확인하세요")


def _spacing(rows, i, start, stop, site, warn):
    row = rows[i]
    station, face = row.get("station_m"), row.get("face")
    first, last = i == start, i == stop-1
    if not _number(station):
        warn(i, "station", "측점 누가거리를 확인하세요")
    elif station < 0:
        warn(i, "negative", "측점 누가거리가 음수입니다")
    if site:
        expected = "after" if first else "before" if last else "single"
        valid = face == expected
    elif not first and rows[i-1].get("face") == "before":
        valid = face == "after"
    else:
        valid = face == "single" or (face == "before" and not last)
    if not valid:
        warn(i, "face", "측점의 직전·직후 순서와 시종점 구분을 확인하세요")
    length = row.get("length_m")
    if first:
        if length is not None:
            warn(i, "length", "첫 단면에는 구간 거리가 없어야 합니다")
        return None
    prior = rows[i-1]
    if not _number(station) or not _number(prior.get("station_m")):
        return None
    gap = _difference(station, prior["station_m"])
    pair = not site and prior.get("face") == "before" and face == "after"
    if gap < 0 or not _number(gap) or (gap == 0) != pair:
        warn(i, "station", "측점이 역순·중복이거나 직전과 직후의 위치가 다릅니다")
        return None
    if pair and prior.get("station_id") != row.get("station_id"):
        warn(i, "face", "직전과 직후의 측점 번호가 다릅니다")
    if _number(length) and length < 0:
        warn(i, "negative", "구간 거리가 음수입니다")
    elif not _matches(length, gap):
        warn(i, "length", f"구간 거리와 측점 차 {gap:g} m가 일치하지 않습니다")
    return gap


def _areas(row, i, warn):
    areas = {}
    missing = []
    for item, label in _ITEMS:
        value = row.get(item+"_m2")
        if not _number(value):
            missing.append(label)
        elif value < 0:
            warn(i, "negative", f"{label} 단면적이 음수입니다")
        else:
            areas[item] = value
    reason = row.get("issue")
    if reason:
        warn(i, "missing", f"단면 미산정. {reason}")
    elif missing:
        warn(i, "missing", "·".join(missing)+" 단면적이 없거나 유효하지 않습니다")
    elif any(k in row and not row[k] for k in ("ground", "stripped", "design")):
        warn(i, "missing", "지반선 또는 토공선이 없습니다")
    return areas


def _block(rows, start, stop, site, limits, warn):
    if stop-start < 2:
        warn(start, "station", "구간 계산에 필요한 단면이 두 개 미만입니다")
    totals = {"cut": 0., "fill": 0.}
    previous, identities = {}, set()
    for i in range(start, stop):
        row = rows[i]
        gap = _spacing(rows, i, start, stop, site, warn)
        identity = row.get("station_id")
        if not site and isinstance(identity, str):
            if identity in identities and gap != 0:
                warn(i, "station", "다른 측점과 측점 번호가 중복됩니다")
            identities.add(identity)
        if gap and "max_gap_m" in limits and gap > limits["max_gap_m"]:
            warn(i, "max_gap_m", f"측점 간격 {gap:g} m가 설정한 {limits['max_gap_m']:g} m를 넘습니다")
        areas = _areas(row, i, warn)
        for item, label in _ITEMS:
            field = item+"_m3"
            value = row.get(field)
            expected = None
            if gap is not None and item in previous and item in areas:
                try:
                    expected = _volume(previous[item], areas[item], gap)
                except ValueError:
                    warn(i, "arithmetic", f"{label} 구간량 계산 범위를 확인하세요")
                if gap > 0 and "area_jump_m2" in limits:
                    change = abs(_difference(areas[item], previous[item]))
                    if change > limits["area_jump_m2"]:
                        warn(i, "area_jump_m2",
                             f"{label} 단면적 변화 {change:g} ㎡가 설정한 {limits['area_jump_m2']:g} ㎡를 넘습니다")
            if _number(value) and value < 0:
                warn(i, "negative", f"{label} 구간량이 음수입니다")
            elif i == start and value is not None:
                warn(i, "arithmetic", f"첫 단면에는 {label} 구간량이 없어야 합니다")
            elif expected is not None and not _matches(value, expected):
                code = "missing" if value is None else "arithmetic"
                warn(i, code, f"{label} 구간량과 양단면평균 계산값 {expected:g} ㎥가 일치하지 않습니다")
            elif value is not None and gap is not None and expected is None:
                warn(i, "arithmetic", f"단면적 미확인 구간에 {label}량이 있습니다")
            if gap and field in limits and _number(value) and value > limits[field]:
                warn(i, field, f"구간 {label}량 {value:g} ㎥가 설정한 {limits[field]:g} ㎥를 넘습니다")
            if item not in areas or (i > start and expected is None):
                totals[item] = None
            elif i > start and totals[item] is not None:
                totals[item] += expected
            cumulative = "cumulative_"+field
            if cumulative in row and not _matches(row[cumulative], totals[item]):
                warn(i, "arithmetic", f"{label} 누가량이 구간 계산과 일치하지 않습니다")
        previous = areas
    return totals


def _summary(record, totals, index, warn):
    for item, label in _ITEMS:
        field = item+"_m3"
        if field in record and not _matches(record[field], totals[item]):
            warn(index, "total", f"{label} 합계와 구간 계산 결과를 확인하세요")
    complete = None not in totals.values()
    if "quantity_complete" in record and record["quantity_complete"] is not complete:
        warn(index, "total", "수량 산정 완료 표시와 단면별 계산 상태가 다릅니다")


def scan(record, limits=None) -> list[dict]:
    """편집 미리보기 또는 저장 결과를 점검한다. index는 원본 행 순서의 0 기반 번호다."""
    limits = validate_limits(limits)
    if not isinstance(record, dict):
        raise ValueError("도로 또는 단지 계산 결과가 필요합니다")
    rows = record.get("rows", record.get("sections"))
    if not isinstance(rows, (list, tuple)) or not rows or not all(isinstance(r, dict) for r in rows):
        raise ValueError("수량을 점검할 단면 목록이 없습니다")
    site = record.get("format") == "KPG-site-result/1" or any("block_id" in r for r in rows)
    findings = []

    def warn(index, code, text):
        findings.append(dict(index=index, code=code, message=text.encode("cp949", "replace").decode("cp949")))

    data = record.get("input") or {}
    if not isinstance(data, dict):
        raise ValueError("수량 계산의 설계 입력을 확인하세요")
    marks = sorted(v for v in (record.get("stations_m") or data.get("stations") or []) if _number(v))
    changes = {r["station_m"] for r in data.get("changes", []) if _number(r.get("station_m"))}
    if not site:
        _road_marks(data, rows, marks)
    summaries = {r.get("block_id"): r for r in record.get("summaries", [])}
    seen = set()
    start = 0
    overall = {"cut": 0., "fill": 0.}
    while start < len(rows):
        block = rows[start].get("block_id")
        if block is not None and not isinstance(block, str):
            raise ValueError("블록 번호는 문자열이어야 합니다")
        stop = start + 1
        while stop < len(rows) and rows[stop].get("block_id") == block:
            stop += 1
        if site and (not block or block in seen):
            warn(start, "station", "블록 번호가 없거나 같은 블록의 단면이 연속되지 않습니다")
        seen.add(block)
        totals = _block(rows, start, stop, site, limits, warn)
        if block in summaries:
            _summary(summaries[block], totals, stop-1, warn)
        if site and marks:
            a, b = rows[start].get("station_m"), rows[stop-1].get("station_m")
            if _number(a) and _number(b):
                _expected(rows, start, stop, marks[bisect_left(marks, a):bisect_right(marks, b)], (), warn)
        elif marks or changes:
            _expected(rows, start, stop, marks, changes, warn)
        for item in overall:
            if overall[item] is not None:
                overall[item] = None if totals[item] is None else overall[item] + totals[item]
        start = stop
    if site:
        for block in data.get("blocks", []):
            if block.get("id") not in seen:
                warn(0, "expected_station", f"블록 {block.get('id')}의 단면이 없습니다")
    _summary(record, overall, len(rows)-1, warn)
    return sorted(findings, key=lambda item: item["index"])
