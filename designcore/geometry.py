"""횡단면의 지반고 - 토공고를 꺾임과 교점에서 나누어 적분한다."""
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction
from math import fsum, isfinite

from .model import Point, Section


def number(value, name: str) -> Fraction:
    # 소수로 기록한 같은 점을 다른 선분에서 평가해도 부호가 뒤집히지 않게 한다.
    if type(value) in (int, float) and isfinite(value):
        return Fraction(str(value))
    raise ValueError(f"{name}에 유한한 숫자가 필요합니다")


@dataclass(frozen=True, slots=True)
class Span:
    left: Fraction
    right: Fraction
    start: Fraction
    end: Fraction

    def height(self, x):
        if x == self.left:
            return self.start
        if x == self.right:
            return self.end
        return self.start + (self.end-self.start)*(x-self.left)/(self.right-self.left)

    def signed_area(self):
        exact = (self.end+self.start)*(self.right-self.left)/2
        area = float(exact)
        if exact and not area:
            raise ValueError("단면적이 계산 가능한 범위보다 작습니다")
        return area


@dataclass(frozen=True)
class Profile:
    cut: float
    fill: float
    pieces: tuple[Span, ...]
    has_step: bool


def _line(points, name, *, allow_vertical_chain=False):
    if not isinstance(points, Sequence) or isinstance(points, (str, bytes)):
        raise ValueError(f"{name} 정점 목록이 필요합니다")
    if not points:
        return [], []
    spans, steps = [], []
    previous = None
    rising = None
    last_seq = None
    # 모델에서 순번을 생략한 직접 호출은 전부 기본값 0이다.
    numbered = any(isinstance(p, Point) and p.point_seq != 0 for p in points)
    for i, p in enumerate(points, 1):
        if not isinstance(p, Point):
            raise ValueError(f"{name} {i}번째 정점 형식을 확인하세요")
        where = f"{name} {i}번째 정점" + (f" (원본 {p.source_row}행)" if p.source_row else "")
        if type(p.point_seq) is not int or p.point_seq < 0:
            raise ValueError(f"{where} 점 순번을 확인하세요")
        if numbered and last_seq is not None and p.point_seq <= last_seq:
            raise ValueError(f"{where} 점 순번이 중복되거나 역순입니다")
        x = number(p.offset_m, where+" 횡거리")
        z = number(p.elevation_m, where+" 표고")
        if previous is not None:
            a, b = previous
            if x < a:
                raise ValueError(f"{where} 횡거리가 역순입니다")
            if x == a:
                if b == z:
                    raise ValueError(f"{where} 같은 정점이 중복되었습니다")
                if steps and steps[-1] == x:
                    if not allow_vertical_chain:
                        raise ValueError(f"{where} 수직 단차는 같은 횡거리에 정점 두 개만 허용합니다")
                    if rising != (z > b):
                        raise ValueError(f"{where} 같은 횡거리의 수직면이 위아래로 왕복합니다")
                else:
                    # 수직선의 중간 점은 면적이 없지만 양옆 선분의 끝과 시작은 구분한다.
                    rising = z > b
                    steps.append(x)
            else:
                spans.append(Span(a, x, b, z))
        previous, last_seq = (x, z), p.point_seq
    if not spans:
        raise ValueError(f"{name}의 폭이 양수가 되도록 두 개 이상의 정점을 입력하세요")
    return spans, steps


def overlaps(first, second):
    """오름차순 두 선의 공통 구간을 한 번씩 순회한다. 수직 경계 양쪽을 독립적으로 처리한다."""
    i = j = 0
    while i < len(first) and j < len(second):
        a, b = first[i], second[j]
        left, right = max(a.left, b.left), min(a.right, b.right)
        if left < right:
            yield a, b, left, right
        if a.right <= b.right:
            i += 1
        if b.right <= a.right:
            j += 1


def _split(ground, design):
    for g, d, left, right in overlaps(ground, design):
        a = g.height(left)-d.height(left)
        b = g.height(right)-d.height(right)
        if a*b < 0:
            crossing = left + (right-left)*a/(a-b)
            yield Span(left, crossing, a, Fraction(0))
            yield Span(crossing, right, Fraction(0), b)
        else:
            yield Span(left, right, a, b)


def profile(section: Section, *, allow_vertical_chain=False) -> tuple[Profile | None, str]:
    """토공선 전체를 지반이 덮어야 한다. 겹치는 부분만 잘라 수량을 확정하지 않는다."""
    ground, g_steps = _line(section.ground, "지반선", allow_vertical_chain=allow_vertical_chain)
    design, d_steps = _line(section.design, "토공선", allow_vertical_chain=allow_vertical_chain)
    if not ground:
        return None, "지반선이 없습니다"
    if not design:
        return None, "토공 계산선이 없습니다"
    left, right = design[0].left, design[-1].right
    if ground[0].left > left or ground[-1].right < right:
        return None, "지반선이 토공선의 전체 폭을 덮지 않습니다"
    pieces = tuple(_split(ground, design))
    # 단면마다 서로 다른 분모를 갖는 교점의 누적만 부동소수점으로 변환해 합산한다.
    cut = fsum(p.signed_area() for p in pieces if p.start > 0 or p.end > 0)
    fill = fsum(-p.signed_area() for p in pieces if p.start < 0 or p.end < 0)
    has_step = bool(d_steps) or any(left <= x <= right for x in g_steps)
    return Profile(cut, fill, pieces, has_step), ""
