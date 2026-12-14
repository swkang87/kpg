"""유효한 TIN 면과 측점의 횡단선이 만나는 구간을 지반선으로 변환한다."""
from collections import OrderedDict
from threading import Lock
from math import hypot, isclose, isfinite, ulp
from numbers import Real

import numpy as np
import shapely

from designcore.alignment import Position
from designcore.model import Point
from .tin_mesh import Mesh


def _chord(vertices):
    """횡거리, 측선까지 부호 거리, 표고로 나타낸 삼각형을 거리 0에서 자른다."""
    hits = []
    for i, a in enumerate(vertices):
        b = vertices[i - 1]
        if a[1] == 0:
            # 측선 위 꼭짓점은 한 번만 추가한다. 변 전체가 일치하면 양 끝이 남는다.
            hits.append((a[0], a[2]))
        elif a[1] < 0 < b[1] or b[1] < 0 < a[1]:
            # 양쪽 면에서 같은 순서로, 측선에 가까운 쪽부터 보간한다.
            if (abs(a[1]), a[1]) > (abs(b[1]), b[1]):
                a, b = b, a
            t = -a[1] / (b[1] - a[1])
            hits.append((a[0] + t*(b[0]-a[0]), a[2] + t*(b[2]-a[2])))
    if len(hits) > 2:
        raise ValueError("삼각형과 횡단선의 위치를 구분할 수 없습니다")
    if len(hits) == 2:
        return min(hits), max(hits)


def _height(a, b, x):
    if x <= a[0]:
        return a[1]
    if x >= b[0]:
        return b[1]
    return a[1] + (x-a[0])/(b[0]-a[0]) * (b[1]-a[1])


def _profile(chords, left, right, tol):
    """공유변을 한 번만 쓰고, 중간의 결측 구간은 길이에 관계없이 거부한다."""
    points = []
    for a, b in sorted(chords):
        if b[0] <= left or a[0] >= right:
            continue
        if not points:
            if a[0] > left + tol:
                return ()
            points.append((left, _height(a, b, left)))
        elif a[0] > points[-1][0]:
            return ()
        if b[0] <= points[-1][0]:
            continue
        if b[0] >= right - tol:
            points.append((right, _height(a, b, right)))
            break
        points.append(b)
    else:
        return ()

    # 양 끝과 중심에서만 계산 반올림을 흡수한다. 다른 모든 변 교점은 유지한다.
    if points[1][0] <= left + tol:
        points.pop(1)
    i = min(range(len(points)), key=lambda i: abs(points[i][0]))
    if abs(points[i][0]) <= tol:
        points[i] = (0., points[i][1])
    else:
        j = next(i for i, p in enumerate(points) if p[0] > 0)
        points.insert(j, (0., _height(points[j-1], points[j], 0.)))
    return tuple(Point(x, z, "__tin__", 0, i) for i, (x, z) in enumerate(points, 1))


class Terrain:
    """생성 시점의 유효면만 색인한다. 제외된 면이나 외곽을 가로질러 보간하지 않는다."""

    _max_points = 150_000
    _max_sections = 8_192

    def __init__(self, mesh: Mesh):
        self.mesh = mesh
        self._xyz = np.array(mesh.xyz, dtype=float, copy=True)
        self._triangles = mesh.triangles[mesh.accepted]
        # STRtree.query는 외접 사각형만 본다. 세 꼭짓점을 연결한 선의
        # 외접 범위는 삼각형과 같다. 전 면의 XY 복제본은 한꺼번에 만들지 않는다.
        shapes = np.empty(len(self._triangles), dtype=object)
        for i in range(0, len(shapes), 65536):
            batch = slice(i, i+65536)
            shapes[batch] = shapely.linestrings(self._xyz[self._triangles[batch], :2])
        self._tree = shapely.STRtree(shapes)
        self._profiles = OrderedDict()
        self._point_count = 0
        self._lock = Lock()

    def section(self, position: Position, left_m: float, right_m: float) -> tuple[Point, ...]:
        """좌우 폭은 양수다. 요청한 폭을 유효면이 모두 덮지 않으면 빈 튜플을 돌려준다."""
        for width in (left_m, right_m):
            if not isinstance(width, Real) or isinstance(width, bool) or not isfinite(width) or width <= 0:
                raise ValueError("좌우 횡단 폭은 유한한 양수여야 합니다")
        left, right = -float(left_m), float(right_m)
        e, n = position.e_m, position.n_m
        u, v = position.right_e, position.right_n
        if not isfinite(e) or not isfinite(n) or not isclose(hypot(u, v), 1., rel_tol=1e-12):
            raise ValueError("측점의 평면 좌표와 우측 단위벡터를 확인하세요")

        # 같은 지형에서 계획고만 바꿀 때 원지반 절단을 반복하지 않는다.
        # 표기 측점이나 근삿값을 키로 쓰면 인접 단차·측선이 섞일 수 있다.
        key = (e, n, u, v, left, right)
        with self._lock:
            if key in self._profiles:
                self._profiles.move_to_end(key)
                return self._profiles[key]
        points = self._cut(*key)
        if len(points) <= self._max_points:
            with self._lock:
                if key not in self._profiles:
                    self._profiles[key] = points
                    self._point_count += len(points)
                    while len(self._profiles) > self._max_sections or self._point_count > self._max_points:
                        self._point_count -= len(self._profiles.popitem(last=False)[1])
        return points

    def _cut(self, e, n, u, v, left, right):
        chords, tol = self.chords(e, n, u, v, left, right)
        return _profile((pair for _, pair in chords if pair), left, right, tol)

    def chords(self, e, n, u, v, left, right):
        """검토용으로 유효면의 순번도 돌려준다. 표고와 교점 계산은 동일하다."""
        # 세계 좌표에서 측점 원점으로 평행이동한 후 회전한다. 좌표와 폭의
        # 표현 정밀도를 기준으로 계산 오차만 허용하고 지형 허용오차는 쓰지 않는다.
        tol = 4 * max(map(ulp, (e, n, left, right)))
        if tol >= min(-left, right):
            raise ValueError("측점 좌표의 정밀도에 비해 횡단 폭이 너무 작습니다")
        # 사선 하나의 외접 사각형은 대각선일 때 망 전체를 덮을 수 있다.
        # 조회 사각형만 여러 개로 나눈다. 구간 안에서는 모든 면을 직접 자른다.
        parts = 32 if u and v and len(self._triangles) > 1000 else 1
        xy = np.array([e, n]) + np.linspace(left, right, parts+1)[:, None]*[u, v]
        low = np.minimum(xy[:-1], xy[1:]) - tol
        high = np.maximum(xy[:-1], xy[1:]) + tol
        bounds = shapely.box(*low.T, *high.T)
        indices = np.unique(self._tree.query(bounds)[1])
        faces = self._triangles[indices]
        if len(faces) == 0:
            return (), tol

        # 같은 절점의 투영값은 인접한 모든 삼각형에서 재사용한다.
        nodes, inverse = np.unique(faces, return_inverse=True)
        x, y, z = self._xyz[nodes].T
        x, y = x-e, y-n
        offset = x*u + y*v
        distance = y*u - x*v
        distance[np.abs(distance) <= tol] = 0.
        triangles = np.column_stack((offset, distance, z))[inverse.reshape(-1, 3)]
        d = triangles[:, :, 1]
        crossing = (d.min(axis=1) <= 0) & (d.max(axis=1) >= 0)
        return ((i, _chord(face)) for i, face in zip(indices[crossing], triangles[crossing].tolist())), tol
