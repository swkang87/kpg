"""평면 들로네망에 제약 변을 삽입하고, 삼각형의 경사와 유효 범위를 판정한다."""
from collections import defaultdict, deque
from concurrent.futures import CancelledError
from dataclasses import dataclass
from math import fsum, isclose

import numpy as np
from scipy.spatial import ConvexHull, Delaunay, QhullError, cKDTree
import shapely

from .config import InputError


MAX_SEGMENTS = 10_000


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("삼각망 작업을 중단했습니다")


def _edge(a, b):
    return (a, b) if a < b else (b, a)


def _edges(face):
    a, b, c = face
    return ((_edge(a, b), c), (_edge(b, c), a), (_edge(c, a), b))


def _constraints(xyz, lines, tree, tol, cancel):
    """이미 선분 위에 있는 절점은 제약의 일부로 쓴다. 다른 높이를 임의로 덮어쓰지 않는다."""
    out = {}
    for line_id, line in enumerate(lines, 1):
        for part, (a, b) in enumerate(zip(line, line[1:]), 1):
            check(cancel)
            p, q = xyz[a], xyz[b]
            v = q[:2]-p[:2]
            length = np.linalg.norm(v)
            if length <= tol:
                raise InputError("길이가 0인 브레이크라인 변입니다")
            near = np.asarray(tree.query_ball_point((p[:2]+q[:2])/2, length/2+tol), dtype=int)
            diff = xyz[near, :2]-p[:2]
            t = (diff @ v)/(length**2)
            dist = np.abs(diff[:, 0]*v[1] - diff[:, 1]*v[0])/length
            inside = (near != a) & (near != b) & (dist <= tol) & (t > 0) & (t < 1)
            mid, t = near[inside], t[inside]
            if np.any(np.abs(xyz[mid, 2] - (p[2]+t*(q[2]-p[2]))) > 1e-7):
                raise InputError(f"{line_id}번 브레이크라인 위의 기존 절점과 지정한 표고가 다릅니다")
            chain = [a, *mid[np.argsort(t)].tolist(), b]
            for u, w in zip(chain, chain[1:]):
                key = _edge(u, w)
                if key in out:
                    raise InputError("중복되거나 겹친 브레이크라인 변이 있습니다")
                out[key] = (line_id, part, u, w)
                if len(out) > MAX_SEGMENTS:
                    raise InputError("분할 후 제약 변이 1만 개를 넘습니다")
    if out:
        keys = list(out)
        segments = shapely.linestrings(xyz[np.asarray(keys), :2])
        spatial = shapely.STRtree(segments)
        for i, segment in enumerate(segments):
            if i % 128 == 0:
                check(cancel)
            for j in spatial.query(segment, predicate="intersects"):
                if j > i and set(keys[i]).isdisjoint(keys[j]):
                    raise InputError("브레이크라인이 교차합니다. 같은 높이의 공통 절점을 명시하세요")
    return out


class _Topology:
    """교차 변을 순서대로 교환한다. 변마다 맞은편 절점 두 개까지 기록한다."""
    def __init__(self, xy, simplices, cancel):
        self.xy = xy.tolist()
        self.cancel = cancel
        self.faces = set()
        self.opposite = defaultdict(set)
        self.fan = [set() for _ in xy]
        self.locked = set()
        self.flips = 0
        self.steps = 0
        for i, face in enumerate(simplices.tolist()):
            if i % 4096 == 0:
                check(cancel)
            self._add(tuple(sorted(face)))

    def _add(self, face):
        if face in self.faces:
            raise InputError("중복 삼각형을 발견했습니다")
        self.faces.add(face)
        for edge, node in _edges(face):
            self.opposite[edge].add(node)
            self.fan[node].add(edge)

    def _remove(self, face):
        self.faces.remove(face)
        for edge, node in _edges(face):
            opposite = self.opposite[edge]
            opposite.remove(node)
            if not opposite:
                del self.opposite[edge]
            self.fan[node].remove(edge)

    def _side(self, a, b, c):
        x, y = self.xy[a]
        u, v = self.xy[b]
        s, t = self.xy[c]
        return (u-x)*(t-y) - (v-y)*(s-x)

    def _cross(self, ab, cd):
        a, b = ab
        c, d = cd
        if a in cd or b in cd:
            return False
        return self._side(a, b, c)*self._side(a, b, d) < 0 and self._side(c, d, a)*self._side(c, d, b) < 0

    def _tick(self):
        self.steps += 1
        if self.steps % 512 == 0:
            check(self.cancel)
        if self.steps > 4_000_000:
            raise InputError("제약선 복원 반복 한도를 넘었습니다. 선을 짧게 나누세요")

    def _trace(self, target):
        """시점에서 종점으로 통과한 삼각형을 따라 교차 변만 찾는다."""
        start, end = target
        edge = next((e for e in self.fan[start] if self._cross(e, target)), None)
        previous = start
        seen = set()
        while edge is not None and edge not in seen:
            self._tick()
            seen.add(edge)
            yield edge
            other = self.opposite[edge] - {previous}
            if len(other) != 1:
                break
            d = other.pop()
            if d == end:
                return
            a, b = edge
            if self._cross((a, d), target):
                edge, previous = _edge(a, d), b
            elif self._cross((b, d), target):
                edge, previous = _edge(b, d), a
            else:
                break
        raise InputError("제약선이 통과하는 삼각형을 식별할 수 없습니다. 가까운 절점을 확인하세요")

    def _flip(self, edge, new):
        a, b = edge
        c, d = new
        if new in self.opposite or edge in self.locked:
            raise InputError("기존 제약선 또는 인접 삼각형과 충돌합니다")
        self._remove(tuple(sorted((a, b, c))))
        self._remove(tuple(sorted((a, b, d))))
        self._add(tuple(sorted((c, d, a))))
        self._add(tuple(sorted((c, d, b))))
        self.flips += 1

    def insert(self, target):
        check(self.cancel)
        if target not in self.opposite:
            queue = deque(self._trace(target))
            # 비볼록 사변형에서의 교환은 주변 변이 바뀔 때까지 미룬다.
            stalled = 0
            while queue:
                self._tick()
                edge = queue.popleft()
                opposite = self.opposite.get(edge, ())
                if len(opposite) != 2 or edge in self.locked:
                    raise InputError("제약선을 만들 수 없습니다. 인접 삼각형과 다른 제약선을 확인하세요")
                new = tuple(sorted(opposite))
                if not self._cross(edge, new):
                    queue.append(edge)
                    stalled += 1
                    if stalled >= len(queue):
                        raise InputError("제약선 삽입 실패. 교차 변을 교환할 수 없습니다")
                    continue
                self._flip(edge, new)
                stalled = 0
                if self._cross(new, target):
                    queue.append(new)
        if target not in self.opposite:
            raise InputError("브레이크라인이 삼각망의 변으로 복원되지 않았습니다")
        self.locked.add(target)

    def _illegal(self, edge, new):
        # 맞은편 두 각의 합이 180도를 넘으면 반대 대각선을 쓴다.
        # 외접원 위에 네 점이 함께 놓인 경우에는 동률을 그대로 유지한다.
        a, b = edge
        x, y = self.xy[a]
        u, v = self.xy[b]
        cot = []
        for i in new:
            p, q = self.xy[i]
            dot = (x-p)*(u-p)+(y-q)*(v-q)
            cot.append(dot/abs(self._side(a, b, i)))
        return sum(cot) < -1e-12 * max(1., abs(cot[0]), abs(cot[1]))

    def improve(self):
        """제약 변을 고정하고 나머지 내부 변의 국소 들로네 조건을 회복한다."""
        queue = deque(self.opposite)
        while queue:
            self._tick()
            edge = queue.popleft()
            opposite = self.opposite.get(edge, ())
            if edge in self.locked or len(opposite) != 2:
                continue
            new = tuple(sorted(opposite))
            if self._cross(edge, new) and self._illegal(edge, new):
                self._flip(edge, new)
                queue.extend(_edge(a, c) for a in edge for c in new)


@dataclass
class Mesh:
    xyz: np.ndarray
    triangles: np.ndarray
    constraints: dict
    area: np.ndarray
    inclined: np.ndarray
    slope: np.ndarray
    longest: np.ndarray
    reasons: np.ndarray
    accepted: np.ndarray
    incidence: dict
    flips: int
    tolerance: float
    link: dict | None = None


def _holes(grid, vertices, cancel):
    """결측 중심과 한 칸의 일부라도 공유할 수 있는 삼각형을 보수적으로 제외한다."""
    masked = np.isnan(grid.z)
    if not masked.any():
        return np.zeros(len(vertices), dtype=bool)
    integral = np.zeros((grid.height+1, grid.width+1), dtype=np.int32)
    np.cumsum(masked, axis=0, dtype=np.int32, out=integral[1:, 1:])
    np.cumsum(integral, axis=1, dtype=np.int32, out=integral)
    check(cancel)
    c, r = grid.pixel((vertices[:, :, 0], vertices[:, :, 1]))
    left = np.floor(c.min(axis=1)).astype(int).clip(0, grid.width-1)
    top = np.floor(r.min(axis=1)).astype(int).clip(0, grid.height-1)
    right = np.ceil(c.max(axis=1)).astype(int).clip(1, grid.width)
    bottom = np.ceil(r.max(axis=1)).astype(int).clip(1, grid.height)
    count = integral[bottom, right]-integral[top, right]-integral[bottom, left]+integral[top, left]
    return count > 0


def triangulate(xyz, lines, max_edge, max_slope, grid=None, cancel=None):
    check(cancel)
    xy = xyz[:, :2]
    tol = max(1e-9, 16 * float(np.spacing(np.abs(xy).max())))
    tree = cKDTree(xy)
    if np.min(tree.query(xy, k=2)[0][:, 1]) <= tol:
        raise InputError("중복 또는 구별할 수 없이 가까운 평면 절점이 있습니다")
    constraints = _constraints(xyz, lines, tree, tol, cancel)
    local = xy-xy.min(axis=0)
    try:
        simplices = Delaunay(local).simplices
        hull_area = ConvexHull(local).volume
    except QhullError as exc:
        raise InputError("평면 측점이 일직선이거나 수치적으로 삼각망을 만들 수 없습니다") from exc
    check(cancel)
    if len(np.unique(simplices)) != len(xyz):
        raise InputError("들로네망에 모든 점이 포함되지 않았습니다. 측점 간격과 범위를 확인하세요")
    flips = 0
    if constraints:
        net = _Topology(local, simplices, cancel)
        for edge in constraints:
            net.insert(edge)
        if net.flips:
            net.improve()
        flips = net.flips
        if len(net.faces) != len(simplices) or any(len(nodes) > 2 for nodes in net.opposite.values()):
            raise InputError("삼각망의 접합 관계가 잘못되었습니다")
        simplices = np.asarray(sorted(net.faces), dtype=int)
        del net
    else:
        simplices = np.sort(simplices, axis=1)
        simplices = simplices[np.lexsort(simplices.T[::-1])]
    return evaluate(xyz, simplices, constraints, tol, hull_area, flips, max_edge, max_slope, grid, cancel)


def evaluate(xyz, simplices, constraints, tol, hull_area, flips, max_edge, max_slope, grid, cancel=None):
    """원본과 저장판이 같은 연결·기울기·결측 판정식을 쓴다. 재분할하지 않는다."""
    vertices = xyz[simplices]
    a = vertices[:, 1]-vertices[:, 0]
    b = vertices[:, 2]-vertices[:, 0]
    normal = np.cross(a, b)
    twice = np.abs(normal[:, 2])
    lengths = np.linalg.norm(np.stack([a, b, a-b])[:, :, :2], axis=2)
    longest = lengths.max(axis=0)
    if np.any(twice <= longest*tol):
        raise InputError("평면 높이가 수치 정밀도 이하인 삼각형이 있습니다. 가까운 절점과 직선을 확인하세요")
    if not isclose(fsum(twice)/2, hull_area, rel_tol=1e-10):
        raise InputError("삼각망의 수평 면적이 전체 볼록 껍질과 다릅니다")
    reverse = normal[:, 2] < 0
    simplices[reverse, 1:] = simplices[reverse, 1:][:, ::-1]
    inclined = np.linalg.norm(normal, axis=1)/2
    slope = np.rad2deg(np.arctan2(np.hypot(normal[:, 0], normal[:, 1]), twice))
    # 큰 투영 좌표끼리 뺄 때 생기는 몇 ULP 때문에 한계에 정확히 놓인 변이 빠지지 않게 한다.
    reasons = (longest > max_edge+tol).astype(int) + 2*(slope > max_slope+1e-10)
    if grid is not None:
        reasons += 4*_holes(grid, vertices, cancel)
    accepted = reasons == 0
    if not accepted.any():
        raise InputError("모든 삼각형이 제외됐습니다. 변 길이, 경사각과 결측 범위를 확인하세요")
    incidence = dict.fromkeys(constraints, 0)
    if constraints:
        for i, face in enumerate(simplices[accepted].tolist()):
            if i % 4096 == 0:
                check(cancel)
            for edge, _ in _edges(face):
                if edge in constraints:
                    incidence[edge] += 1
        for edge, count in incidence.items():
            if count not in (1, 2):
                line, part, _, _ = constraints[edge]
                raise InputError(f"{line}번 브레이크라인 {part}구간과 접한 유효한 면이 없습니다. "
                                 "변 길이, 경사각과 결측을 확인하세요")
    return Mesh(xyz, simplices, constraints, twice/2, inclined, slope, longest,
                reasons, accepted, incidence, flips, tol)
