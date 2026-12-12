"""같은 측선과 공종으로 확인된 두 단면의 폭별 비교 및 독립 조건시험.

좌우는 진행 방향 기준, 횡거리는 우측이 양수다. 기하 차이는 KPG - 원도,
조건시험은 변경판 - 기준판이다. 단독 효과를 순차 분해에 합산하지 않는다.
"""
from fractions import Fraction
from math import fsum, isclose, isfinite

from .geometry import Span, _line, _split, number
from .model import Point


_KINDS = ("common", "original_left", "original_right", "kpg_left", "kpg_right")
_FIELDS = ("original", "kpg", "delta", "ground", "lower", "width_effect", "lower_effect",
           "ground_effect", "ground_alone", "lower_alone")
_NAMES = ("원도 지반", "원도 하부선", "KPG 지반", "KPG 하부선")


def _amount(value, field):
    if value is None:
        return None
    result = number(value, field)
    if result < 0:
        raise ValueError(f"{field}에 음수를 사용할 수 없습니다")
    return result


def _value(value):
    if value is None:
        return None
    result = float(value)
    if not isfinite(result) or (value and not result):
        raise ValueError("산출값이 표현 범위를 벗어났습니다")
    return result


def _difference(a, b):
    return None if a is None or b is None else a-b


def _spans(points, name):
    """None 또는 [횡거리, None] 양쪽을 이어서 선분을 만들지 않는다."""
    if points is None:
        return []
    if not isinstance(points, (list, tuple)):
        raise ValueError(f"{name} 정점 목록이 필요합니다")
    spans, part = [], []
    previous = None
    for p in points:
        if p is not None:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise ValueError(f"{name}은 횡거리와 표고 쌍이어야 합니다")
            x, z = p
            offset = number(x, name+" 횡거리")
            if previous is not None and offset < previous:
                raise ValueError(f"{name} 횡거리가 역순입니다")
            previous = offset
            if z is not None:
                number(z, name+" 표고")
                part.append(Point(x, z))
                continue
        if len(part) >= 2:
            spans.extend(_line(part, name, allow_vertical_chain=True)[0])
        part = []
    if len(part) >= 2:
        spans.extend(_line(part, name, allow_vertical_chain=True)[0])
    return spans


def _clip(spans, left, right):
    result = []
    cursor = left
    for s in spans:
        a, b = max(left, s.left), min(right, s.right)
        if b <= a:
            continue
        if a != cursor:
            return None
        result.append(Span(a, b, s.height(a), s.height(b)))
        cursor = b
        if b == right:
            return result
    return None


def _area(top, bottom, item=None):
    if top is None or bottom is None:
        return None
    areas = (part.signed_area() for part in _split(top, bottom))
    if item == "cut":
        return fsum(a for a in areas if a > 0)
    if item == "fill":
        return fsum(-a for a in areas if a < 0)
    return fsum(areas)


def _bounds(section):
    if section is None:
        return None
    if not isinstance(section, dict):
        raise ValueError("단면은 지반, 하부선과 수량 경계가 있는 객체여야 합니다")
    bounds = section.get("bounds")
    if bounds is None or bounds == []:
        return None
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError("좌우 수량 경계 두 값이 필요합니다")
    if None in bounds:
        return None
    left, right = (number(x, "수량 경계") for x in bounds)
    if right <= left:
        raise ValueError("수량 경계는 좌측에서 우측으로 지정하세요")
    return left, right


def _band(kind, left, right, lines, work):
    row = dict(kind=kind, left_m=float(left), right_m=float(right), width_m=_value(right-left), issue="")
    if left == right:
        row.update({f+"_m2": 0. for f in _FIELDS})
        return row
    g0, h0, g1, h1 = clipped = [_clip(line, left, right) for line in lines]
    missing = [name for name, line in zip(_NAMES, clipped) if line is None]
    # o/k는 실제 수량 폭을 포함하는지 나타낸다. 폭 밖은 수량 0, 선 자체의 결측은 None이다.
    o = not kind.startswith("kpg_")
    k = not kind.startswith("original_")
    base = _area(g0, h0, work)
    changed = _area(g1, h1, work)
    lower_only = _area(g0, h1, work)
    ground_only = _area(g1, h0, work)
    row.update(original_m2=base if o else 0., kpg_m2=changed if k else 0.,
               ground_m2=_area(g1, g0), lower_m2=_area(h1, h0))
    if missing:
        row["issue"] = ", ".join(missing)+" 미확인"
        for field in _FIELDS:
            row.setdefault(field+"_m2", None)
        return row
    # 판본 순서는 원도 -> 폭 교체 -> 하부선 교체 -> 지반 교체다.
    row.update(delta_m2=row["kpg_m2"]-row["original_m2"],
               width_effect_m2=(k-o)*base,
               lower_effect_m2=(lower_only-base) if k else 0.,
               ground_effect_m2=(changed-lower_only) if k else 0.,
               ground_alone_m2=(ground_only-base) if o else 0.,
               lower_alone_m2=(lower_only-base) if o else 0.)
    return row


def _result(bands, unit, work, issues, warnings):
    result = dict(work_item=work, bands=bands, issues=issues, warnings=warnings)
    for field in _FIELDS:
        key = field+"_"+unit
        values = [r[key] for r in bands]
        result[key] = _value(fsum(values)) if values and None not in values else None
    return result


def compare_section(original, kpg, *, work_item="cut"):
    """두 입력은 각각 bounds=[좌,우], ground·lower=[[횡거리,표고], ...]로 받는다.

    ground_m2와 lower_m2는 각 선의 부호 있는 높이차 적분이다. 절성토의
    교차를 반영하는 수량 분해는 *_effect_m2, 원도 폭을 고정한 단독 시험은
    *_alone_m2다. 어느 한 선이 모자란 띠는 단독 면적만 보존하고 비교를 보류한다.
    """
    if work_item not in ("cut", "fill"):
        raise ValueError("비교 공종은 cut 또는 fill로 지정하세요")
    a, b = _bounds(original), _bounds(kpg)
    if not a or not b:
        return _result([], "m2", work_item, ["수량 경계 미확인"], [])
    if (any(s.get("work_item", work_item) != work_item for s in (original, kpg))
            or original.get("material_class") != kpg.get("material_class")):
        return _result([], "m2", work_item, ["공종 또는 재료 불일치"], [])
    left, right = max(a[0], b[0]), min(a[1], b[1])
    if left >= right:
        return _result([], "m2", work_item, ["공통 폭 없음"], [])
    parts = ((left, right), (a[0], left), (right, a[1]), (b[0], left), (right, b[1]))
    lines = [_spans(s.get(key), name) for s, key, name in zip(
        (original, original, kpg, kpg), ("ground", "lower", "ground", "lower"), _NAMES)]
    bands, issues, warnings = [], [], []
    for kind, (x, y) in zip(_KINDS, parts):
        row = _band(kind, x, y, lines, work_item)
        bands.append(row)
        if row["issue"]:
            issues.append(kind+" "+row["issue"])
        elif any(not isclose(row[f+"_effect_m2"], row[f+"_alone_m2"], rel_tol=1e-12, abs_tol=1e-12)
                 for f in ("ground", "lower")):
            region = "공통 폭" if kind == "common" else "외측"
            warnings.append(f"{region} {kind} 경로 의존: 순차분해와 단독 효과가 다릅니다")
    return _result(bands, "m2", work_item, issues, warnings) | {"material_class": original.get("material_class")}


def compare_interval(start, end, length_m):
    """대응이 검증된 두 단면의 동일 띠별 양단면평균량. 유효한 0 m와 결측을 구별한다."""
    length = _amount(length_m, "구간 길이")
    if start is None or end is None:
        return _result([], "m3", None, ["구간 단면 미확인"], []) | {"length_m": length_m}
    work = start["work_item"]
    issues = list(dict.fromkeys(start["issues"] + end["issues"]))
    warnings = list(dict.fromkeys(start["warnings"] + end["warnings"]))
    if length is None:
        issues.append("구간 길이 미확인")
    same_item = work == end["work_item"] and start.get("material_class") == end.get("material_class")
    if not same_item:
        issues.append("구간 공종 또는 재료 불일치")
    bands = []
    if start["bands"] and end["bands"] and same_item:
        for a, b in zip(start["bands"], end["bands"], strict=True):
            if a["kind"] != b["kind"]:
                raise ValueError("구간 양 끝의 폭 구분이 다릅니다")
            problems = [msg for msg in (a["issue"], b["issue"], "거리 미확인" if length is None else "") if msg]
            row = dict(kind=a["kind"], start_width_m=a["width_m"], end_width_m=b["width_m"],
                       issue=" · ".join(dict.fromkeys(problems)))
            for field in _FIELDS:
                u, v = a[field+"_m2"], b[field+"_m2"]
                row[field+"_m3"] = (None if None in (u, v, length) else
                                    _value((number(u, field)+number(v, field))*length/2))
            bands.append(row)
    return _result(bands, "m3", work, issues, warnings) | {
        "length_m": length_m, "material_class": start.get("material_class") if same_item else None}


def _rate(delta, original):
    return None if not original or delta is None else _value(100*delta/original)


def summarize(pairs):
    """단일 공종의 구간별 (원표, 기준판)에서 유효분 소계와 완전 합계를 구분한다."""
    valid = missing = 0
    total_o = total_b = absolute = Fraction()
    for o, b in pairs:
        o, b = _amount(o, "원표"), _amount(b, "기준판")
        if o is None or b is None:
            missing += 1
            continue
        valid += 1
        total_o += o
        total_b += b
        absolute += abs(b-o)
    complete = valid and not missing
    delta = total_b-total_o
    return dict(original=_value(total_o) if complete else None, baseline=_value(total_b) if complete else None,
                delta=_value(delta) if complete else None, rate_pct=_rate(delta, total_o) if complete else None,
                absolute_sum=_value(absolute) if complete else None, valid_rows=valid, missing_rows=missing,
                valid_delta=_value(delta) if valid else None, valid_absolute_sum=_value(absolute) if valid else None,
                valid_original=_value(total_o) if valid else None, valid_baseline=_value(total_b) if valid else None)


def _display(value, digits):
    # 10진 입력의 정확한 유리수에서 절반을 절댓값이 커지는 쪽으로 반올림한다.
    factor = 10**digits
    units = int(abs(value)*factor + Fraction(1, 2))
    return Fraction(-units if value < 0 else units, factor)


def effects(original, baseline, singles, combined, *, confirmed=None, digits=3):
    """동일 공종·범위의 O, B, {조건:S}, A를 받는다. confirmed는 확인분만 적용한 별도 판 수량이다.

    순서별 기여량과 범위는 두 조건에만 제공한다. 세 조건 이상은 상호작용의 총합만 낸다.
    표시 편차는 전체 잔차 표시값에서 각 항의 표시값 합계를 뺀 값이다.
    """
    if not isinstance(singles, dict) or not singles or any(
            not isinstance(k, str) or not k.strip() for k in singles):
        raise ValueError("이름이 있는 조건별 단독 시험값이 필요합니다")
    if type(digits) is not int or not 0 <= digits <= 10:
        raise ValueError("표시 소수 자릿수는 0~10 정수여야 합니다")
    o, b, a, c = (_amount(x, key) for x, key in zip(
        (original, baseline, combined, confirmed), ("원표", "기준판", "일괄판", "확인판")))
    trials = {k: _amount(v, k) for k, v in singles.items()}
    db, da = _difference(b, o), _difference(a, o)
    individual = {k: _difference(v, b) for k, v in trials.items()}
    issues = []
    orders, ranges = [], {}
    interaction = raw = gap = displayed_sum = None
    if o is None:
        issues.append("원표 미확인")
    if a is None or b is None or None in trials.values():
        issues.append("기준판 또는 조건별 수량 미확인")
    else:
        interaction = a-b-sum(individual.values())
        if len(trials) == 1 and interaction:
            raise ValueError("한 조건의 단독판과 일괄판 수량이 다릅니다")
        if len(trials) == 2:
            x, y = trials
            for first, second in ((x, y), (y, x)):
                contribution = {first: _value(individual[first]), second: _value(a-trials[first])}
                orders.append(dict(order=[first, second], contributions=contribution))
            ranges = {k: sorted(row["contributions"][k] for row in orders) for k in trials}
        if o is not None:
            terms = [db, *individual.values(), interaction]
            raw = da-sum(terms)
            displayed_sum = sum(_display(v, digits) for v in terms)
            gap = _display(da, digits)-displayed_sum
    return dict(original=original, baseline=baseline, singles=dict(singles), combined=combined, confirmed=confirmed,
                baseline_delta=_value(db), baseline_rate_pct=_rate(db, o),
                individual={k: _value(v) for k, v in individual.items()}, interaction=_value(interaction),
                combined_delta=_value(da), combined_rate_pct=_rate(da, o),
                confirmed_residual=_value(_difference(c, o)), orders=orders, ranges=ranges, digits=digits,
                raw_residual=_value(raw), display_gap=_value(gap), displayed_sum=_value(displayed_sum),
                issues=issues)
