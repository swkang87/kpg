"""원본 GeoTIFF의 행·열 번호를 유지하는 설계 삼각망 작업 범위."""
from dataclasses import dataclass
from math import ceil, floor, isfinite, ulp

from .config import InputError

COORDS = ("min_e", "min_n", "max_e", "max_n")
FIELDS = (*COORDS, "margin")


def bounds(options):
    """여유를 포함한 닫힌 사각형. 좌표 네 개를 모두 비우면 기존 전체 표본 방식이다."""
    values = [options.get(key) for key in COORDS]
    margin = options.get("margin")
    if all(v is None for v in values) and margin is None:
        return None
    if any(type(v) not in (int, float) or not -1e8 <= v <= 1e8 for v in values):
        raise InputError("작업 범위의 동·북 최소·최대 좌표 네 개를 모두 입력하세요.")
    margin = 0 if margin is None else margin
    if type(margin) not in (int, float) or not 0 <= margin <= 1e8:
        raise InputError("작업 범위 여유는 0 이상의 m 값이어야 합니다.")
    west, south, east, north = values
    if west >= east or south >= north:
        raise InputError("동·북의 최대 좌표는 최소 좌표보다 커야 합니다.")
    return west-margin, south-margin, east+margin, north+margin


@dataclass(frozen=True)
class Window:
    left: int
    top: int
    width: int
    height: int
    clipped: bool

    @property
    def slices(self):
        return (slice(self.top, self.top+self.height), slice(self.left, self.left+self.width))


def select(width, height, transform, area):
    """중심이 범위 안에 있는 셀만 선택한다. 맨 위 행의 N이 가장 크다."""
    if area is None:
        return Window(0, 0, width, height, False)
    if (not all(map(isfinite, transform)) or transform.b or transform.d
            or transform.a <= 0 or transform.e >= 0):
        raise InputError("북쪽이 위인 회전 없는 격자가 필요합니다.")
    west, south, east, north = area
    x, y, dx, dy = transform.c, transform.f, transform.a, -transform.e
    # 큰 투영 좌표에서 정확히 셀 중심에 놓인 끝점의 반올림 오차만 흡수한다.
    def limits(origin, step, low, high, size):
        eps = 4 * max(ulp(v) for v in (origin, low, high, origin+size*step))
        start = ceil((low-origin-eps)/step - .5)
        end = floor((high-origin+eps)/step - .5) + 1
        outside = low < origin-eps or high > origin+size*step+eps
        return max(0, start), min(size, end), outside

    left, right, x_out = limits(x, dx, west, east, width)
    top, bottom, y_out = limits(-y, dy, -north, -south, height)
    if right <= left or bottom <= top:
        raise InputError("작업 범위에 격자 중심이 없습니다. 좌표계와 동·북 순서를 확인하세요.")
    if right-left < 2 or bottom-top < 2:
        raise InputError("작업 범위에 두 행과 두 열 이상 들어가도록 여유를 늘리세요.")
    return Window(left, top, right-left, bottom-top, x_out or y_out)


def validate_points(grid, xyz, area):
    if area is None:
        return
    if grid is None:
        raise InputError("작업 범위는 표고 GeoTIFF에만 적용합니다.")
    west, south, east, north = area
    tol = 8 * max(ulp(v) for v in (*area, grid.transform.c, grid.transform.f))
    e, n = xyz[:, 0], xyz[:, 1]
    if ((e < west-tol) | (e > east+tol) | (n < south-tol) | (n > north+tol)).any():
        raise InputError("작업 범위 밖의 편집 절점 또는 브레이크라인이 있습니다. 범위와 편집 지시를 확인하세요.")
