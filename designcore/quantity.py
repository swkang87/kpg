"""입력 순서 그대로 양단면평균법을 적용하고 노선별 전환 후보는 별도로 계산한다."""
from collections.abc import Sequence
from itertools import groupby
from math import isfinite

from .geometry import Profile, number, overlaps, profile
from .model import Result, Row, Section, Suggestion


def _ordered(sections):
    """같은 누가거리에서는 같은 측점의 직전과 직후만 허용한다."""
    alignments = set()
    for alignment, group in groupby(sections, key=lambda s: s.alignment_id):
        if alignment in alignments:
            raise ValueError(f"노선 {alignment}의 단면이 연속되지 않습니다")
        alignments.add(alignment)
        stations = set()
        previous = None
        for s in group:
            key = f"{alignment}/{s.station_id}"
            if number(s.station_m, key+" 누가거리") < 0:
                raise ValueError(f"{key} 누가거리는 0 이상이어야 합니다")
            if previous and previous.face == "before":
                if (s.face != "after" or s.station_m != previous.station_m
                        or s.station_id != previous.station_id):
                    raise ValueError(f"{alignment}/{previous.station_id} 직전 다음은 같은 측점의 직후여야 합니다")
            else:
                if s.face not in ("single", "before"):
                    raise ValueError(f"{key} 일반 단면이거나 직전, 직후 순서의 쌍이어야 합니다")
                if s.station_id in stations:
                    raise ValueError(f"{key} 측점 ID가 중복되었습니다")
                if previous and s.station_m <= previous.station_m:
                    raise ValueError(f"{key} 누가거리가 중복되거나 역순입니다")
                stations.add(s.station_id)
            yield s, previous
            previous = s
        if previous.face == "before":
            raise ValueError(f"{alignment}/{previous.station_id} 직후 단면이 없습니다")


def _volume(a, b, length):
    """부호별 양단면평균법. 유효한 0 m와 표현 범위를 벗어난 양수를 구분한다."""
    if length == 0:
        return 0.
    result = (a*.5+b*.5)*length
    if not isfinite(result) or (not result and (a or b)):
        raise ValueError("구간 물량이 계산 범위를 벗어났습니다")
    return result


def _suggest(start, end, first: Profile, last: Profile, length):
    """두 단면의 모든 횡거리에서 같은 비율로 전환되는 경우만 대안량을 낸다."""
    if not (first.cut and last.fill or first.fill and last.cut):
        return None
    key = (start.alignment_id, start.station_id, end.station_id)
    a, b = first.pieces, last.pieces
    if a[0].left != b[0].left or a[-1].right != b[-1].right:
        return Suggestion(*key, "유효 폭 또는 좌우 경계가 달라 추가 단면 확인이 필요합니다")
    if first.cut and first.fill or last.cut and last.fill:
        # 교점에서 이미 나눈 조각이다. 같은 혼합 단면이 이어질 때는 경고하지 않는다.
        if any((u.start+u.end)*(v.start+v.end) < 0 for u, v, _, _ in overlaps(a, b)):
            return Suggestion(*key, "절토와 성토가 섞여 있습니다. 횡거리별 전환 위치를 확인하세요")
        return None
    if first.has_step or last.has_step:
        return Suggestion(*key, "단면에 수직 단차가 있어 전환 구간의 추가 단면을 확인하세요")

    alpha = None
    for u, v, left, right in overlaps(a, b):
        # 두 높이차가 한 구간의 양 끝에서 비례하면 그 사이에서도 비례한다.
        for x in (left, right):
            p, q = u.height(x), v.height(x)
            if p == q == 0:
                continue
            ratio = p/(p-q)
            if not 0 < ratio < 1 or (alpha is not None and alpha != ratio):
                return Suggestion(*key, "횡거리별 전환 위치가 달라 추가 단면 확인이 필요합니다")
            alpha = ratio
    left_length, right_length = length*float(alpha), length*float(1-alpha)
    station = start.station_m+left_length
    if not left_length or not right_length or not start.station_m < station < end.station_m:
        return Suggestion(*key, "전환 후보가 기존 측점과 구분되지 않습니다. 단면 위치를 확인하세요")
    try:
        cut = _volume(first.cut, 0, left_length) + _volume(0, last.cut, right_length)
        fill = _volume(first.fill, 0, left_length) + _volume(0, last.fill, right_length)
    except ValueError:
        return Suggestion(*key, "전환 후보의 구간 물량이 계산 범위를 벗어났습니다")
    return Suggestion(*key, "같은 횡거리의 높이 차가 선형으로 변한다고 가정한 전환 후보입니다",
                      station, cut, fill)


def _calculate(sections, suggest):
    rows, suggestions = [], []
    prior = None
    for section, previous in _ordered(sections):
        try:
            current, issue = profile(section)
        except ValueError as exc:
            raise ValueError(f"{section.alignment_id}/{section.station_id}/{section.face} {exc}") from exc
        length = cut = fill = None
        if previous is None:
            total_cut = total_fill = 0. if current else None
        else:
            length = float(number(section.station_m, "누가거리") - number(previous.station_m, "누가거리"))
            if current is None or prior is None:
                total_cut = total_fill = None
            else:
                cut = _volume(prior.cut, current.cut, length)
                fill = _volume(prior.fill, current.fill, length)
                if total_cut is not None:
                    total_cut += cut
                    total_fill += fill
                    if not isfinite(total_cut) or not isfinite(total_fill):
                        raise ValueError("누가량의 계산 범위를 초과했습니다")
                if suggest and length:
                    candidate = _suggest(previous, section, prior, current, length)
                    if candidate:
                        suggestions.append(candidate)
        rows.append(Row(section, current.cut if current else None, current.fill if current else None,
                        length, cut, fill, total_cut, total_fill, issue))
        prior = current
    return Result(tuple(rows), tuple(suggestions))


def calculate(sections: Sequence[Section], transition_mode="warn_and_suggest") -> Result:
    """m 단위 횡단을 계산한다. 후보는 본표에 삽입하지 않으며 결측 이후 누가는 비워 둔다."""
    if transition_mode not in ("existing_only", "warn_and_suggest"):
        raise ValueError("전환점 정책은 existing_only 또는 warn_and_suggest여야 합니다")
    if not isinstance(sections, Sequence) or not sections:
        raise ValueError("계산할 단면 목록이 필요합니다")
    for i, s in enumerate(sections, 1):
        if not isinstance(s, Section) or not all(isinstance(x, str) and x.strip() for x in
                                                 (s.alignment_id, s.station_id, s.face)):
            raise ValueError(f"{i}번째 단면의 노선 ID, 측점 ID와 전후 구분을 확인하세요")
    try:
        return _calculate(sections, transition_mode == "warn_and_suggest")
    except OverflowError as exc:
        raise ValueError("입력 수치가 계산 범위를 초과했습니다") from exc
