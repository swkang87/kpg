"""종단 접선과 대칭 포물선에서 중심 계획고를 구하고 표준횡단을 구성한다."""
from bisect import bisect_left, bisect_right
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from operator import attrgetter

from .geometry import _line, number
from .model import Point


def _read(value, name):
    try:
        return number(value, name)
    except OverflowError as exc:
        raise ValueError(f"{name}의 수치 범위를 초과했습니다") from exc


def _out(value):
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError("종횡단의 계산 범위를 초과했습니다") from exc
    if value and not result:
        raise ValueError("종횡단의 계산값이 표현 가능한 범위보다 작습니다")
    return result


@dataclass(frozen=True)
class _VPI:
    station: Fraction
    elevation: Fraction
    half: Fraction


@dataclass(frozen=True)
class Profile:
    start_sta_m: float
    end_sta_m: float
    _points: tuple[_VPI, ...]
    _grades: tuple[Fraction, ...]

    def grade_pct(self, station_m: float) -> float:
        """측점정보용 접선 구배. 교점은 진입측, 시점은 첫 구간을 표시한다."""
        s = _read(station_m, "종단 측점")
        if not self._points[0].station <= s <= self._points[-1].station:
            raise ValueError("종단 측점 범위를 확인하세요")
        i = max(0, bisect_left(self._points, s, key=attrgetter("station")) - 1)
        for j in (i, i + 1):
            v = self._points[j]
            if abs(s - v.station) < v.half:
                ratio = (s - v.station + v.half) / (2 * v.half)
                return _out(100 * (self._grades[j-1] * (1-ratio) + self._grades[j] * ratio))
        return _out(100 * self._grades[i])

    def at(self, station_m: float) -> float:
        """누가거리의 포장 상면 중심고다. 종곡선 안에서 VPI 자체는 통과하지 않는다."""
        s = _read(station_m, "종단 측점")
        if not self._points[0].station <= s <= self._points[-1].station:
            raise ValueError(f"종단 측점은 {self.start_sta_m}~{self.end_sta_m} m 안이어야 합니다")
        i = bisect_right(self._points, s, key=attrgetter("station")) - 1
        p = self._points[i]
        if i == len(self._grades):
            return _out(p.elevation)
        z = p.elevation + self._grades[i] * (s - p.station)
        # 현재 접선 양 끝의 곡선 중 한쪽에만 속한다. 가까운 접점에서의 거리로 보정한다.
        for j in (i, i + 1):
            v = self._points[j]
            distance = v.half - abs(s - v.station)
            if distance > 0:
                z += (self._grades[j] - self._grades[j - 1]) * distance**2 / (4 * v.half)
                break
        return _out(z)


def build_profile(rows: Sequence[dict]) -> Profile:
    """시종점과 경사 교점(VPI)을 누가거리 순으로 받는다. 곡선장은 수평거리다."""
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)) or len(rows) < 2:
        raise ValueError("종단 시점과 종점을 포함해 두 행 이상 필요합니다")
    points, grades = [], []
    keys = {"station_m", "elevation_m"}
    for i, row in enumerate(rows):
        if not isinstance(row, dict) or not keys <= row.keys() <= keys | {"curve_length_m"}:
            raise ValueError(f"종단 {i+1}행 station_m, elevation_m과 선택 항목 curve_length_m을 확인하세요")
        s = _read(row["station_m"], f"종단 {i+1}행 누가거리")
        z = _read(row["elevation_m"], f"종단 {i+1}행 표고")
        half = _read(row.get("curve_length_m", 0), f"종단 {i+1}행 곡선장") / 2
        if s < 0 or half < 0:
            raise ValueError(f"종단 {i+1}행 누가거리와 곡선장은 0 이상이어야 합니다")
        if half and i in (0, len(rows)-1):
            raise ValueError("종단 시점과 종점에는 종곡선을 지정할 수 없습니다")
        if half and not _out(s - half) < _out(s) < _out(s + half):
            raise ValueError(f"종단 {i+1}행 종곡선의 접점과 경사 교점을 구분할 수 없습니다")
        if points:
            prev = points[-1]
            if s <= prev.station:
                raise ValueError(f"종단 {i+1}행 누가거리는 직전보다 커야 합니다")
            if prev.half + half > s - prev.station:
                raise ValueError(f"종단 {i}~{i+1}행 종곡선이 겹치거나 구간을 벗어납니다")
            grade = (z - prev.elevation) / (s - prev.station)
            if prev.half and grades[-1] == grade:
                raise ValueError(f"종단 {i}행 경사 변화가 없는 곳에 종곡선을 지정했습니다")
            grades.append(grade)
        points.append(_VPI(s, z, half))
    return Profile(_out(points[0].station), _out(points[-1].station), tuple(points), tuple(grades))


@dataclass(frozen=True)
class Side:
    width_m: float
    slope_pct: float
    extension_m: float


@dataclass(frozen=True)
class Removal:
    left_m: float
    right_m: float
    depth_m: float


@dataclass(frozen=True)
class Template:
    left: Side
    right: Side
    pavement_m: float
    removal: Removal | None

    def _points(self, fh, bottom):
        top = _read(fh, "중심 계획고")
        depth = number(self.pavement_m, "포장 두께") if bottom else 0
        center = top - depth
        if depth and _out(center) == _out(top):
            raise ValueError("포장 두께가 너무 작아 상면과 저면을 구분할 수 없습니다")

        def edge(side, sign):
            width = number(side.width_m, "편측 폭")
            rise = width * number(side.slope_pct, "횡단경사") / 100
            height = _out(center + rise)
            if rise and height == _out(center):
                raise ValueError("횡단경사에 따른 높이 차를 구분할 수 없습니다")
            points = [Point(sign * side.width_m, height)]
            if bottom and side.extension_m:
                end = _out(width + number(side.extension_m, "연장 폭"))
                if end == side.width_m:
                    raise ValueError("횡단 연장 폭이 너무 작아 끝점을 구분할 수 없습니다")
                points.append(Point(sign * end, height))
            return points

        return (*reversed(edge(self.left, -1)), Point(0., _out(center)), *edge(self.right, 1))

    def surface(self, fh: float) -> tuple[Point, ...]:
        """좌우 모두 중심에서 바깥으로 올라가면 양의 경사다."""
        return self._points(fh, False)

    def design(self, fh: float) -> tuple[Point, ...]:
        """포장 상면에서 수직 두께를 뺀 뒤 양 끝에 수평 연장을 붙인다."""
        return self._points(fh, True)

    def strip(self, ground: tuple[Point, ...]) -> tuple[Point, ...]:
        """기존 포장 구간에서만 철거 깊이를 뺀다. 관측 지반 밖으로 선을 늘리지 않는다."""
        try:
            spans, _ = _line(ground, "지반선")
        except OverflowError as exc:
            raise ValueError("지반선의 수치 범위를 초과했습니다") from exc
        if not self.removal or not spans:
            return tuple(ground)
        left = -number(self.removal.left_m, "좌측 철거 폭")
        right = number(self.removal.right_m, "우측 철거 폭")
        depth = number(self.removal.depth_m, "철거 깊이")
        numbered = any(p.point_seq for p in ground)
        result = []

        def add(x, z, from_left, source=None):
            # 같은 경계의 왼쪽 극한과 오른쪽 극한을 따로 내린다. 벽 높이가 상쇄되면 한 점이다.
            inside = left < x <= right if from_left else left <= x < right
            offset, height = _out(x), _out(z - depth if inside else z)
            if inside and height == _out(z):
                raise ValueError("철거 깊이가 너무 작아 철거 전후 표고를 구분할 수 없습니다")
            if result and (result[-1].offset_m, result[-1].elevation_m) == (offset, height):
                return
            result.append(Point(offset, height, source.source_id if source else "",
                                source.source_row if source else 0, len(result)+1 if numbered else 0))

        segments = iter(spans)
        for p, q in pairwise(ground):
            if p.offset_m == q.offset_m:
                x = number(p.offset_m, "횡거리")
                add(x, number(p.elevation_m, "표고"), True, p)
                add(x, number(q.elevation_m, "표고"), False, q)
                continue
            span = next(segments)
            add(span.left, span.start, False, p)
            for x in (left, right):
                if span.left < x < span.right:
                    z = span.height(x)
                    add(x, z, True)
                    add(x, z, False)
            add(span.right, span.end, True, q)
        return tuple(result)


def _side(raw, name):
    keys = {"width_m", "slope_pct"}
    if not isinstance(raw, dict) or not keys <= raw.keys() <= keys | {"extension_m"}:
        raise ValueError(f"{name} width_m, slope_pct와 선택 항목 extension_m을 확인하세요")
    width = _read(raw["width_m"], name + " 폭")
    slope = _read(raw["slope_pct"], name + " 횡단경사")
    extension = _read(raw.get("extension_m", 0), name + " 연장 폭")
    if width <= 0 or extension < 0:
        raise ValueError(f"{name} 폭은 양수, 수평 연장 폭은 0 이상이어야 합니다")
    return Side(_out(width), _out(slope), _out(extension))


def make_template(raw: dict) -> Template:
    """도로 중심 기준 좌우 반폭과 경사, 수직 포장 두께, 선택 철거 구간을 읽는다."""
    keys = {"left", "right", "pavement_m"}
    if not isinstance(raw, dict) or not keys <= raw.keys() <= keys | {"removal"}:
        raise ValueError("표준횡단 left, right, pavement_m과 선택 항목 removal을 확인하세요")
    left, right = _side(raw["left"], "좌측"), _side(raw["right"], "우측")
    pavement = _read(raw["pavement_m"], "포장 두께")
    if pavement < 0:
        raise ValueError("포장 두께는 0 이상이어야 합니다")
    removal = None
    if "removal" in raw:
        r = raw["removal"]
        if not isinstance(r, dict) or r.keys() != {"left_m", "right_m", "depth_m"}:
            raise ValueError("포장 철거 구간의 left_m, right_m, depth_m을 확인하세요")
        a = _read(r["left_m"], "좌측 철거 폭")
        b = _read(r["right_m"], "우측 철거 폭")
        d = _read(r["depth_m"], "철거 깊이")
        if a < 0 or b < 0 or a + b <= 0 or d <= 0:
            raise ValueError("좌우 철거 폭은 0 이상, 전체 철거 폭과 깊이는 양수여야 합니다")
        removal = Removal(_out(a), _out(b), _out(d))
    return Template(left, right, _out(pavement), removal)
