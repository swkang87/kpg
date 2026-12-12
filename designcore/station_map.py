"""단일 노선·공종의 측점 대응, 구간 수량과 판본별 검토 이력.

입력 행은 원표 순서다. 축상 위치는 axis_m, 표기는 station_m, 적산에 쓴
거리는 도착 행의 distance_m이다. 역방향은 원측점 대신 표시 방향만 바꾼다.
"""
from copy import deepcopy
from bisect import bisect_right
from itertools import pairwise
from math import fsum, isclose, isfinite
import re

from .quantity import _volume
from .revisions import fingerprint
from .work_items import WorkItemKey, difference, interval, rounded

_FORMAT = "KPG-station-map/1"
_FACE = {"single": "single", "before": "after", "after": "before"}
# 이 필드는 단면이 아니라 원표에서 해당 행에 도착하는 구간의 근거다.
_LEG = ("distance_m", "distance_cell", "distance_formula", "formula_distance_m",
        "stored_m3", "volume_cell", "volume_formula")


def _text(record, key):
    val = record.get(key)
    if not isinstance(val, str) or not val.strip() or val.strip() != val:
        raise ValueError(f"{key}에 공백 없는 식별자 또는 내용을 입력하세요")
    return val


def _number(value, key):
    if type(value) not in (int, float) or not -1.e14 <= value <= 1.e14 or not isfinite(value):
        raise ValueError(f"{key} 수치를 확인하세요")
    return value


def _known(name):
    return isinstance(name, str) and name.strip().lower() not in (
        "", "?", "unknown", "unspecified", "unconfirmed", "none", "n/a", "미확인", "불명", "미상", "미정")


def _check(project, previous):
    if not isinstance(project, dict) or not isinstance(project.get("stations"), list) or not project["stations"]:
        raise ValueError("원표 순서의 단면 목록이 필요합니다")
    for key in ("alignment_id", "revision", "source_id", "source_sha256", "work_item"):
        _text(project, key)
    if not re.fullmatch("[0-9a-f]{64}", project["source_sha256"]):
        raise ValueError("원자료 SHA-256 지문을 확인하세요")
    WorkItemKey.read(project)
    if project.get("unit", "m3") != "m3" or project.get("length_unit", "m") != "m":
        raise ValueError("단면적과 구간 체적은 m 단위로만 입력하세요")
    if project.get("direction", "unknown") not in ("forward", "reverse", "unknown"):
        raise ValueError("노선 방향을 확인하세요")
    if project.get("digits") is not None:
        rounded(0, project["digits"], project.get("rounding", "round"))
    role = project.get("scenario_role", "reproduction")
    if role == "alternative":
        _text(project, "change_note")
        if _text(project, "base_revision") == project["revision"] or previous is None:
            raise ValueError("대안판과 다른 기준판 및 검토 기록이 필요합니다")
    elif role != "reproduction":
        raise ValueError("판본의 역할을 확인하세요")
    if project.get("quantity_policy", "existing_only") != "existing_only" or project.get("accepted_transitions"):
        raise ValueError("측점 대응에서는 기존 단면만 사용합니다")
    if previous is None:
        return
    if (not isinstance(previous, dict) or previous.get("format") != _FORMAT or
            previous.get("record_sha256") != fingerprint(
                {k: v for k, v in previous.items() if k != "record_sha256"})):
        raise ValueError("이전 검토 기록 또는 내용 지문을 확인하세요")
    if project["alignment_id"] != previous["alignment_id"]:
        raise ValueError("다른 노선에서 검토 이력을 승계할 수 없습니다")
    if previous["revision"] == project["revision"]:
        if fingerprint(previous["source"]) != fingerprint(project):
            raise ValueError("내용이 바뀐 경우 새 판본 번호가 필요합니다")
    elif role == "alternative":
        if (project["base_revision"] != previous["revision"] or
                project["source_sha256"] != previous["source"]["source_sha256"]):
            raise ValueError("대안판의 기준 판본과 원자료 지문을 확인하세요")


def _review(item, prior, revision, requested=None):
    """바뀐 내용에는 이전 승인이나 복사된 예외를 자동 적용하지 않는다."""
    if requested is not None:
        if not isinstance(requested, dict) or requested.get("status") not in ("approved", "exception"):
            raise ValueError("검토 결과는 approved 또는 exception이어야 합니다")
        _text(requested, "reviewer")
        if requested["status"] == "exception":
            _text(requested, "note")
    history = list(prior["history"]) if prior else []
    changed = bool(prior and prior["content_sha256"] != item["content_sha256"])
    stale = changed or bool(prior and prior["stale"])
    decision = prior["review"] if prior else requested
    if changed:
        decision = None
    elif (prior and prior["revision"] != revision and requested and
          (not stale or requested.get("content_sha256") == item["content_sha256"])):
        decision, stale = requested, False
    if prior and (changed or decision != prior["review"]):
        history.append(dict(revision=prior["revision"], content_sha256=prior["content_sha256"],
                            review=prior["review"], stale=prior["stale"]))
    item.update(revision=revision, history=history, stale=stale, review=decision)


def _reverse(row):
    def flip(value):
        return None if value is None else -value

    row["face"] = _FACE[row["face"]]
    for section, lower, edge in ((row, "design", "boundary"), (row.get("reference"), "lower", "bounds")):
        if section is None:
            continue
        for key in ("ground", lower):
            if section.get(key) is not None:
                section[key] = [None if p is None else [flip(p[0]), p[1]] for p in reversed(section[key])]
        if section.get(edge):
            a, b = section[edge]
            section[edge] = [flip(b), flip(a)]
    if row.get("offset_m") is not None:
        row["offset_m"] = -row["offset_m"]
    if row.get("strips") is not None:
        row["strips"] = [dict(s, start_m=flip(s.get("end_m")), end_m=flip(s.get("start_m")))
                         for s in reversed(row["strips"])]
    if row.get("edges") is not None:
        row["edges"] = {"right" if k == "left" else "left": v for k, v in row["edges"].items()}


def _geometry(row, lower="design", edge="boundary"):
    if not isinstance(row, dict):
        raise ValueError("횡단 형상 자료는 객체여야 합니다")
    for key in ("ground", lower):
        line = row.get(key)
        if line is None:
            continue
        if not isinstance(line, (list, tuple)):
            raise ValueError(f"{key} 횡단 정점은 배열이어야 합니다")
        prev = None
        for point in line:
            if point is None:
                continue
            if not isinstance(point, (list, tuple)) or len(point) != 2:
                raise ValueError("횡거리와 표고를 쌍으로 입력하세요")
            if point[0] is None:
                continue
            x = _number(point[0], key)
            z = None if point[1] is None else _number(point[1], key)
            if prev and (x < prev[0] or (x, z) == prev):
                raise ValueError("횡단 정점은 왼쪽부터 입력하고 중복점을 제거하세요")
            prev = x, z
    bounds = row.get(edge)
    if bounds is not None and bounds != []:
        if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
            raise ValueError("산정 경계는 좌우 횡거리 한 쌍입니다")
        _check_limits(*bounds)
    strips = [] if row.get("strips") is None else row["strips"]
    edges = {} if row.get("edges") is None else row["edges"]
    if not isinstance(strips, (list, tuple)) or not isinstance(edges, dict) or edges.keys() - {"left", "right"}:
        raise ValueError("철거 띠 및 좌우 단부 자료를 확인하세요")
    for strip in strips:
        if not isinstance(strip, dict):
            raise ValueError("철거 범위를 확인하세요")
        _check_limits(strip.get("start_m"), strip.get("end_m"))


def _check_limits(left, right):
    for value in (left, right):
        if value is not None:
            _number(value, "수량 경계")
    if None not in (left, right) and left >= right:
        raise ValueError("산정 경계의 좌우 횡거리를 확인하세요")


def _topology(rows):
    """위치만 같은 두 단면은 근거가 있는 직전·직후 쌍이 아니다."""
    errors = set()
    for i, row in enumerate(rows):
        face = row["face"]
        edge = row.get("range_edge", False)
        if type(edge) is not bool:
            raise ValueError("범위 경계 여부는 참 또는 거짓으로 입력하세요")
        if face == "single":
            continue
        j = i + (1 if face == "before" else -1)
        if not 0 <= j < len(rows):
            if not edge:
                errors.add(i)
            continue
        other = rows[j]
        if not (row["station_m"] == other["station_m"] and other["face"] == _FACE[face]
                and row["station_id"] == other["station_id"]):
            errors.add(i)
    for i, (a, b) in enumerate(pairwise(rows)):
        if b["station_m"] < a["station_m"]:
            raise ValueError("원표 단면의 측점 순서를 확인하세요")
        if b["station_m"] == a["station_m"] and not (
                a["face"] == "before" and b["face"] == "after" and a["station_id"] == b["station_id"]):
            errors.update((i, i+1))
    return errors


def _station(project, raw, topology_ok, common, prior, issue):
    row = {k: deepcopy(v) for k, v in raw.items() if k not in (*_LEG, "revision", "review")}
    face = row["face"]
    row.update(physical_key=[project["alignment_id"], raw["station_id"], face],
               area_m2=raw.get("area_m2"), axis_m=raw.get("axis_m"), issues=[],
               gh_delta_m=None, fh_delta_m=None)
    for key in ("axis_m", "area_m2", "gh_m", "fh_m", "reference_gh_m", "reference_fh_m", "offset_m"):
        if row.get(key) is not None:
            _number(row[key], key)
    _geometry(row)
    if row.get("reference") is not None:
        _geometry(row["reference"], "lower", "bounds")

    def stop(code, text):
        row["issues"].append(code)
        issue(row, code, text)

    if not topology_ok:
        stop("face", "직전과 직후가 같은 측점의 연속된 한 쌍인지 확인하세요")
    if project.get("direction", "unknown") == "unknown":
        stop("direction", "진행 방향을 확인하기 전에는 횡단을 비교할 수 없습니다")
    if row.get("alignment_id", project["alignment_id"]) != project["alignment_id"]:
        stop("alignment", "다른 노선에 속한 측점입니다")
    if raw.get("revision", project["revision"]) != project["revision"]:
        stop("revision", "단면의 판본이 현재 판본과 다릅니다")
    if any(raw.get(k, project.get(k)) != project.get(k) for k in ("work_item", "material_class")):
        stop("item", "서로 다른 공종 또는 재료의 면적입니다")
    candidates = raw.get("candidates")
    if candidates is not None and not isinstance(candidates, list):
        raise ValueError("대응 후보는 목록이어야 합니다")
    match = raw.get("match", "matched")
    if match not in ("matched", "missing", "ambiguous"):
        raise ValueError("단면 대응 상태를 확인하세요")
    if candidates is not None and len(candidates) != 1:
        match = "ambiguous" if candidates else "missing"
    elif candidates and isinstance(candidates[0], dict):
        target = candidates[0]
        if (target.get("alignment_id", project["alignment_id"]) != project["alignment_id"]
                or target.get("face", face) != face):
            match = "missing"
    if match != "matched":
        stop(match, "단면이 없거나 대응 후보를 하나로 확정하지 못했습니다")
    if row["axis_m"] is None:
        stop("axis", "측선의 평면 축상 위치가 없습니다")
    if row["area_m2"] is None or row["area_m2"] < 0:
        stop("area", "공종 단면적이 없거나 음수입니다")
    for key in ("horizontal_crs", "vertical_datum"):
        name = project.get(key)
        if (not _known(name) or row.get(key, name) != name or
                row.get("reference_"+key, name) != name or
                (row.get("reference") or {}).get(key, name) != name):
            stop(key, "좌표계 또는 수직 기준을 확인하세요")
    for k in ("gh", "fh"):
        ref = row.get("reference_"+k+"_m")
        if ref is not None and "vertical_datum" not in row["issues"]:
            if not _known(row.get("reference_vertical_datum")):
                stop("vertical_datum", "비교할 높이의 수직 기준이 없습니다")
            elif not row["issues"]:
                row[k+"_delta_m"] = difference(row.get(k+"_m"), ref)
    row["match"] = match
    row["content_sha256"] = fingerprint([common, row])
    _review(row, prior, project["revision"], raw.get("review"))
    return row


def _leg(project, start, end, raw, prior, gap, issue):
    record = {k: raw.get(k) for k in _LEG}
    for k in ("distance_m", "formula_distance_m", "stored_m3"):
        if record[k] is not None:
            _number(record[k], k)
    distance = record["distance_m"]
    presented = difference(end["station_m"], start["station_m"])
    axis = difference(end["axis_m"], start["axis_m"])
    record.update(start_key=start["physical_key"], end_key=end["physical_key"],
                  start_m=start["station_m"], end_m=end["station_m"],
                  start_face=start["face"], end_face=end["face"],
                  station_distance_m=presented, axis_distance_m=axis,
                  distance_delta_m=difference(distance, presented), issues=[])
    valid = not (start["issues"] or end["issues"])

    def note(code, text):
        record["issues"].append(code)
        issue(end, code, text)

    if not valid:
        note("endpoint", "구간의 시작 또는 끝 단면을 확인해야 합니다")
    if gap:
        note("gap", "이전 판의 중간 단면이 빠져 구간을 연결할 수 없습니다")
        valid = False
    if distance is None or distance < 0 or bool(presented) != bool(distance):
        note("distance", "원표 거리의 누락, 부호 또는 0 m 전후 구분을 확인하세요")
        valid = False
    elif not isclose(presented, distance, rel_tol=1.e-12, abs_tol=1.e-9):
        note("station_distance", "표기 측점 차와 원표 거리가 달라 원표 거리로 재현합니다")
    if axis is None or axis < 0 or bool(axis) != bool(presented):
        note("axis_distance", "평면 측선 순서와 전후 위치를 확인하세요")
        valid = False
    if record["formula_distance_m"] is not None and distance != record["formula_distance_m"]:
        note("formula_distance", "별도 재현한 수식 거리와 원표 저장 거리가 다릅니다")
    volume = None
    if valid:
        a, b = start["area_m2"], end["area_m2"]
        volume = (_volume(a, b, distance) if project.get("digits") is None else
                  interval(a, b, distance, project["digits"], project.get("rounding", "round")))
    record.update(volume_m3=volume, volume_delta_m3=difference(volume, record["stored_m3"]))
    # 0 m는 물량 구간이 아닌 전후 표시다. 양 끝의 내용 변경을 전파하지 않는다.
    record["content_sha256"] = fingerprint(
        [start["content_sha256"], end["content_sha256"], record] if presented > 0 else
        [start["physical_key"], end["physical_key"], distance])
    _review(record, prior, project["revision"])
    return record


def _links(previous):
    """역방향으로 출력했던 판도 원자료의 두 물리키로 찾는다."""
    if not previous:
        return {}, {}
    rows = {tuple(r["physical_key"]): r for r in previous["stations"]}
    legs = {}
    for r in previous["intervals"]:
        keys = tuple(r["start_key"]), tuple(r["end_key"])
        legs[keys[::-1] if previous["direction"] == "reverse" else keys] = r
    return rows, legs


def _changes(previous, old, rows):
    """판본 연결은 물리키로만 한다. 사라진 단면은 검토 근거로 남긴다."""
    retired = deepcopy(previous.get("retired", [])) if previous else []
    links = deepcopy(previous.get("links", [])) if previous else []
    present = {tuple(row["physical_key"]) for row in rows}
    retired.extend(r for k, r in old.items() if k not in present)
    for row in rows:
        prior = old.get(tuple(row["physical_key"]))
        if prior and prior["revision"] != row["revision"]:
            links.append(dict(from_revision=prior["revision"], to_revision=row["revision"],
                              physical_key=row["physical_key"],
                              from_source_sha256=previous["source_sha256"],
                              from_sha256=prior["content_sha256"], to_sha256=row["content_sha256"],
                              basis=row.get("basis") or "노선, 측점 ID와 전후 구분 일치"))
    missing = sorted(r["station_m"] for r in retired if tuple(r["physical_key"]) not in present)
    return links, retired, missing


def _orient(rows, legs, backwards):
    if backwards:
        rows.reverse()
        legs.reverse()
        for row in rows:
            _reverse(row)
        for leg in legs:
            leg["start_key"], leg["end_key"] = leg["end_key"], leg["start_key"]
            leg["start_m"], leg["end_m"] = leg["end_m"], leg["start_m"]
            leg["start_face"], leg["end_face"] = _FACE[leg["end_face"]], _FACE[leg["start_face"]]
    # 표시행의 거리와 원표 셀은 반드시 실제 도착 구간에서 가져온다.
    for i, row in enumerate(rows):
        for k in (*_LEG, "volume_m3"):
            row[k] = legs[i-1][k] if i else None


def build(project: dict, previous: dict | None = None, *, reverse: bool = False) -> dict:
    """명시적으로 선택한 단면 목록으로 KPG-station-map/1 기록을 만든다.

    previous는 이 함수가 생성한 이전 기록이다. 방향, 기준면, 양 끝 단면,
    거리의 근거가 없는 구간은 volume_m3=None으로 남긴다. 산정 가능한
    구간의 subtotal_m3와 전체 volume_m3를 구분한다.
    """
    _check(project, previous)
    if type(reverse) is not bool:
        raise ValueError("역방향 여부는 참 또는 거짓으로 입력하세요")
    direction = project.get("direction", "unknown")
    if reverse:
        if direction == "unknown":
            raise ValueError("진행 방향을 확인한 뒤 역방향으로 표시하세요")
        direction = "forward" if direction == "reverse" else "reverse"
    source = deepcopy(project)
    old_rows, old_legs = _links(deepcopy(previous))
    raw_rows = source["stations"]
    alignment = source["alignment_id"]
    revision = source["revision"]
    keys = []
    for item in raw_rows:
        if not isinstance(item, dict):
            raise ValueError("측점 행은 객체여야 합니다")
        _number(item.get("station_m"), "표기 측점")
        if not isinstance(item.get("face"), str) or item["face"] not in _FACE:
            raise ValueError("단면 구분은 single, before, after 중 하나입니다")
        keys.append((alignment, _text(item, "station_id"), item["face"]))
    if len(keys) != len(set(keys)):
        raise ValueError("노선, 측점 ID, 전후 구분의 조합이 중복됩니다")
    problems = _topology(raw_rows)
    # 파일 재발행은 판 전체의 기록에 남긴다. 단면별 승계는 출처 ID와 실제 내용으로 판정한다.
    common = fingerprint({k: v for k, v in source.items() if k not in (
        "stations", "revision", "scenario_role", "base_revision", "change_note", "unmatched",
        "source_sha256", "ledger_project_sha256")})
    issues, rows, legs = [], [], []

    def issue(row, code, detail):
        face = row.get("face")
        issues.append(dict(code=code, station_id=row.get("station_id"), source_face=face,
                           face=_FACE.get(face, face) if direction == "reverse" else face, detail=detail))

    unmatched = project.get("unmatched", [])
    if not isinstance(unmatched, list) or any(not isinstance(x, dict) for x in unmatched):
        raise ValueError("미대응 자료는 객체 목록으로 입력하세요")
    for other in unmatched:
        issue(other, "unmatched", "대응하지 않은 참조 자료입니다")
    for i, raw in enumerate(raw_rows):
        rows.append(_station(source, raw, i not in problems, common, old_rows.get(keys[i]), issue))

    links, retired, missing = _changes(previous, old_rows, rows)
    # 중간 단면이 사라진 뒤에 다시 등록해도 양쪽을 잇지 않는다.
    for i, (start, end) in enumerate(pairwise(rows), 1):
        pair = keys[i-1], keys[i]
        prior = old_legs.get(pair)
        j = bisect_right(missing, start["station_m"])
        gap = j < len(missing) and missing[j] < end["station_m"]
        legs.append(_leg(source, start, end, raw_rows[i], prior, gap, issue))
    _orient(rows, legs, direction == "reverse")
    included = [r for r in legs if r["volume_m3"] is not None]
    complete = len(included) == len(legs) and any(r["distance_m"] for r in included)
    subtotal = fsum(r["volume_m3"] for r in included) if included else None
    length = fsum(r["distance_m"] for r in included)
    record = dict(format=_FORMAT, alignment_id=alignment, revision=revision, source=source,
                  scenario_role=source.get("scenario_role", "reproduction"),
                  quantity_policy="existing_only", direction=direction,
                  source_sha256=source["source_sha256"], stations=rows, intervals=legs,
                  issues=issues, unmatched=deepcopy(unmatched), quantity_complete=complete,
                  links=links, retired=retired,
                  valid_length_m=length, length_m=length if complete else None,
                  subtotal_m3=subtotal, volume_m3=subtotal if complete else None)
    record["record_sha256"] = fingerprint(record)
    return record
