"""검증을 마친 두 설계 결과를 대조한다. 모든 증감은 변경 후에서 변경 전을 뺀 값이다."""
from collections import defaultdict
from math import fsum, isclose, isfinite

from .geometry import number


_AREAS = ("cut_m2", "fill_m2")
_VOLUMES = ("cut_m3", "fill_m3")
_TOTALS = (*_VOLUMES, "simple_difference_m3", "compact_cut_m3", "loose_cut_m3", "bank_for_fill_m3")
_CUMULATIVE = ("cumulative_cut_m3", "cumulative_fill_m3")
_FACE = {"before": 0, "single": 1, "after": 2}


def _metadata(result, prefix):
    project = result["project"]
    revision, digest = project.get("revision"), result.get("revision_sha256")
    if not revision or not digest:
        raise ValueError("두 결과의 판번호와 판 지문을 확인하세요")
    kind = project.get("revision_kind")
    mode = project["quantity_policy"].get("transition_mode")
    if kind not in ("reproduction", "improvement") or mode not in ("existing_only", "warn_and_suggest"):
        raise ValueError("판 구분과 전환점 정책을 확인하세요")
    if kind == "reproduction" and mode != "existing_only":
        raise ValueError("재현판은 existing_only 정책이어야 합니다")
    if mode == "existing_only" and project.get("accepted_transitions"):
        raise ValueError("existing_only 판에는 채택한 전환점이 없어야 합니다")
    return {prefix + "revision": revision, prefix + "revision_sha256": digest,
            prefix + "base_revision": project.get("base_revision") or result.get("base_revision"),
            prefix + "scenario_role": project.get("scenario_role"),
            prefix + "change_note": project.get("change_note"),
            prefix + "revision_kind": kind, prefix + "transition_mode": mode,
            prefix + "quantity_complete": result["quantity_complete"]}


def _routes(result):
    # 노선별 원래 계산 순서를 유지한다. 다른 노선에서 같은 측점 ID를 써도 무관하다.
    rows = defaultdict(dict)
    for row in result["rows"]:
        section = row["section"]
        route = rows[section["alignment_id"]]
        key = section["station_id"], section["face"]
        if key in route:
            raise ValueError("노선 안에서 측점 ID와 전후 구분이 중복되었습니다")
        route[key] = row
    totals = {s["alignment_id"]: s for s in result["summaries"]}
    if not rows or len(totals) != len(result["summaries"]) or totals.keys() != rows.keys():
        raise ValueError("단면과 노선별 집계가 일치하지 않습니다")
    return dict(rows), totals


def _values(record, before, after, fields, comparable):
    for field in fields:
        left, right = before.get(field), after.get(field)
        delta = None
        if comparable and left is not None and right is not None:
            delta = right - left
            if not isfinite(delta):
                raise ValueError("판 간 증감이 수치 범위를 초과했습니다")
        record["before_" + field] = left
        record["after_" + field] = right
        record["delta_" + field] = delta


def _point(row):
    """표시명은 바뀔 수 있다. 같은 측점 ID라도 위치가 다르면 같은 끝점으로 보지 않는다."""
    section = row["section"]
    return section["station_id"], section["face"], section["station_m"]


def _starts(route):
    previous = None
    starts = {}
    for key, row in route.items():
        starts[key] = previous
        previous = _point(row)
    return starts


def _status(left, right, same):
    if not left:
        return "추가"
    if not right:
        return "누락"
    return "공통" if same else "위치 변경"


def _rows(alignment, old, new, same_origin):
    prior_old, prior_new = _starts(old), _starts(new)

    def order(key):
        row = old.get(key) or new[key]
        return row["section"]["station_m"], _FACE[key[1]], key[0]

    for key in sorted(old.keys() | new.keys(), key=order):
        a, b = old.get(key, {}), new.get(key, {})
        left, right = prior_old.get(key), prior_new.get(key)
        same = bool(a and b and _point(a) == _point(b))
        same_leg = same and left == right and a["length_m"] == b["length_m"]
        record = dict(alignment_id=alignment, station_id=key[0], face=key[1], status=_status(a, b, same))
        for prefix, row, start in (("before_", a, left), ("after_", b, right)):
            section = row.get("section", {})
            record[prefix + "station_label"] = section.get("station_label")
            record[prefix + "station_m"] = section.get("station_m")
            record[prefix + "issue"] = row.get("issue")
            record[prefix + "start_id"] = start[0] if start else None
            record[prefix + "start_face"] = start[1] if start else None
        _values(record, a, b, _AREAS, same)
        _values(record, a, b, ("length_m", *_VOLUMES), same_leg)
        # 전환점이 중간에 추가되어도 같은 기점부터 같은 종점까지의 누가는 비교할 수 있다.
        _values(record, a, b, _CUMULATIVE, same and same_origin)
        if not a or not b:
            status = record["status"]
        elif not same_leg:
            status = "구간 변경"
        elif left is None:
            status = "시점"
        elif record["delta_cut_m3"] is None or record["delta_fill_m3"] is None:
            status = "미산정"
        else:
            status = "0 m 경계" if a["length_m"] == 0 else "같은 구간"
        record["interval_status"] = status
        yield record


def _groups(route, anchors):
    """이웃한 공통 측점 사이의 입력 구간을 모은다. 양 끝 밖의 길이는 추정하지 않는다."""
    start = None
    parts = []
    for key, row in route.items():
        if start is not None:
            parts.append(row)
        if key in anchors:
            if start is not None:
                yield start, key, parts
            start, parts = key, []


def _volume(rows, field):
    values = [row[field] for row in rows]
    return None if None in values else fsum(values)


def _intervals(alignment, old, new):
    anchors = {key for key in old.keys() & new.keys() if _point(old[key]) == _point(new[key])}
    for (start, end, a), (other_start, other_end, b) in zip(_groups(old, anchors), _groups(new, anchors), strict=True):
        if (start, end) != (other_start, other_end):
            raise ValueError("공통 측점의 순서가 다릅니다")
        start_m, end_m = _point(old[start])[2], _point(old[end])[2]
        length = float(number(end_m, "누가거리") - number(start_m, "누가거리"))
        for parts in (a, b):
            lengths = [row["length_m"] for row in parts]
            if None in lengths or not isclose(fsum(lengths), length, rel_tol=1e-14):
                raise ValueError(f"{alignment} 공통 측점 사이의 거리와 세부 구간 길이 합계가 다릅니다")
        # 길이 0인 직전·직후도 별도 구간으로 남긴다. 이미 산출한 세부 구간량만 더한다.
        record = dict(alignment_id=alignment, start_id=start[0], start_face=start[1],
                      end_id=end[0], end_face=end[1], start_m=start_m, end_m=end_m,
                      length_m=length, before_count=len(a), after_count=len(b))
        _values(record, {k: _volume(a, k) for k in _VOLUMES},
                {k: _volume(b, k) for k in _VOLUMES}, _VOLUMES, True)
        if record["delta_cut_m3"] is None or record["delta_fill_m3"] is None:
            status = "미산정"
        elif len(a) > 1 or len(b) > 1:
            status = "구간 합산"
        else:
            status = "0 m 경계" if start_m == end_m else "같은 구간"
        record["status"] = status
        yield record


def _summary(alignment, a, b, same_range):
    status = _status(a, b, same_range)
    if same_range and any(row[k] is None for row in (a, b) for k in _VOLUMES):
        status = "미산정"
    record = dict(alignment_id=alignment, status=status)
    _values(record, a, b, _TOTALS, same_range)
    _values(record, a, b, ("C", "L"), True)
    for key in ("C_status", "L_status"):
        record["before_" + key] = a.get(key)
        record["after_" + key] = b.get(key)
    return record


def compare(before: dict, after: dict) -> dict:
    """동일 자료에서 만든 두 판의 단면·공통 구간·노선별 집계를 분리해 비교한다."""
    digest = before.get("input_sha256")
    if not digest or digest != after.get("input_sha256"):
        raise ValueError("두 판의 입력 자료 지문이 다릅니다. 동일한 입력으로 산출한 결과를 지정하세요")
    data = dict(input_sha256=digest, **_metadata(before, "before_"), **_metadata(after, "after_"))
    if data["before_revision"] == data["after_revision"]:
        if data["before_revision_sha256"] != data["after_revision_sha256"]:
            raise ValueError("같은 판번호에 서로 다른 판 지문이 있어 충돌합니다. 새 판번호를 지정하세요")
        raise ValueError("같은 판입니다. 다른 판번호의 결과를 지정하세요")
    if data["before_revision_sha256"] == data["after_revision_sha256"]:
        raise ValueError("서로 다른 판번호에 같은 판 지문이 있습니다. 판 기록을 확인하세요")

    old, totals_a = _routes(before)
    new, totals_b = _routes(after)
    rows, intervals, summaries = [], [], []
    for alignment in dict.fromkeys([*old, *new]):
        a, b = old.get(alignment, {}), new.get(alignment, {})
        same_origin = bool(a and b and _point(next(iter(a.values()))) == _point(next(iter(b.values()))))
        same_range = same_origin and _point(next(reversed(a.values()))) == _point(next(reversed(b.values())))
        rows.extend(_rows(alignment, a, b, same_origin))
        intervals.extend(_intervals(alignment, a, b))
        summaries.append(_summary(alignment, totals_a.get(alignment, {}), totals_b.get(alignment, {}), same_range))
    complete = before["quantity_complete"] and after["quantity_complete"] and all(
        s["status"] == "공통" for s in summaries)
    return dict(data, quantity_complete=complete, rows=rows, intervals=intervals, summaries=summaries)
