"""측선의 부호 있는 횡거리와 중심선 곡률로 확장 폭과 철거 면적을 계산한다."""

from bisect import bisect_right
from itertools import pairwise
from math import fsum

from .geometry import number


def scalar(value, name="폭"):
    return float(number(value, name))


def taper(rows, start, end):
    """구간 밖은 양 끝 배분율을 유지한다. 연속한 절점은 하나의 q를 공유한다."""
    if not isinstance(rows, list) or len(rows) < 2:
        raise ValueError("D안은 [측점, 좌측 배분율]을 두 곳 이상 지정하세요")
    knots = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 2:
            raise ValueError("D안의 측점과 배분율 쌍을 확인하세요")
        s, q = map(scalar, row)
        if not start <= s <= end or not 0 <= q <= 1 or knots and s <= knots[-1][0]:
            raise ValueError("D안은 노선 안의 증가하는 측점과 0~1의 배분율이 필요합니다")
        knots.append((s, q))
    return knots


def share(knots, station):
    i = bisect_right(knots, (station, 2))
    if not i or i == len(knots):
        return knots[0 if not i else -1][1]
    (a, q), (b, r) = knots[i - 1 : i + 1]
    return q + (r - q) * (station - a) / (b - a)


def expand(left, right, target, q):
    delta = target - (left + right)
    if min(left, right) <= 0 or not 0 <= q <= 1 or delta < -1e-9:
        raise ValueError("관측 폭, 축소 설계 또는 배분율을 확인하세요")
    return left + q * delta, right + (1 - q) * delta


def bands(raw):
    """None은 전면, 빈 배열은 존치. 겹친 철거 지시는 합집합 한 번만 공제한다."""
    if raw is None:
        return None
    if not isinstance(raw, list) or len(raw) > 100:
        raise ValueError("철거 폭 구간은 100개 이내의 배열로 입력하세요")
    result = []
    for item in raw:
        if not isinstance(item, list) or len(item) != 2:
            raise ValueError("철거 폭에 [시작 횡거리, 끝 횡거리]가 필요합니다")
        a, b = map(scalar, item)
        if b <= a:
            raise ValueError("철거 구간의 끝 횡거리는 시작보다 커야 합니다")
        result.append((a, b))
    merged = []
    for a, b in sorted(result):
        if merged and a <= merged[-1][1]:
            a, b = merged[-1][0], max(b, merged.pop()[1])
        merged.append((a, b))
    return merged


def clipped(left, right, ranges):
    if ranges is None:
        return [(-left, right)]
    return [(max(-left, a), min(right, b)) for a, b in ranges if max(-left, a) < min(right, b)]


def strip_area(length, curvature, a, b, c, d):
    """두 끝의 구간 [a,b], [c,d]. 횡거리는 우측 양수, 곡률은 좌회전 양수."""
    if min(1 + curvature * x for x in (a, b, c, d)) <= 0:
        raise ValueError("안쪽 경계가 곡선 반지름에 도달했습니다")
    axis = length * ((b - a) + (d - c)) / 2
    # ∫(1+k*x) dx ds. 좌우 끝선이 누가거리에 대해 선형이므로 제곱항까지 정확하다.
    plan = axis + length * curvature * ((b * b + b * d + d * d) - (a * a + a * c + c * c)) / 6
    return axis, plan


def _piece(s, t, left, right, end_left, end_right, curvature, ranges):
    # 입구나 출구에서만 잘라 평균하면 두 측점 사이의 공백이나 포화 지점을 잃는다.
    result = []
    for low, high in ranges if ranges is not None else [(-max(left, end_left), max(right, end_right))]:
        cuts = {0.0, 1.0}
        for a, b in ((-left, -end_left), (right, end_right)):
            for limit in (low, high):
                if min(a, b) < limit < max(a, b):
                    cuts.add((limit - a) / (b - a))

        def limits(x):
            a = max(low, -left + (left - end_left) * x)
            b = min(high, right + (end_right - right) * x)
            return a, b

        for x, y in pairwise(sorted(cuts)):
            a, b = limits(x)
            c, d = limits(y)
            if max(b - a, d - c) <= 0:
                continue
            axis, plan = strip_area((y - x) * (t - s), curvature, a, max(a, b), c, max(c, d))
            result.append((s + (t - s) * x, s + (t - s) * y, axis, plan))
    return result


def quantities(rows, line, ranges, depth):
    """rows에 원곡선 시종점을 포함한다. 기존 측점 수량과 분할 적분을 함께 돌려준다."""
    segments, candidates = [], set()
    curves = list(line.curves)
    i = 0
    for a, b in pairwise(rows):
        s, t = a["station_m"], b["station_m"]
        if t <= s:
            raise ValueError("확장 검산 측점 순서를 확인하세요")
        while i < len(curves) and curves[i].ec_m <= s:
            i += 1
        k = 0.0
        if i < len(curves) and curves[i].bc_m < t:
            curve = curves[i]
            if s < curve.bc_m or t > curve.ec_m:
                raise ValueError("원곡선 시종점에서 측선을 분리하세요")
            k = (1 if curve.direction == "left" else -1) / curve.radius_m
        left, right = a["left_m"], a["right_m"]
        l2, r2 = b["left_m"], b["right_m"]
        u, v = a["plan_left_m"], a["plan_right_m"]
        w, z = b["plan_left_m"], b["plan_right_m"]
        axis, plan = strip_area(t - s, k, -u, v, -w, z)
        _, old_plan = strip_area(t - s, k, -left, right, -l2, r2)
        parts = _piece(s, t, left, right, l2, r2, k, ranges)
        for start, end, _, _ in parts:
            candidates.update(n for n in (start, end) if s + 1e-9 < n < t - 1e-9)
        widths = [fsum(y - x for x, y in clipped(lw, rw, ranges)) for lw, rw in ((left, right), (l2, r2))]
        by_station = (t - s) * sum(widths) / 2
        segments.append(
            dict(
                start_m=s,
                end_m=t,
                curvature=k,
                axis_m2=axis,
                plan_m2=plan,
                added_m2=plan - old_plan,
                existing_m2=old_plan,
                left_rate=(w - u) / (t - s),
                right_rate=(z - v) / (t - s),
                removal_station_m2=by_station,
                removal_station_m3=by_station * depth,
                removal_axis_m2=fsum(p[2] for p in parts),
                removal_plan_m2=fsum(p[3] for p in parts),
            )
        )
    totals = {k: fsum(r[k] for r in segments) for k in segments[0] if k.endswith(("_m2", "_m3"))}
    totals.update(
        removal_plan_m3=totals["removal_plan_m2"] * depth, removal_axis_m3=totals["removal_axis_m2"] * depth
    )
    return dict(totals=totals, transitions_m=sorted(candidates), segments=segments)
