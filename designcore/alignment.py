"""동·북 좌표(m)의 IP를 따라 직선과 접선 원곡선으로 평면선형을 만든다."""
from bisect import bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import atan2, cos, degrees, fsum, hypot, isfinite, pi, sin, ulp
from operator import attrgetter
from sys import float_info

from .geometry import number


@dataclass(frozen=True)
class Curve:
    """ip_index는 시점이 0인 입력 첨자다. 교각은 방향과 양의 크기로 나눈다."""
    ip_index: int
    direction: str
    radius_m: float
    tangent_length_m: float
    arc_length_m: float
    bc_m: float
    ec_m: float
    angle_deg: float


@dataclass(frozen=True)
class Position:
    station_m: float
    e_m: float
    n_m: float
    tangent_e: float
    tangent_n: float
    right_e: float
    right_n: float


@dataclass(frozen=True)
class _Part:
    # E + N*i 평면에서 양의 회전은 좌회전이다. 종점도 길이 없는 마지막 경계로 둔다.
    station: float
    origin: complex
    tangent: complex
    signed_radius: float = 0.


@dataclass(frozen=True)
class Alignment:
    start_sta_m: float
    end_sta_m: float
    curves: tuple[Curve, ...]
    _parts: tuple[_Part, ...]

    def at(self, station_m: float) -> Position:
        """주어진 누가거리에서 중심과 진행방향 단위접선, 우측 단위법선을 구한다."""
        if type(station_m) not in (float, int) or not self.start_sta_m <= station_m <= self.end_sta_m:
            raise ValueError(f"측점은 선형 범위 {self.start_sta_m}~{self.end_sta_m} m 안이어야 합니다")
        part = self._parts[bisect_right(self._parts, station_m, key=attrgetter("station"))-1]
        distance = station_m - part.station
        tangent = part.tangent
        if part.signed_radius:
            # 반각으로 현의 방향과 길이를 구한다. 큰 원의 중심에서 좌표를 빼지 않는다.
            half = distance / part.signed_radius / 2
            rotation = complex(cos(half), sin(half))
            chord = part.signed_radius * rotation.imag * 2
            point = part.origin + tangent * rotation * chord
            tangent *= rotation * rotation
        else:
            point = part.origin + tangent * distance
        if not isfinite(point.real) or not isfinite(point.imag):
            raise ValueError("측점 좌표의 계산 범위를 초과했습니다")
        return Position(float(station_m), point.real, point.imag, tangent.real, tangent.imag,
                        tangent.imag, -tangent.real)


def _read(ips):
    if not isinstance(ips, Sequence) or isinstance(ips, (str, bytes)) or len(ips) < 2:
        raise ValueError("시점과 종점을 포함해 IP가 두 개 이상 필요합니다")
    points, radii = [], []
    for i, item in enumerate(ips):
        if not isinstance(item, dict) or not {"e_m", "n_m"} <= item.keys() <= {"e_m", "n_m", "radius_m"}:
            raise ValueError(f"IP[{i}] 동·북 좌표 e_m, n_m과 선택 항목 radius_m을 확인하세요")
        points.append((number(item["e_m"], f"IP[{i}] e_m"), number(item["n_m"], f"IP[{i}] n_m")))
        radius = 0.
        if "radius_m" in item:
            if i == 0 or i == len(ips)-1:
                raise ValueError(f"IP[{i}] 시점과 종점에는 반지름을 지정할 수 없습니다")
            radius = float(number(item["radius_m"], f"IP[{i}] radius_m"))
            if radius <= 0:
                raise ValueError(f"IP[{i}] 곡선 반지름은 양수여야 합니다")
        radii.append(radius)
    if points[0] == points[-1]:
        raise ValueError("평면선형의 시점과 종점이 같습니다")
    return points, radii


@dataclass(frozen=True)
class _Leg:
    de: Fraction
    dn: Fraction
    length: float
    tangent: complex


def _leg(a, b, i):
    de, dn = b[0]-a[0], b[1]-a[1]
    length = hypot(de, dn)
    # 비정규화된 거리로 나누면 단위접선의 크기가 1을 벗어날 수 있다.
    if not float_info.min <= length <= float_info.max:
        raise ValueError(f"IP[{i}]와 IP[{i+1}]이 중복되거나 거리를 계산할 수 없습니다")
    return _Leg(de, dn, length, complex(de, dn)/length)


def _turn(a, b, radius, i):
    # 입력 소수값으로 먼저 일직선 여부를 판별한다. 길이가 다른 두 벡터도 같은 척도로 정규화한다.
    cross = a.de*b.dn - a.dn*b.de
    dot = a.de*b.de + a.dn*b.dn
    if not cross:
        if dot < 0:
            raise ValueError(f"IP[{i}]에서 180도 되돌아가는 선형입니다")
        if radius:
            raise ValueError(f"IP[{i}] 일직선에는 원곡선을 넣을 수 없습니다")
        return 0., 0.
    if not radius:
        raise ValueError(f"IP[{i}] 진행 방향이 바뀌는 지점에 곡선 반지름이 필요합니다")
    scale = max(abs(cross), abs(dot))
    x, y = float(dot/scale), float(cross/scale)
    angle = atan2(y, x)
    if not 0 < abs(angle) < pi:
        raise ValueError(f"IP[{i}] 교각을 0도 또는 180도와 구분할 수 없습니다")
    # T = R tan(교각/2). 직각일 때 T=R인 관계와 큰 교각의 정밀도를 유지한다.
    length = hypot(x, y)
    factor = abs(y)/(length+x) if x >= 0 else (length-x)/abs(y)
    tangent = radius*factor
    if not all(float_info.min <= v <= float_info.max for v in (tangent, radius*abs(angle))):
        raise ValueError(f"IP[{i}] 접선장 또는 원곡선 길이의 계산 범위를 벗어났습니다")
    return angle, tangent


def _build(ips, start):
    points, radii = _read(ips)
    legs = [_leg(a, b, i) for i, (a, b) in enumerate(pairwise(points))]
    parts, curves = [], []
    # 구간마다 반올림한 누가거리를 다음 계산에 다시 사용하지 않는다.
    station = Fraction(start)

    def begin(position, direction, radius=0.):
        s = float(station)
        if parts and (s <= parts[-1].station or position == parts[-1].origin):
            raise ValueError("선형 경계를 구분할 수 없습니다. 좌표와 누가거리의 정밀도를 확인하세요")
        if not isfinite(position.real) or not isfinite(position.imag):
            raise ValueError("선형 좌표의 계산 범위를 초과했습니다")
        parts.append(_Part(s, position, direction, radius))

    incoming = 0.
    origin = complex(*points[0])
    for i, leg in enumerate(legs, 1):
        ip = complex(*points[i])
        angle, outgoing = _turn(leg, legs[i], radii[i], i) if i < len(legs) else (0., 0.)
        straight = fsum((leg.length, -incoming, -outgoing))
        # 시·종점 또는 인접 원곡선끼리 바로 맞닿을 때 연산 반올림만 허용한다.
        tolerance = 8*ulp(leg.length) if incoming or outgoing else 0.
        if straight < -tolerance:
            raise ValueError(f"IP[{i-1}]와 IP[{i}] 사이 접선장이 겹치거나 구간 길이를 초과합니다")
        if straight > tolerance:
            begin(origin, leg.tangent)
            station += Fraction(straight)
            origin = ip - outgoing*leg.tangent
        if angle:
            radius = radii[i]
            arc = radius*abs(angle)
            begin(origin, leg.tangent, radius if angle > 0 else -radius)
            station += Fraction(arc)
            curves.append(Curve(i, "left" if angle > 0 else "right", radius, outgoing, arc,
                                parts[-1].station, float(station), degrees(abs(angle))))
            origin = ip + outgoing*legs[i].tangent
        incoming = outgoing
    begin(complex(*points[-1]), legs[-1].tangent)
    return Alignment(start, float(station), tuple(curves), tuple(parts))


def build_alignment(ips: Sequence[dict], start_sta_m: float = 0.) -> Alignment:
    """IP는 e_m, n_m과 꺾이는 내부 IP의 양수 radius_m을 입력한다. 완화곡선은 다루지 않는다."""
    try:
        start = float(number(start_sta_m, "시점 누가거리"))
        if start < 0:
            raise ValueError("시점 누가거리는 0 이상이어야 합니다")
        return _build(ips, start)
    except OverflowError as exc:
        raise ValueError("평면선형의 수치 계산 범위를 초과했습니다") from exc
