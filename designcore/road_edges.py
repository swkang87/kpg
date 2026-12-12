"""표준 횡단 저면 끝에서 바깥쪽으로 구조물 토공선과 지반에 닿는 사면을 잇는다."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from itertools import pairwise
from operator import itemgetter

from .geometry import _line, number
from .model import Point
from .road import _out, _read


@dataclass(frozen=True)
class Slope:
    cut_hv: float
    fill_hv: float
    max_width_m: float


@dataclass(frozen=True)
class Side:
    path: tuple[tuple[float, float], ...]
    slope: Slope | None


def _side(raw, name):
    if not isinstance(raw, dict) or not raw.keys() <= {"path", "slope"}:
        raise ValueError(f"{name} 토공선에는 path와 slope만 지정할 수 있습니다")
    path = raw.get("path", [])
    if not isinstance(path, (list, tuple)):
        raise ValueError(f"{name} path는 [바깥쪽 거리, 상대 표고]의 목록이어야 합니다")
    points = [(0., 0.)]
    for i, row in enumerate(path, 1):
        label = f"{name} path {i}번째 점"
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            raise ValueError(f"{label}의 바깥쪽 거리와 상대 표고를 확인하세요")
        x = _out(_read(row[0], label + " 거리"))
        z = _out(_read(row[1], label + " 표고"))
        if x < points[-1][0]:
            raise ValueError(f"{label}은 시작점에서 바깥쪽으로만 진행해야 합니다")
        if (x, z) == points[-1]:
            raise ValueError(f"{label}이 직전 점과 중복됩니다. 시작점 [0, 0]은 생략하세요")
        if len(points) >= 2 and x == points[-2][0]:
            raise ValueError(f"{label} 수직 단차에 같은 거리의 점은 둘까지만 허용합니다")
        points.append((x, z))
    slope = None
    if "slope" in raw:
        value = raw["slope"]
        fields = ("cut_hv", "fill_hv", "max_width_m")
        if not isinstance(value, dict) or value.keys() != set(fields):
            raise ValueError(f"{name} 사면에 cut_hv, fill_hv, max_width_m을 모두 지정하세요")
        values = [_out(_read(value[k], f"{name} 사면 {k}")) for k in fields]
        if min(values) <= 0:
            raise ValueError(f"{name} 사면의 절토비, 성토비와 최대 폭은 양수여야 합니다")
        slope = Slope(*values)
    return Side(tuple(points[1:]), slope)


def _coords(points, name):
    try:
        _line(points, name)
    except OverflowError as exc:
        raise ValueError(f"{name}의 수치 범위를 초과했습니다") from exc
    return [(number(p.offset_m, name), number(p.elevation_m, name)) for p in points]


def _points(coords, source):
    # 원본 정점의 출처는 남기고, 자른 점과 새 교점에는 원본 행을 부여하지 않는다.
    originals = {(p.offset_m, p.elevation_m): p for p in source}
    numbered = any(p.point_seq for p in source)
    points = []
    for i, (x, z) in enumerate(coords):
        offset, height = _out(x), _out(z)
        if i and offset == points[-1].offset_m:
            if x != coords[i-1][0] or height == points[-1].elevation_m:
                raise ValueError("횡단 정점을 구분할 수 없습니다. 거리와 표고의 정밀도를 확인하세요")
        p = originals.get((offset, height))
        points.append(Point(offset, height, p.source_id if p else "", p.source_row if p else 0,
                            i+1 if numbered else 0))
    return tuple(points)


def _interpolate(a, b, x):
    return x, a[1] + (x-a[0]) * (b[1]-a[1]) / (b[0]-a[0])


def _clip(points, low, high):
    """양 경계에서만 보간하고 수직벽 두 점은 입력 순서대로 보존한다."""
    i = bisect_left(points, low, key=itemgetter(0))
    j = bisect_right(points, high, key=itemgetter(0))
    clipped = points[i:j]
    if points[i][0] > low:
        clipped.insert(0, _interpolate(points[i-1], points[i], low))
    if points[j-1][0] < high and high > low:
        clipped.append(_interpolate(points[j-1], points[j], high))
    return clipped


def _limit(x, sign, slope):
    if slope is None:
        return x
    limit = x + sign * number(slope.max_width_m, "사면 최대 폭")
    if _out(limit) == _out(x):
        raise ValueError("사면 최대 폭이 너무 작아 끝점을 구분할 수 없습니다")
    return number(_out(limit), "사면 끝 횡거리")


def _first_hit(ground, tip, sign, slope):
    x, z = tip
    limit = _limit(x, sign, slope)
    if sign < 0:
        terrain = _clip(ground, max(limit, ground[0][0]), x)[::-1]
    else:
        terrain = _clip(ground, x, min(limit, ground[-1][0]))
    diff = terrain[0][1] - z
    if not diff:
        return tip
    grade = sign / number(slope.cut_hv if diff > 0 else -slope.fill_hv, "사면 경사비")
    # 정점에서의 지반고 - 사면고는 각 선분에서 선형이다. 수직 구간도 같은 식으로 처리한다.
    for a, b in pairwise(terrain):
        end = b[1] - z - grade * (b[0]-x)
        if diff * end <= 0:
            hit = a[0] + (b[0]-a[0]) * diff / (diff-end)
            # 교점이 벽과 같은 표현 횡거리로 반올림되면 벽을 자를 때도 그 거리를 쓴다.
            # 반올림 전 좌표로 자르면 수직벽에 세 번째 점이 생길 수 있다.
            offset = number(_out(hit), "사면 교점 횡거리")
            if offset == x and hit != x:
                raise ValueError("사면의 시점과 교점 횡거리를 구분할 수 없습니다")
            height = number(_out(z + grade * (hit-x)), "사면 교점 표고")
            return offset, height
        diff = end
    return None


@dataclass(frozen=True)
class Edges:
    left: Side
    right: Side

    def _fixed(self, base):
        design = _coords(base, "기본 토공선")
        if not design or not design[0][0] < 0 < design[-1][0]:
            raise ValueError("기본 토공선에는 중심 좌우의 양수 폭이 필요합니다")
        for sign, side in ((-1, self.left), (1, self.right)):
            x, z = design[0 if sign < 0 else -1]
            if side.path and side.path[0][0] == 0 and design[1 if sign < 0 else -2][0] == x:
                raise ValueError("기본 토공선 끝과 구조물에 수직 단차를 연속해서 지정할 수 없습니다")
            path = [(x + sign * number(dx, "거리"), z + number(dz, "표고")) for dx, dz in side.path]
            for a, b in pairwise([(x, z), *path]):
                if any(u != v and _out(u) == _out(v) for u, v in zip(a, b)):
                    raise ValueError("구조물의 횡거리 또는 표고를 구분할 수 없습니다")
            path = [(number(_out(u), "횡거리"), number(_out(v), "표고")) for u, v in path]
            if sign < 0:
                design[:0] = reversed(path)
            else:
                design.extend(path)
        return design

    def bounds(self, base_design: tuple[Point, ...], *, with_slopes=True) -> tuple[float, float]:
        """지형 요청 좌우 반폭(m). with_slopes=False면 고정 구조물까지만 포함한다."""
        if type(with_slopes) is not bool:
            raise ValueError("최대 사면 폭 포함 여부는 참 또는 거짓이어야 합니다")
        design = self._fixed(base_design)
        if not with_slopes:
            return _out(-design[0][0]), _out(design[-1][0])
        return (_out(-_limit(design[0][0], -1, self.left.slope)),
                _out(_limit(design[-1][0], 1, self.right.slope)))

    def extend(self, base_design: tuple[Point, ...], ground: tuple[Point, ...]
               ) -> tuple[tuple[Point, ...], tuple[Point, ...]]:
        """철거 반영 지반을 받는다. 한쪽이라도 결측이면 부분 단면으로 수량을 내지 않는다."""
        design = self._fixed(base_design)
        terrain = _coords(ground, "철거 반영 지반선")
        if not terrain or terrain[0][0] > design[0][0] or terrain[-1][0] < design[-1][0]:
            return (), tuple(base_design)
        for sign, side in ((-1, self.left), (1, self.right)):
            if not side.slope:
                continue
            tip = design[0 if sign < 0 else -1]
            hit = _first_hit(terrain, tip, sign, side.slope)
            if hit is None:
                return (), tuple(base_design)
            if hit != tip:
                design.insert(0 if sign < 0 else len(design), hit)
        clipped = _clip(terrain, design[0][0], design[-1][0])
        # 수직벽 중간에서 교차하면 안쪽 정점부터 교점까지만 남긴다.
        for i, side in ((0, self.left), (-1, self.right)):
            if side.slope:
                clipped[i] = design[i]
                if clipped[i] == clipped[1 if i == 0 else -2]:
                    clipped.pop(i)
        return _points(clipped, ground), _points(design, base_design)


def build_edges(raw: dict) -> Edges:
    """좌우 중 필요한 측에만 구조물 상대 좌표와 사면 경사비를 지정한다."""
    if not isinstance(raw, dict) or not raw.keys() <= {"left", "right"}:
        raise ValueError("횡단 외곽은 left와 right로 지정하세요")
    return Edges(_side(raw.get("left", {}), "좌측"), _side(raw.get("right", {}), "우측"))
