"""한 횡단의 기존 포장 철거량, 토공 공제와 잔여 절성토를 분리한다."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from fractions import Fraction
from itertools import groupby, pairwise
from math import fsum

from .geometry import Span, _line, overlaps, profile
from .model import Point, Section
from .road import _out, _read
from .road_edges import _clip, build_edges
from .road_items import _subgrade


class _Hold(ValueError):
    """자료 부족으로 이 단면의 물량을 확정할 수 없다."""


@dataclass(frozen=True)
class _Strip:
    left: Fraction
    right: Fraction
    depth: Fraction


def _strips(rows):
    if rows is None:
        raise _Hold("철거 범위가 미확인입니다. 철거가 없으면 빈 목록을 지정하세요")
    if not isinstance(rows, (list, tuple)):
        raise ValueError("철거 범위는 횡거리 구간 목록으로 입력하세요")
    strips = []
    fields = ("start_m", "end_m", "depth_m")
    for row in rows:
        if not isinstance(row, dict) or row.keys() - set(fields):
            raise ValueError("철거 범위는 start_m, end_m, depth_m으로 지정하세요")
        if any(row.get(k) is None for k in fields):
            raise _Hold("철거 시작·끝 횡거리 또는 수직 깊이가 미확인입니다")
        left, right, depth = (_read(row[k], k) for k in fields)
        if left >= right or depth <= 0:
            raise ValueError("철거 끝 횡거리는 시작보다 크고 수직 깊이는 양수여야 합니다")
        strips.append(_Strip(left, right, depth))
    strips.sort(key=lambda s: s.left)
    if any(a.right > b.left for a, b in pairwise(strips)):
        raise _Hold("철거 구간이 겹칩니다. 적용 경계와 깊이를 먼저 확인하세요")
    return strips


def _points(rows, name):
    if rows is None:
        raise _Hold(f"{name}이 없습니다")
    if not isinstance(rows, (list, tuple)):
        raise ValueError(f"{name}은 횡거리와 표고의 목록이어야 합니다")
    points = []
    for row in rows:
        if isinstance(row, Point):
            p = row
        elif isinstance(row, (list, tuple)) and len(row) == 2:
            p = Point(*row)
        elif row is None:
            raise _Hold(f"{name}의 중간에 결측 정점이 있습니다")
        else:
            raise ValueError(f"{name}의 정점에 횡거리와 표고를 입력하세요")
        if p.offset_m is None or p.elevation_m is None:
            raise _Hold(f"{name}의 횡거리나 표고가 누락됐습니다")
        points.append(p)
    if len(points) < 2:
        raise _Hold(f"{name}의 정점이 부족합니다")
    _line(points, name, allow_vertical_chain=True)
    return tuple(points)


def _lower(ground, strips, topsoil, *, demo):
    """좌우 한쪽 극한을 따로 평가한다. 연속된 철거 띠 사이의 폭 0인 표토는 만들지 않는다."""
    if not topsoil and not (demo and strips):
        return ground
    spans, _ = _line(ground, "지반선", allow_vertical_chain=True)
    starts = [s.left for s in strips]
    breaks = sorted({x for s in strips for x in (s.left, s.right)})
    result = []

    def add(x, z, from_left):
        j = (bisect_left if from_left else bisect_right)(starts, x) - 1
        if j >= 0 and (x <= strips[j].right if from_left else x < strips[j].right):
            depth = strips[j].depth if demo else 0
        else:
            depth = topsoil
        point = Point(_out(x), _out(z-depth))
        if depth and point.elevation_m == _out(z):
            raise ValueError("철거·표토 제거 전후의 표고를 구분할 수 없습니다")
        if not result or point != result[-1]:
            result.append(point)

    for i, (offset, group) in enumerate(groupby(ground, key=lambda p: p.offset_m)):
        wall = list(group)
        start = len(result)
        x = _read(offset, "횡거리")
        if i or len(wall) > 1:
            add(x, _read(wall[0].elevation_m, "표고"), True)
        # 수직벽에서 하강 깊이는 양끝 한쪽 극한에 적용한다. 중간 실측점의 표고는 보존한다.
        for p in wall[1:-1]:
            result.append(Point(p.offset_m, p.elevation_m))
        if i < len(spans) or len(wall) > 1:
            add(x, _read(wall[-1].elevation_m, "표고"), False)
        if len(wall) > 2:
            chain = result[start:]
            up = wall[-1].elevation_m > wall[0].elevation_m
            if len(chain) != len(wall) or any(
                    (b.elevation_m <= a.elevation_m if up else b.elevation_m >= a.elevation_m)
                    for a, b in pairwise(chain)):
                raise _Hold("제거 후 수직벽의 중간 실측점과 양 끝 표고가 겹치거나 역전됩니다")
        if i < len(spans):
            span = spans[i]
            for cut in breaks[bisect_right(breaks, span.left):bisect_left(breaks, span.right)]:
                z = span.height(cut)
                add(cut, z, True)
                add(cut, z, False)
    return tuple(result)


def _zones(strips, left, right):
    """최종 설계 폭을 철거 띠와 노출부(철거 깊이 0)로 한 번씩만 덮는다."""
    zones = []
    cursor = left
    for band in strips:
        a, b = max(left, band.left), min(right, band.right)
        if a >= b:
            continue
        if cursor < a:
            zones.append(_Strip(cursor, a, Fraction(0)))
        zones.append(_Strip(a, b, band.depth))
        cursor = b
    if cursor < right:
        zones.append(_Strip(cursor, right, Fraction(0)))
    return zones


def _integrate(shape, zones, topsoil, post):
    """표시용 꺾임점의 반올림이 절성토를 만들지 않도록 원지반에서 유리수로 적분한다."""
    width = waste = excess = Fraction(0)
    cuts, fills, deductions = [], [], []
    for span, band, left, right in overlaps(shape.pieces, zones):
        a, b = span.height(left), span.height(right)
        depth = band.depth or topsoil
        removed = (right-left) * depth
        signed = (a+b) * (right-left) / 2
        deduction = 0
        # profile에서 절성 교점이 이미 분리됐다. 두께 교차점은 노상 두께와 같은 적분이다.
        if signed > 0 and depth:
            inverted = Span(span.left, span.right, -span.start, -span.end)
            deduction = _subgrade(inverted, left, right, depth)
        if band.depth:
            width += right-left
            waste += removed
            deductions.append(_out(deduction))
            excess = max(excess, depth - max(0, min(a, b)))

        # 차감 후 절토는 두 정책에서 같다. 절토를 넘는 제거분만 성토에 영향을 준다.
        cuts.append(_out(max(0, signed) - deduction))
        extra_fill = removed - deduction if post or not band.depth else 0
        fills.append(_out(max(0, -signed) + extra_fill))
    return fsum(cuts), fsum(fills), width, waste, fsum(deductions), excess


def _pairs(points, limits=None):
    if limits is None:
        return [[p.offset_m, p.elevation_m] for p in points]
    # 숫자 표기와 단면적 적분의 양 끝을 같은 유리수 보간으로 맞춘다.
    coords = _clip([(_read(p.offset_m, "횡거리"), _read(p.elevation_m, "표고"))
                    for p in points], *limits)
    return [[_out(x), _out(z)] for x, z in coords]


def calculate(ground, design, *, strips, mode, ground_state, topsoil_m=0., edges=None) -> dict:
    """기존 포장의 횡거리 띠마다 수직 깊이를 적용한다. 수량은 단면 기준 m 또는 ㎡다.

    post_demo_ground는 철거 후 지반으로 절성토와 사면을 산정한다. cut_clip_only는
    절토에서만 공제하며 성토와 사면은 포장 철거 전 그대로 둔다. 두 방식 모두 표토는
    철거 외측에만 적용한다. stripped는 수량 정책에 관계없이 실제 제거 후 지반이다.
    """
    if mode not in ("post_demo_ground", "cut_clip_only"):
        raise ValueError("철거 공제 방식 post_demo_ground 또는 cut_clip_only를 지정하세요")
    result = dict(mode=mode, cut_m2=None, fill_m2=None, demo_width_m=None, waste_m2=None,
                  deduction_m2=None, cut_deduction_m2=None, topsoil_m2=None, penetration_m=None,
                  ground=[], stripped=[], design=[], issues=[], warnings=[])
    try:
        if ground_state not in ("pre_demo", "post_demo", "unknown", None):
            raise ValueError("지반 상태는 pre_demo, post_demo, unknown 중 하나로 지정하세요")
        if ground_state in ("unknown", None):
            raise _Hold("철거 전 지반인지 확인할 수 없습니다")
        bands = _strips(strips)
        topsoil = _read(topsoil_m, "표토 깊이")
        if topsoil < 0:
            raise ValueError("표토 깊이는 음수일 수 없습니다")
        if ground_state == "post_demo" and (bands or topsoil):
            raise _Hold("이미 철거한 지반에 철거 또는 표토 제거를 다시 적용할 수 없습니다")
        raw = _points(ground, "지반선")
        line = _points(design, "토공선")
        post = mode == "post_demo_ground"
        physical = _lower(raw, bands, topsoil, demo=True)
        active = physical if post else _lower(raw, bands, topsoil, demo=False)
        if edges is not None and edges != {}:
            if any(a.offset_m == c.offset_m for pts in (raw, line) for a, c in zip(pts, pts[2:])):
                raise _Hold("수직벽 중간 정점이 있는 단면의 구조물·사면 확장에는 교점 확인이 필요합니다")
            active, line = build_edges(edges).extend(line, active)
            if not active:
                raise _Hold("지반 피복이 부족하거나 사면의 첫 교점을 찾지 못했습니다")
            if post:
                physical = active

        original, reason = profile(Section("", "", 0, "single", "", raw, line), allow_vertical_chain=True)
        if original is None:
            raise _Hold(reason)
        limits = original.pieces[0].left, original.pieces[-1].right
        span = limits[1] - limits[0]
        zones = _zones(bands, *limits)
        cut, fill, width, waste, cut_deduction, penetration = _integrate(original, zones, topsoil, post)
        result.update(cut_m2=cut, fill_m2=fill, demo_width_m=_out(width),
                      waste_m2=_out(waste), deduction_m2=_out(waste) if post else cut_deduction,
                      cut_deduction_m2=cut_deduction, topsoil_m2=_out((span-width)*topsoil),
                      penetration_m=_out(penetration), ground=_pairs(raw, limits),
                      stripped=_pairs(physical, limits), design=_pairs(line))
        if not post and penetration:
            result["warnings"].append(
                f"철거 두께가 절토 가능 깊이를 최대 {_out(penetration):.9g} m 초과합니다. "
                "하부선 관통분은 절토에서 공제하지 않고 기존 성토를 유지했습니다")
    except _Hold as exc:
        result["issues"].append(str(exc))
    except OverflowError as exc:
        raise ValueError("철거 단면의 수치 범위를 초과했습니다") from exc
    return result


def lower_for_slopes(ground, strips, ground_state):
    """사면을 찾기 전에 포장을 한 번 제거한다. 수직 경계의 두 표고를 모두 보존한다."""
    raw = _points(ground, "지반선")
    bands = _strips(strips)
    if ground_state not in ("pre_demo", "post_demo") or (bands and ground_state == "post_demo"):
        raise ValueError("철거 전후 구분 또는 아스콘 중복 공제를 확인하세요")
    if any(b.left < raw[0].offset_m or b.right > raw[-1].offset_m for b in bands):
        raise ValueError("철거 폭이 지형 밖입니다")
    return _pairs(_lower(raw, bands, 0, demo=True)), _out(sum((s.right-s.left)*s.depth for s in bands))
