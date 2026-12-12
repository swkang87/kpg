"""명시적으로 채택한 전폭 전환점만 원래 단면 사이에 삽입한다."""
from hashlib import sha256
from itertools import pairwise
import json

from .geometry import _line, number
from .model import Point, Section
from .quantity import calculate


TRANSITION_SOURCE = "__transition__"
_FIELDS = ("alignment_id", "start_id", "end_id")


def _requests(accepted):
    if not isinstance(accepted, list):
        raise ValueError("전환점 채택 내역은 배열이어야 합니다")
    seen = set()
    for i, request in enumerate(accepted, 1):
        if (not isinstance(request, dict) or set(request) != set(_FIELDS)
                or any(not isinstance(v, str) or not v.strip() or v != v.strip() or not v.isprintable()
                       for v in request.values())):
            raise ValueError(f"전환점 채택 {i}번의 alignment_id, start_id, end_id를 확인하세요")
        key = tuple(request[field] for field in _FIELDS)
        if key in seen:
            raise ValueError(f"{'/'.join(key)} 전환점 채택 요청이 중복되었습니다")
        seen.add(key)
        yield key


def _station_id(key, used):
    # 표시명, 측점 번호나 채택 요청의 순서가 바뀌어도 같은 구간에는 같은 ID를 부여한다.
    digest = sha256(json.dumps(key, separators=(",", ":")).encode("ascii")).hexdigest()
    base = name = "TR_" + digest[:16]
    index = 1
    while name in used:
        index += 1
        name = f"{base}_{index}"
    used.add(name)
    return name


def _heights(points, offsets):
    # 수치 대안이 있는 공통 폭에서는 수직 단차가 없으며 범위 밖의 선분은 건너뛴다.
    spans, _ = _line(points, "전환점 보간선")
    index = 0
    for x in offsets:
        while x > spans[index].right:
            index += 1
        yield spans[index].height(x)


def _interpolate(start, end):
    lines = (start.ground, start.design, end.ground, end.design)
    left, right = start.design[0].offset_m, start.design[-1].offset_m
    knots = sorted({p.offset_m for line in lines for p in line if left <= p.offset_m <= right})
    offsets = [number(x, "횡거리") for x in knots]
    samples = list(zip(*(_heights(line, offsets) for line in lines), strict=True))

    # 누가거리의 부동소수점 차에서 비율을 복원하면 표고 오차가 생긴다.
    # 양 끝의 두께가 모두 0인 횡거리는 건너뛰고 나머지에서 정확한 전환 비율을 구한다.
    p, q = next((g0-d0, g1-d1) for g0, d0, g1, d1 in samples if g0 != d0)
    alpha = p / (p-q)
    result = []
    for i, (x, (g0, d0, g1, d1)) in enumerate(zip(knots, samples, strict=True), 1):
        z = g0 + alpha*(g1-g0)
        if z != d0 + alpha*(d1-d0):
            raise ValueError(f"횡거리 {x} m에서 전환점의 지반고와 토공고가 다릅니다")
        if z and not float(z):
            raise ValueError(f"횡거리 {x} m에서 전환점 표고가 계산 범위를 벗어났습니다")
        result.append(Point(x, float(z), TRANSITION_SOURCE, 0, i))
    return tuple(result)


def apply_transitions(sections: tuple[Section, ...], accepted: list[dict]) -> tuple[Section, ...]:
    """요청 전체를 원본 후보와 대조한다. 한 건이라도 유효하지 않으면 부분 채택하지 않는다."""
    requests = tuple(_requests(accepted))
    if not requests:
        return tuple(sections)

    candidates = {(s.alignment_id, s.start_id, s.end_id): s for s in calculate(sections).suggestions}
    selected = {}
    for key in requests:
        candidate = candidates.get(key)
        if candidate is None:
            raise ValueError(f"{'/'.join(key)} 구간에 채택할 전환 후보가 없습니다")
        if (candidate.station_m is None or candidate.alternative_cut_m3 is None
                or candidate.alternative_fill_m3 is None):
            raise ValueError(f"{'/'.join(key)} 전환점을 채택할 수 없습니다. {candidate.message}")
        selected[key] = candidate.station_m

    used = {section.station_id for section in sections}
    output = [sections[0]]
    for start, end in pairwise(sections):
        key = (start.alignment_id, start.station_id, end.station_id)
        if start.alignment_id == end.alignment_id and key in selected:
            station = selected[key]
            points = _interpolate(start, end)
            output.append(Section(start.alignment_id, _station_id(key, used), station, "single",
                                  f"전환점 {station} m", points, points))
        output.append(end)
    return tuple(output)
