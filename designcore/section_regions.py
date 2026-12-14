"""실제 횡거리와 표고(m)로 절토·성토 경계를 만든다. 도면 축척은 출력 단계에서 적용한다."""
from collections.abc import Sequence

from .geometry import _line, overlaps, profile
from .model import Point, Section


def _points(values, name):
    if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
        raise ValueError(f"{name} 정점 목록이 필요합니다")
    points = []
    for pair in values:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"{name} 각 정점에 횡거리와 표고를 입력하세요")
        points.append(Point(*pair))
    return tuple(points)


def _profile(ground, design, allow_vertical_chain):
    section = Section("", "", 0, "single", "", _points(ground, "지반선"), _points(design, "토공선"))
    try:
        shape, reason = profile(section, allow_vertical_chain=allow_vertical_chain)
    except OverflowError as exc:
        raise ValueError("횡단면의 수치 범위를 초과했습니다") from exc
    if shape is None:
        raise ValueError(reason)
    return section, shape


def areas(ground, design, *, allow_vertical_chain=False) -> tuple[float, float]:
    """토공선 전체 폭을 덮는 계산 지반으로 절토·성토 면적(㎡)을 검산한다."""
    _, shape = _profile(ground, design, allow_vertical_chain)
    return shape.cut, shape.fill


def _ring(lower, upper):
    # 아래쪽을 오른쪽으로, 위쪽을 왼쪽으로 돈다. 양끝의 교점은 한 번만 넣는다.
    start = int(lower[0] == upper[0])
    stop = len(upper) - int(lower[-1] == upper[-1])
    return [[float(x), z] for x, z in lower + upper[start:stop][::-1]]


def regions(ground, design, *, allow_vertical_chain=False) -> dict[str, list[list[list[float]]]]:
    """단면적 계산과 같은 교점에서 나눠 반시계 방향의 닫힌 경계를 얻는다. 끝점 반복은 생략한다."""
    section, shape = _profile(ground, design, allow_vertical_chain)
    spans, _ = _line(section.design, "토공선", allow_vertical_chain=allow_vertical_chain)
    result = {"cut": [], "fill": []}
    lower, upper = [], []
    active = None
    # 계산기가 나눈 각 조각은 한 토공선 구간에 속하고 높이차의 부호가 일정하다.
    for piece, span, left, right in overlaps(shape.pieces, spans):
        if not piece.start and not piece.end:
            continue
        kind = "cut" if piece.start > 0 or piece.end > 0 else "fill"
        a, b = span.height(left), span.height(right)
        # 각 끝의 두 높이를 정확히 구한 다음 출력 좌표로 비교한다.
        # 실수 변환 후 두 표고가 같은 지점에서 경계를 나눠 자기 접촉을 방지한다.
        lo, hi = sorted((float(a), float(a + piece.start)))
        end_lo, end_hi = sorted((float(b), float(b + piece.end)))

        # 같은 공종이라도 접점만 공유하거나 단차 양쪽의 높이 범위가 떨어지면 별도 폐합한다.
        if lower and (kind != active or left != lower[-1][0]
                      or max(lo, lower[-1][1]) >= min(hi, upper[-1][1])):
            result[active].append(_ring(lower, upper))
            lower, upper = [], []
        active = kind
        for chain, z0, z1 in ((lower, lo, end_lo), (upper, hi, end_hi)):
            if not chain or chain[-1] != (left, z0):
                chain.append((left, z0))
            chain.append((right, z1))
    if lower:
        result[active].append(_ring(lower, upper))
    return result
