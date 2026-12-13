"""DXF 포장 경계와 횡단 측선의 평면 교점에서 편측 폭을 읽는다."""
from itertools import pairwise
from math import copysign, hypot, isfinite, sqrt, tan, ulp
from pathlib import Path

import ezdxf
import numpy as np
import shapely

from designcore.alignment import Position
from .design_dxf import _segments
from .design_lines import _positive


def _edges(entity):
    """모형 XY의 두 끝점과 부호 있는 bulge를 낸다. 폴리선의 닫는 변도 포함한다."""
    kind = entity.dxftype()
    if kind in ("LINE", "ARC"):
        if kind == "LINE" and not (entity.dxf.hasattr("start") and entity.dxf.hasattr("end")):
            raise ValueError("선의 시작점 또는 끝점이 없습니다")
        for segment in _segments(entity):
            yield segment.a, segment.b, tan(segment.angle/4)
        return
    if kind == "LWPOLYLINE":
        vertices = entity.get_points("xyb")
    elif kind == "POLYLINE" and (entity.is_2d_polyline or entity.is_3d_polyline):
        if entity.dxf.flags & 6:
            raise ValueError("곡선 맞춤 폴리선은 선분과 원호로 변환하세요")
        vertices = [(v.dxf.location.x, v.dxf.location.y, v.dxf.bulge) for v in entity.vertices]
        if entity.is_3d_polyline and any(b for _, _, b in vertices):
            raise ValueError("3D 폴리선의 원호를 해석할 수 없습니다")
    else:
        raise ValueError("포장 경계는 LINE, ARC, LWPOLYLINE, 2D 또는 3D POLYLINE을 사용하세요")
    if len(vertices) < 2:
        raise ValueError("포장 경계의 정점이 부족합니다")
    sign = 1
    if kind == "LWPOLYLINE" or entity.is_2d_polyline:
        normal = entity.dxf.extrusion
        if normal.x or normal.y or not isfinite(normal.z) or not normal.z:
            raise ValueError("기울어진 폴리선은 XY 평면으로 변환하세요")
        sign = 1 if normal.z > 0 else -1
    if entity.is_closed and vertices[-1][:2] != vertices[0][:2]:
        vertices.append(vertices[0])
    for (x, y, bulge), (u, v, _) in pairwise(vertices):
        yield complex(sign*x, y), complex(sign*u, v), sign*float(bulge)


def _read(path, layer, handles=None):
    if path.suffix.casefold() != ".dxf" or path.is_symlink() or not path.is_file():
        raise ValueError("포장 경계는 일반 DXF 파일을 지정하세요")
    try:
        doc = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFError, ValueError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError(f"포장 경계 DXF를 읽을 수 없습니다 ({path.name})") from exc
    edges, bounds, owners = [], [], []
    for entity in doc.modelspace():
        if entity.dxf.layer.casefold() != layer.casefold() or entity.dxftype() in ("TEXT", "MTEXT", "POINT"):
            continue
        if handles is not None and entity.dxf.handle not in handles:
            continue
        try:
            for a, b, bulge in _edges(entity):
                if len(edges) >= 100_000:
                    raise ValueError("포장 경계는 10만 구간 이하로 입력하세요")
                # 원호는 현에서 최대 처짐만큼 넓혀 색인한다. 교점은 원호 자체에서 구한다.
                sag = abs(b-a)*abs(bulge)/2
                if not all(ulp(x) <= 1e-6 for x in (a.real, a.imag, b.real, b.imag, sag)):
                    raise ValueError("포장 경계 좌표와 원호의 수치 범위를 확인하세요")
                if a == b:
                    raise ValueError("포장 경계의 평면 길이가 0입니다")
                bounds.append((min(a.real, b.real)-sag, min(a.imag, b.imag)-sag,
                               max(a.real, b.real)+sag, max(a.imag, b.imag)+sag))
                edges.append((a, b, bulge))
                owners.append(entity.dxf.handle)
        except (ValueError, ArithmeticError, ezdxf.DXFError) as exc:
            raise ValueError(f"포장 경계 {entity}에서 {exc}") from exc
    if not edges:
        raise ValueError(f"모형 공간의 '{layer}' 레이어에 포장 경계가 없습니다")
    if handles is not None and set(owners) != set(handles):
        raise ValueError("선택한 포장 경계 핸들과 원도 레이어가 다릅니다")
    return edges, shapely.STRtree(shapely.box(*np.asarray(bounds).T)), owners


def _crossings(a, b, bulge, limit, tol):
    """우측 횡거리가 x인 국소 좌표에서 y=0과 만나는 위치와 끝점의 진출 방향을 구한다."""
    if abs(a.imag) <= tol:
        a = complex(a.real, 0.)
    if abs(b.imag) <= tol:
        b = complex(b.real, 0.)
    d = b-a
    if not bulge:
        if a.imag == b.imag == 0 and min(a.real, b.real) <= limit and max(a.real, b.real) >= -limit:
            raise ValueError("횡단 측선과 포장 경계가 공선으로 겹칩니다")
        if a.imag*b.imag > 0 or not d.imag:
            return
        if abs(b.imag) < abs(a.imag):
            a, b = b, a
        x = a.real + a.imag/(a.imag-b.imag)*(b.real-a.real)
        if abs(x) <= limit:
            yield x, b.imag if not a.imag else 0.
        return

    # 큰 반지름의 중심을 역산하지 않는다. 현의 양 끝과 점 (x, 0)이 만드는
    # 내적과 외적에 중심각 절반의 사인 s와 코사인 c를 곱하면 원 방정식이 된다.
    half = complex(1., bulge)/complex(1., -bulge)
    s, c = half.imag, half.real
    cross = a.imag*b.real - a.real*b.imag
    linear = c*d.imag - s*(a.real+b.real)
    constant = s*(a.real*b.real+a.imag*b.imag) + c*cross
    disc = linear**2 - 4*s*constant
    uncertainty = 4*abs(s)*abs(d)*tol + 16*ulp(linear**2)
    if disc < -uncertainty:
        return
    tangent = disc <= uncertainty
    if tangent:
        roots = [-linear/(2*s)]
    elif not a.imag or not b.imag:
        # 측선 위의 공유 끝점을 다시 풀어 반올림 차이로 다른 교점이 되지 않게 한다.
        endpoint = a.real if not a.imag else b.real
        roots = [endpoint, -linear/s - endpoint]
    else:
        # 근의 공식에서 크기가 비슷한 두 수의 뺄셈을 피한다.
        q = -.5*(linear + copysign(sqrt(disc), linear))
        roots = [q/s, constant/q]
    for x in roots:
        if abs(x) > limit:
            continue
        # 두 원 교점 중 지정한 호와 같은 현 쪽에 있는 것만 사용한다.
        if copysign(1., bulge)*(d.imag*x+cross) < -abs(d)*tol:
            continue
        if tangent:
            raise ValueError("횡단 측선이 포장 경계 원호에 접합니다")
        if not a.imag and abs(x-a.real) <= tol:
            yield a.real, 2*s*a.real + linear
        elif not b.imag and abs(x-b.real) <= tol:
            yield b.real, -(2*s*b.real + linear)
        else:
            yield x, 0.


def _width(hits, side, tol):
    if not hits:
        raise ValueError(f"{side} 포장 경계 교점이 최대 폭 안에 없습니다")
    if len(hits) == 1:
        return hits[0][0]
    # 두 조각이 끝점을 공유하고 측선의 서로 다른 쪽으로 나갈 때만 한 교점이다.
    if len(hits) == 2:
        (x, u), (y, v) = hits
        if abs(x-y) <= tol and u*v < 0:
            return (x+y)/2
    raise ValueError(f"{side} 포장 경계가 여러 번 만나거나 중복 또는 접촉해 폭이 불명확합니다")


class WidthBoundary:
    """DXF 모형 공간의 포장 끝선에서 좌측과 우측의 양수 폭(m)을 구한다."""

    def __init__(self, path: Path, layer: str, max_width_m: float, *, handles=None):
        if not isinstance(layer, str) or not layer.strip():
            raise ValueError("포장 경계 레이어를 지정하세요")
        self.max_width_m = _positive(max_width_m, "포장 경계 최대 편측 폭")
        self._edges, self._tree, self._owners = _read(Path(path), layer, handles)

    def widths(self, position: Position) -> tuple[float, float]:
        try:
            return self._measure(position)
        except ValueError as exc:
            station = str(position.station_m).removesuffix(".0")
            raise ValueError(f"측점 {station} m에서 {exc}") from exc

    @property
    def edges(self):
        return iter(self._edges)

    def observe(self, position):
        owners = set()
        left, right = self._measure(position, owners)
        return left, right, sorted(owners)

    def _measure(self, p, owners=None):
        origin = complex(p.e_m, p.n_m)
        normal = complex(p.right_e, p.right_n)
        if (not all(map(isfinite, (p.station_m, p.e_m, p.n_m, p.tangent_e, p.tangent_n, p.right_e, p.right_n)))
                or abs(hypot(p.right_e, p.right_n)-1) > 1e-12
                or abs(complex(p.tangent_e, p.tangent_n)-1j*normal) > 1e-12):
            raise ValueError("측점 좌표와 접선, 우측 단위법선을 확인하세요")
        span = self.max_width_m
        tol = 8*max(map(ulp, (p.e_m, p.n_m, span)))
        if tol >= span or not isfinite(span+tol):
            raise ValueError("좌표 정밀도와 포장 경계 최대 편측 폭을 확인하세요")
        delta = span*normal
        e, n = abs(delta.real)+tol, abs(delta.imag)+tol
        bounds = shapely.box(p.e_m-e, p.n_m-n, p.e_m+e, p.n_m+n)
        left, right = [], []
        for i in self._tree.query(bounds):
            a, b, bulge = self._edges[i]
            a, b = (a-origin)*normal.conjugate(), (b-origin)*normal.conjugate()
            for x, direction in _crossings(a, b, bulge, span+tol, tol):
                if abs(x) <= tol:
                    raise ValueError("포장 경계가 측점 중심을 지납니다")
                if owners is not None:
                    owners.add(self._owners[i])
                side = left if x < 0 else right
                side.append((min(abs(x), span), direction))
        return _width(left, "좌측", tol), _width(right, "우측", tol)
