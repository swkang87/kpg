"""모형 공간의 도면 XY 한 단위를 1 m로 읽고, 원호를 현으로 잘게 나누지 않는다."""
from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import atan, cos, degrees, floor, isfinite, pi, radians, sin, tan, ulp
from pathlib import Path

import ezdxf

from designcore.alignment import Alignment, Curve, Position, _Part
from designcore.geometry import number


_JOIN = 1e-6  # m, 같은 끝점을 DXF의 각도와 좌표로 각각 저장할 때의 수치 차이
_LIMIT = 100_000


@dataclass(frozen=True)
class DxfCurve(Curve):
    """ip_index는 진행 순 원호 번호(1부터). 반원 이상은 일반 IP 접선장을 쓰지 않는다."""
    tangent_length_m: float | None


@dataclass(frozen=True)
class DxfAlignment(Alignment):
    corner_stations: tuple[float, ...]
    _bisectors: tuple[complex, ...]

    def at(self, station_m: float) -> Position:
        """꺾인 위치에서만 두 진행 방향의 단위벡터를 이등분한다."""
        p = super().at(station_m)
        i = bisect_left(self.corner_stations, station_m)
        if i == len(self.corner_stations) or self.corner_stations[i] != station_m:
            return p
        t = self._bisectors[i]
        return Position(p.station_m, p.e_m, p.n_m, t.real, t.imag, t.imag, -t.real)


@dataclass(frozen=True)
class _Segment:
    a: complex
    b: complex
    angle: float = 0.
    radius: float = 0.

    def reversed(self):
        return _Segment(self.b, self.a, -self.angle, self.radius)


def _xy(p):
    # 좌표가 너무 크면 같은 장소인지 접합 허용차로 판단할 수 없다.
    if not all(ulp(x) <= _JOIN for x in (p.real, p.imag)):
        raise ValueError("중심선 XY 좌표가 유한하지 않거나 좌표 정밀도 한계를 넘습니다")
    return p


def _segments(entity):
    kind, d = entity.dxftype(), entity.dxf
    if kind == "LINE":
        yield _Segment(complex(d.start.x, d.start.y), complex(d.end.x, d.end.y))
        return
    if kind not in ("ARC", "LWPOLYLINE"):
        raise ValueError("모형 공간에 LINE, 열린 LWPOLYLINE, ARC만 남기세요. 블록은 분해하세요")
    # 수평 OCS에서 -Z이면 X축이 반대이고 원호 회전 방향도 뒤집힌다.
    normal = d.extrusion
    if normal.x or normal.y or not isfinite(normal.z) or not normal.z:
        raise ValueError("기울어진 원호나 폴리선은 XY 평면에 투영해 입력하세요")
    sign = 1 if normal.z > 0 else -1
    if kind == "ARC":
        if not (isfinite(d.radius) and d.radius > 0 and isfinite(d.start_angle) and isfinite(d.end_angle)):
            raise ValueError("ARC 반지름과 각도를 확인하세요")
        angle = radians((d.end_angle - d.start_angle) % 360)
        if not 0 < angle < 2*pi:
            raise ValueError("길이가 0인 호와 닫힌 원은 사용할 수 없습니다")
        a, b = entity.start_point, entity.end_point
        yield _Segment(complex(a.x, a.y), complex(b.x, b.y), sign*angle, d.radius)
        return
    if entity.closed or len(entity) < 2:
        raise ValueError("닫힌 폴리선 또는 꼭짓점이 부족한 폴리선입니다")
    for (x, y, _, _, bulge), (u, v, *_) in pairwise(entity):
        a, b = complex(sign*x, y), complex(sign*u, v)
        if not bulge:
            yield _Segment(a, b)
            continue
        angle = sign * 4 * atan(bulge)
        if not 0 < abs(angle) < 2*pi:
            raise ValueError("원호의 bulge 값을 확인하세요")
        radius = abs(b-a) / (2 * sin(abs(angle)/2))
        yield _Segment(a, b, angle, radius)


def _read(path, layer):
    if path.suffix.casefold() != ".dxf" or path.is_symlink() or not path.is_file():
        raise ValueError("중심선은 일반 DXF 파일을 지정하세요")
    try:
        doc = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError, ValueError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError("중심선 DXF를 읽을 수 없습니다. 파일 형식과 손상 여부를 확인하세요") from exc
    return _collect(doc.modelspace(), layer)


def _collect(entities, layer):
    edges = []
    anchor = None
    for entity in entities:
        if entity.dxf.layer.casefold() != layer.casefold():
            continue
        if entity.dxftype() in ("TEXT", "MTEXT", "POINT"):
            continue
        if anchor is None and entity.dxftype() != "ARC":
            anchor = len(edges)
        try:
            for seg in _segments(entity):
                if len(edges) >= _LIMIT:
                    raise ValueError(f"중심선은 {_LIMIT:,}구간 이하로 입력하세요")
                if abs(_xy(seg.a)-_xy(seg.b)) <= _JOIN:
                    raise ValueError("중복된 꼭짓점 또는 너무 짧은 구간입니다")
                edges.append(seg)
        except ValueError as exc:
            raise ValueError(f"DXF {entity.dxftype()} 핸들 {entity.dxf.handle}에서 {exc}") from exc
    if not edges:
        raise ValueError("선택한 레이어의 모형 공간에 중심선이 없습니다. 블록 안의 선은 분해하세요")
    return edges, anchor or 0


def _ordered(edges, anchor, reverse):
    # 구간 i의 시점·종점을 각각 2*i, 2*i+1로 표시한다. 조각 순서와 무관하게 양 끝을 찾는다.
    grid = defaultdict(list)
    links = {}
    for i, edge in enumerate(edges):
        for side, p in enumerate((edge.a, edge.b)):
            end = 2*i + side
            gx, gy = floor(p.real/_JOIN), floor(p.imag/_JOIN)
            for x in range(gx-1, gx+2):
                for y in range(gy-1, gy+2):
                    for other, q in grid.get((x, y), ()):
                        if abs(p-q) <= _JOIN:
                            if other in links or end in links:
                                raise ValueError("중심선에 갈림길 또는 여러 끝점이 겹치는 곳이 있습니다")
                            links[end], links[other] = other, end
            grid[gx, gy].append((end, p))
    free = [end for end in range(2*len(edges)) if end not in links]
    if not free:
        raise ValueError("중심선은 닫힌 고리가 아닌 열린 선이어야 합니다")
    if len(free) != 2:
        raise ValueError("중심선이 끊겨 있습니다. 한 줄로 연결된 선만 지정하세요")
    chain = []
    end = free[0]
    while end is not None:
        chain.append(end)
        end = links.get(end ^ 1)
    if len(chain) != len(edges):
        raise ValueError("중심선에 분리된 닫힌 고리가 있습니다")
    if (2*anchor not in chain) != reverse:
        chain = [end ^ 1 for end in reversed(chain)]
    return (edges[end//2].reversed() if end % 2 else edges[end//2] for end in chain)


def _build(segments, start):
    parts, curves, corners, directions = [], [], [], []
    station = Fraction(start)
    incoming = None
    for seg in segments:
        chord = seg.b-seg.a
        length = seg.radius*abs(seg.angle) if seg.angle else abs(chord)
        if not isfinite(length) or length <= 0:
            raise ValueError("중심선 길이를 계산할 수 없습니다")
        # 현의 진행 방향에서 중심각 절반씩을 빼고 더하면 양 끝의 접선이 된다.
        half = seg.angle / 2
        rot = complex(cos(half), sin(half))
        tangent = chord/abs(chord) * rot.conjugate()
        s = float(station)
        if incoming is not None and abs(incoming-tangent) > 1e-9:
            direction = incoming + tangent
            if abs(direction) < 1e-6:
                raise ValueError(f"{s:g} m에서 중심선이 180도로 되돌아갑니다")
            corners.append(s)
            directions.append(direction / abs(direction))
        incoming = chord/abs(chord) * rot
        station += Fraction(length)
        end = float(station)
        if end <= s or ulp(end) > _JOIN:
            raise ValueError("누가거리에서 중심선의 경계를 구분할 수 없습니다")
        if seg.angle:
            arc = abs(seg.angle)
            t = seg.radius*tan(arc/2) if arc < pi else None
            curves.append(DxfCurve(len(curves)+1, "left" if half > 0 else "right",
                                   seg.radius, t, length, s, end, degrees(arc)))
        parts.append(_Part(s, seg.a, tangent, seg.radius if half > 0 else -seg.radius))
    parts.append(_Part(end, seg.b, incoming))
    return DxfAlignment(start, end, tuple(curves), tuple(parts), tuple(corners), tuple(directions))


def load_alignment(path: Path, layer: str, start_sta_m: float, reverse: bool = False) -> DxfAlignment:
    """모형 XY에서 읽는다. 첫 LINE/폴리선의 방향, 호만 있으면 첫 ARC의 방향을 따른다."""
    if not isinstance(layer, str) or not layer.strip():
        raise ValueError("중심선 레이어 이름을 입력하세요")
    if type(reverse) is not bool:
        raise ValueError("중심선 역방향 여부를 참 또는 거짓으로 지정하세요")
    try:
        start = float(number(start_sta_m, "시점 누가거리"))
        if start < 0:
            raise ValueError("시점 누가거리는 0 이상이어야 합니다")
        edges, anchor = _read(Path(path), layer)
        return _build(_ordered(edges, anchor, reverse), start)
    except OverflowError as exc:
        raise ValueError("DXF 중심선 수치 범위를 초과했습니다") from exc
