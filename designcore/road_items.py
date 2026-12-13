"""최종 토공선의 단면에서 포장, 표토와 성토 공종을 구분한다."""
from dataclasses import dataclass
from fractions import Fraction
from itertools import pairwise
from math import fsum, isclose

from .geometry import _line, profile
from .model import Point, Section
from .road import Template, _out, _read


def _removal(template):
    r = template.removal
    if r is None:
        return Fraction(0), Fraction(0), Fraction(0)
    return -_read(r.left_m, "좌측 철거 폭"), _read(r.right_m, "우측 철거 폭"), _read(r.depth_m, "철거 깊이")


def _ranges(template, bands):
    if bands is None:
        left, right, depth = _removal(template)
        return [(left, right)] if depth else [], depth
    if template.removal:
        raise ValueError("표준 철거와 단면별 철거를 함께 적용할 수 없습니다")
    spans, depth = bands
    return [(_read(a, "시작 횡거리"), _read(b, "끝 횡거리")) for a,b in spans], _read(depth, "철거 깊이")


def _lower(template, ground, topsoil, bands):
    """원지반에서 각 위치의 제거 깊이를 한 번만 뺀다. 수직벽은 양쪽 극한을 구분한다."""
    spans, _ = _line(ground, "지반선")
    if not spans:
        return ()
    intervals, removal = _ranges(template, bands)
    boundaries = [x for pair in intervals for x in pair] if removal != topsoil else ()
    numbered = any(p.point_seq for p in ground)
    result = []

    def add(x, z, from_left, source=None):
        inside = any((left < x <= right if from_left else left <= x < right) for left, right in intervals)
        depth = removal if inside else topsoil
        offset, height = _out(x), _out(z - depth)
        if depth and height == _out(z):
            raise ValueError("철거 또는 표토 깊이가 너무 작아 제거 전후 표고를 구분할 수 없습니다")
        if result and (result[-1].offset_m, result[-1].elevation_m) == (offset, height):
            return
        result.append(Point(offset, height, source.source_id if source else "",
                            source.source_row if source else 0, len(result)+1 if numbered else 0))

    segments = iter(spans)
    for p, q in pairwise(ground):
        if p.offset_m == q.offset_m:
            x = _read(p.offset_m, "횡거리")
            add(x, _read(p.elevation_m, "표고"), True, p)
            add(x, _read(q.elevation_m, "표고"), False, q)
            continue
        span = next(segments)
        add(span.left, span.start, False, p)
        for x in boundaries:
            if span.left < x < span.right:
                z = span.height(x)
                add(x, z, True)
                add(x, z, False)
        add(span.right, span.end, True, q)
    return tuple(result)


def _subgrade(span, left, right, depth):
    """절성 경계에서 분리된 성토 조각 중 본체 폭과 노상 두께가 겹치는 면적."""
    x, y = max(span.left, left), min(span.right, right)
    if x >= y:
        return Fraction(0)
    # span은 지반고 - 토공고다. 성토 높이를 양수로 바꾼다.
    a, b = sorted((-span.height(x), -span.height(y)))
    if b <= depth:
        return (y-x) * (a+b) / 2
    if a >= depth:
        return (y-x) * depth
    # 높이가 두께를 지나는 위치에서 끊어 직사각형의 얕은 쪽 부족 삼각형을 뺀다.
    width = (y-x) * (depth-a) / (b-a)
    return (y-x) * depth - width * (depth-a) / 2


def _split_fill(shape, left, right, depth):
    upper, lower = [], []
    for span in shape.pieces:
        if span.start >= 0 and span.end >= 0:
            continue
        area = -(span.start + span.end) * (span.right - span.left) / 2
        grade = _subgrade(span, left, right, depth)
        # 작은 노체 면적도 남도록 각 조각의 유리수에서 먼저 뺀다.
        upper.append(_out(grade))
        lower.append(_out(area - grade))
    grade, bank = fsum(upper), fsum(lower)
    if not isclose(grade + bank, shape.fill, rel_tol=1e-12):
        raise ValueError("노상과 노체의 면적 합이 전체 성토 단면적과 다릅니다")
    return grade, bank


@dataclass(frozen=True)
class WorkItems:
    topsoil_m: float
    subgrade_m: float

    @property
    def review_notes(self) -> tuple[str, ...]:
        notes = []
        if not self.topsoil_m:
            notes.append("표토 제거 미적용. 노출부의 제거 여부와 깊이를 검토하세요.")
        if not self.subgrade_m:
            notes.append("노상과 노체 분리 미적용. 노상 두께를 검토하세요.")
        return tuple(notes)

    def strip(self, template: Template, ground: tuple[Point, ...], *, bands=None) -> tuple[Point, ...]:
        """관측 범위 안에서 기존 포장 철거를 우선하고 나머지에만 표토 제거를 적용한다."""
        if not self.topsoil_m and bands is None:
            return template.strip(ground)
        try:
            return _lower(template, ground, _read(self.topsoil_m, "표토 깊이"), bands)
        except OverflowError as exc:
            raise ValueError("지반선의 수치 범위를 초과했습니다") from exc

    def areas(self, template: Template, ground: tuple[Point, ...], design: tuple[Point, ...],
              *, stripped: tuple[Point, ...] | None = None, bands=None) -> dict[str, float | None]:
        """최종 토공선과 비교한다. 사면 교점에서 잘라 둔 제거 후 지반이 있으면 그대로 쓴다."""
        try:
            if stripped is None:
                stripped = self.strip(template, ground, bands=bands)
            return self._areas(template, stripped, design, bands)
        except OverflowError as exc:
            raise ValueError("공종 단면적의 수치 범위를 초과했습니다") from exc

    def _areas(self, template, stripped, design, bands):
        a = _read(template.left.width_m, "좌측 포장 폭")
        b = _read(template.right.width_m, "우측 포장 폭")
        pavement = (a+b) * _read(template.pavement_m, "포장 두께")
        result = dict(pavement_m2=_out(pavement), removal_m2=None, topsoil_m2=None,
                      cut_m2=None, fill_m2=None, subgrade_m2=None, embankment_m2=None)
        shape, _ = profile(Section("", "", 0, "single", "", stripped, design))
        if shape is None:
            return result

        start, end = shape.pieces[0].left, shape.pieces[-1].right
        intervals, depth = _ranges(template, bands)
        width = sum(max(0, min(end, right) - max(start, left)) for left,right in intervals)
        result.update(removal_m2=_out(width * depth),
                      topsoil_m2=_out((end-start-width) * _read(self.topsoil_m, "표토 깊이")),
                      cut_m2=shape.cut, fill_m2=shape.fill)
        if self.subgrade_m:
            # Template.design이 내보낸 끝점과 같은 정밀도로 본체 경계를 정한다.
            left = -_read(_out(a + _read(template.left.extension_m, "좌측 저면 연장")), "좌측 저면 폭")
            right = _read(_out(b + _read(template.right.extension_m, "우측 저면 연장")), "우측 저면 폭")
            grade, bank = _split_fill(shape, left, right, _read(self.subgrade_m, "노상 두께"))
            result.update(subgrade_m2=grade, embankment_m2=bank)
        return result


def build_items(raw: dict) -> WorkItems:
    """work_items의 선택 항목을 읽는다. 생략하거나 0인 항목은 미적용이다."""
    if not isinstance(raw, dict) or not raw.keys() <= {"topsoil_m", "subgrade_m"}:
        raise ValueError("work_items에는 topsoil_m과 subgrade_m만 지정할 수 있습니다")
    topsoil = _read(raw.get("topsoil_m", 0), "work_items.topsoil_m")
    subgrade = _read(raw.get("subgrade_m", 0), "work_items.subgrade_m")
    if topsoil < 0 or subgrade < 0:
        raise ValueError("work_items의 표토 깊이와 노상 두께는 0 이상이어야 합니다")
    return WorkItems(_out(topsoil), _out(subgrade))
