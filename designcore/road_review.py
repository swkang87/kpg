"""도로 선형에서 검토값을 추출한다. 수량 산출용 측점은 추가하거나 바꾸지 않는다."""
from bisect import bisect_left
from collections import Counter, defaultdict
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from math import isfinite

from .checks import _curve
from .project import resource
from .road import build_profile


FIELDS = ("radius_m", "grade_in_pct", "grade_out_pct", "vcl_m")
CONDITIONS = ("design_speed_kmh", "max_superelevation_pct")
NOTES = ("reviewer", "scope", "contract_notes", "review_note", "exception_reason")


def _id(key):
    text = json.dumps(key, ensure_ascii=False, separators=(",", ":"))
    return sha256(text.encode()).hexdigest()[:24]


def _position(line, s):
    if line.start_sta_m <= s <= line.end_sta_m:
        p = line.at(s)
        return [p.e_m, p.n_m, p.tangent_e, p.tangent_n]
    return None


def elements(data, line):
    """IP 원호·DXF 원호와 종단 경사 교점. 반경과 종단 경사는 검증된 선형에서 읽는다."""
    source = "DXF" if hasattr(line, "corner_stations") else "IP"
    for c in line.curves:
        start, end = c.bc_m, c.ec_m
        center = start + (end-start)/2
        a, mid, b = [_position(line, s) for s in (start, center, end)]
        if source == "IP":
            # IP는 곡선 반경이 바뀌어도 제자리에 있다. 대응 후보에만 반올림을 적용한다.
            anchor = [round(a[i] + c.tangent_length_m*a[i+2], 7) for i in (0, 1)]
        else:
            anchor = mid[:2]
        yield dict(source=source, kind="radius", index=c.ip_index, element=f"{source} {c.ip_index}",
                   anchor=anchor, start_m=start, end_m=end, station_m=start, radius_m=c.radius_m,
                   location=[a, mid, b], direction=c.direction, angle_deg=c.angle_deg)
    profile = build_profile(data["profile"])
    for i, v in enumerate(profile._points[1:-1], 1):
        g, h = profile._grades[i-1:i+1]
        if g == h:
            continue
        start, s, end = float(v.station-v.half), float(v.station), float(v.station+v.half)
        grades = [float(100*x) for x in (g, h)]
        if not all(map(isfinite, grades)):
            raise ValueError("종단 경사를 백분율로 나타낼 수 없습니다")
        yield dict(source="VPI", kind="vertical", index=i, element=f"VPI {i}", anchor=[s],
                   start_m=start, station_m=s, end_m=end, elevation_m=float(v.elevation),
                   grade_in_pct=grades[0], grade_out_pct=grades[1], vcl_m=float(2*v.half),
                   grade_delta=str((h-g)*100),
                   location=[_position(line, t) for t in (start, s, end)],
                   direction="볼록" if g > h else "오목")


def _matching(current, previous):
    """삽입으로 순번이 밀려도 IP 좌표와 VPI 측점을 먼저 대응한다."""
    def key(item):
        return item["source"], tuple(item["anchor"])

    old = defaultdict(list)
    for item in previous:
        old[key(item)].append(item)
    counts = Counter(key(item) for item in current)
    paired, used = {}, set()
    for i, item in enumerate(current):
        candidates = old[key(item)]
        if len(candidates) == counts[key(item)] == 1:
            paired[i] = candidates[0]
            used.add(candidates[0]["uid"])
    # 교점 자체가 이동했을 때 같은 순번과 종류는 이력만 연결하고 재검토를 요구한다.
    remaining = {(p["source"], p["index"]): p for p in previous if p["uid"] not in used}
    for i, item in enumerate(current):
        prior = paired.get(i) or remaining.get((item["source"], item["index"]))
        yield item, prior


def _basis(item):
    # 순번과 표시명은 검토 결과의 근거가 아니다. 위치와 해당 구간은 반올림 없이 비교한다.
    return {k: v for k, v in item.items() if k not in ("index", "element", "anchor")}


def _snapshot(row):
    return {k: deepcopy(v) for k, v in row.items() if k != "history"}


def _history(row, old, reason):
    row["history"] = list(old["history"]) if old else []
    if old and reason:
        row["history"].append(dict(reason=reason, before=_snapshot(old), after=_snapshot(row)))
    return row


def _verdict(row, rules):
    values = {k: row[k] for k in FIELDS + CONDITIONS if row[k] is not None}
    spec = dict(alignment_id=row["alignment_id"], station_id=row["station_id"],
                kind=row["kind"], **values)
    if row["problem"]:
        return "미검토", row["problem"]
    if row["source"] != "manual" and (not row["road_type"] or not row["reviewed_at"]):
        return "미검토", "도로 유형과 적용 조건을 확인하세요"
    if not row["geometry"]["location"] or None in row["geometry"]["location"]:
        return "미검토", "검토 구간이 평면선형 범위를 벗어납니다"
    geom = row["geometry"].get("curve", row["geometry"])
    delta = Fraction(geom["grade_delta"]) if row["kind"] == "vertical" else None
    result = _curve(spec, row["standard"], rules, "road", grade_delta=delta)
    return result["status"], result["message"]


def _evaluate(row, old, rules, *, rechecked=False):
    standard = row["standard"]
    for name in NOTES:
        row[name] = standard.get(name, "") if standard else row.get(name, "")
    status, message = _verdict(row, rules)
    row["calculated_status"] = status
    row["conditions"] = {k: row[k] for k in (*CONDITIONS, "road_type")}
    changes = []
    if old:
        if row["geometry"] != old["geometry"]:
            changes.append("선형 또는 측점 위치 변경")
        if row["standard"] != old["standard"] or row["rule"] != old["rule"]:
            changes.append("적용 근거 변경")
        if row["conditions"] != old["conditions"]:
            changes.append("설계 조건 변경")
        if row["manual"] != old["manual"]:
            changes.append("수동 입력 변경")
    stale = bool(old and (changes or old["stale"])) and not rechecked
    row["stale"] = stale
    row["status"] = "재검토 필요" if stale else status
    row["reason"] = (" / ".join(changes) or old["reason"]) if stale else ""
    row["message"] = f"{row['reason']} · {message}" if stale else message
    return _history(row, old, "담당자 확인" if rechecked else " / ".join(changes))


def _record(item, prior, data, rules, standards, *, manual=None, problem=""):
    kind = item["kind"]
    basis = _basis(item)
    basis.update(alignment_id=data["alignment_id"], horizontal_crs=data["horizontal_crs"])
    if kind == "vertical":
        basis["vertical_datum"] = data["vertical_datum"]
    existing = prior or {}
    source = manual if manual is not None else existing
    ref = source.get("standard_id", "")
    rule = {k: rules[k] for k in ("title", "edition", "source", "design_speed_kmh", kind)}
    row = dict(uid=existing.get("uid"), source=item["source"], kind=kind, index=item["index"],
               element=item["element"], anchor=item["anchor"], alignment_id=data["alignment_id"],
               station_id=item["station_id"], face=item["face"], station_m=item["station_m"],
               start_m=item["start_m"], end_m=item["end_m"], geometry=basis, rule=rule,
               standard_id=ref, standard=deepcopy(standards.get(ref, {})), manual=manual,
               reviewed_at=existing.get("reviewed_at", ""), road_type=existing.get("road_type", ""),
               problem=problem)
    for name in FIELDS:
        row[name] = item.get(name)
    for name in CONDITIONS:
        row[name] = source.get(name)
    if not row["uid"]:
        row["uid"] = _id([item["source"], item["anchor"], item["index"], kind])
    if not row["standard"]:
        row.update({k: existing.get(k, "") for k in NOTES})
    return _evaluate(row, prior, rules)


def _junction(rows):
    first = rows[0]
    return (first["station_id"], "both" if len(rows) > 1 else first["face"],
            first["station_m"], first["axis_station_m"])


def _automatic(data, line, sections):
    by_station = defaultdict(list)
    for row in sections:
        by_station[row["station_m"]].append(row)
    for item in elements(data, line):
        s = item["station_m"]
        mark = by_station.get(s)
        if mark:
            sid, face, _, axis = _junction(mark)
        else:
            sid, face, axis = "S" + str(s).removesuffix(".0"), "single", s
        item.update(station_id=sid, face=face)
        if axis != s:
            item.update(axis_station_m=axis, axis_position=_position(line, axis))
        yield item


def _manual(spec, line, mark, group, prior):
    kind, station = spec["kind"], spec["station_id"]
    problem = ""
    if mark:
        _, face, s, axis = _junction(mark)
    else:
        face, s, axis = prior["face"], prior["station_m"], None
        problem = "원래 수동 검토 측점이 현재 단면에 없습니다"
    # 종곡선장은 표기 측점, 원곡선 반경은 실제 측선 위치에서 대조한다.
    target = axis if kind == "radius" else s
    matches = [] if target is None else [r for r in group if r["start_m"] <= target <= r["end_m"]]
    actual = matches[0] if len(matches) == 1 else None
    if not actual:
        problem = problem or "수동 입력과 대응하는 곡선이 없거나 여러 개입니다"
    values = {k: actual[k] if actual else spec.get(k) for k in FIELDS}
    if actual and any(k in spec and values[k] != spec[k] for k in FIELDS):
        problem = problem or "수동 입력값과 현재 선형에서 계산한 값이 다릅니다"
    item = dict(source="manual", element=f"수동 {station}", index=0, anchor=[station, kind],
                station_id=station, face=face, station_m=s, axis_station_m=axis, kind=kind,
                start_m=actual["start_m"] if actual else s, end_m=actual["end_m"] if actual else s,
                location=[_position(line, axis)] if axis is not None else [],
                linked=actual["uid"] if actual else None, **values)
    if actual:
        item["curve"] = actual["geometry"]
    else:
        # 과거의 측점만으로 대상을 특정하지 못하면 같은 종류의 변경 시 보수적으로 보류한다.
        item["candidates"] = _id([r["geometry"] for r in group])
    return item, problem


def _stored(records):
    if not isinstance(records, list):
        raise ValueError("geometry_reviews에 저장된 선형 검토 목록이 필요합니다")
    seen = set()
    for row in records:
        keys = {"uid", "source", "anchor", "index", "kind", "geometry", "standard", "rule",
                "history", "stale", "reason", "manual", "station_id", "station_m", "face",
                "status", "conditions", "reviewed_at", "road_type", "standard_id", *NOTES, *CONDITIONS}
        if (not isinstance(row, dict) or not keys <= row.keys() or not isinstance(row["uid"], str)
                or not row["uid"] or row["uid"] in seen or type(row["stale"]) is not bool
                or not isinstance(row["history"], list) or not isinstance(row["anchor"], list)
                or not isinstance(row["geometry"], dict) or not isinstance(row["standard"], dict)
                or type(row["index"]) is not int
                or any(type(x) not in (float, int, str) for x in row["anchor"])
                or any(not isinstance(row[k], str) for k in ("station_id", "standard_id", "reason",
                                                              "reviewed_at", "road_type", *NOTES))
                or any(row[k] is not None and type(row[k]) not in (float, int) for k in CONDITIONS)
                or any(not isinstance(e, dict) or not isinstance(e.get("reason"), str)
                       or not isinstance(e.get("before"), dict) or "status" not in e["before"]
                       or not isinstance(e.get("after"), dict) for e in row["history"])
                or (row["source"] == "manual" and not isinstance(row["manual"], dict))
                or row["kind"] not in ("radius", "vertical")
                or row["source"] not in ("IP", "DXF", "VPI", "manual")):
            raise ValueError("저장된 선형 검토 이력의 항목과 고유번호를 확인하세요")
        seen.add(row["uid"])
    return records


def review_rows(data, line, sections, previous=None):
    """원본 검토 기록 및 현재 선형을 비교한다. 과거의 판정 문자열은 그대로 신뢰하지 않는다."""
    rules = resource("resources/rules.json")
    standards = {s["standard_id"]: s for s in data.get("standards", [])}
    old = _stored(data.get("geometry_reviews", []) if previous is None else previous)
    result, used = [], {r["uid"] for r in old}
    current = list(_automatic(data, line, sections))
    for item, prior in _matching(current, [r for r in old if r["source"] != "manual"]):
        row = _record(item, prior, data, rules, standards)
        while prior is None and row["uid"] in used:
            row["uid"] = _id([row["uid"], "신설"])
        used.add(row["uid"])
        result.append(row)
    groups = {k: [r for r in result if r["kind"] == k] for k in ("radius", "vertical")}
    marks = defaultdict(list)
    for row in sections:
        marks[row["station_id"]].append(row)
    manual = {(r["station_id"], r["kind"]): r for r in old if r["source"] == "manual"}
    specs = {}
    for spec in data.get("geometry_checks", []):
        key = spec["station_id"], spec["kind"]
        if (key in specs or spec["alignment_id"] != data["alignment_id"]
                or key[0] not in marks and key not in manual):
            raise ValueError(f"수동 기하 검토 대상이 없거나 중복됩니다. {key}")
        specs[key] = spec
    for key, old_row in manual.items():
        if old_row["stale"]:
            specs.setdefault(key, old_row["manual"])
    # 새 판의 활성 목록에서는 보류 항목을 빼므로 원래 순서대로 다시 끼워 넣는다.
    for key in dict.fromkeys([*manual, *specs]):
        if key not in specs:
            continue
        spec = specs[key]
        prior = manual.get(key)
        item, problem = _manual(spec, line, marks[key[0]], groups[key[1]], prior)
        result.append(_record(item, prior, data, rules, standards, manual=deepcopy(spec), problem=problem))
    return result


def confirm(rows, uid, standard, road_type, speed, superelevation, timestamp):
    """확인한 항목 한 건을 갱신한다. 연결된 수동 조건도 같은 실제 수치로 맞춘다."""
    target = next((i for i, row in enumerate(rows) if row["uid"] == uid), None)
    if target is None:
        raise ValueError("검토할 선형 요소를 다시 선택하세요")
    old = rows[target]
    if old["source"] == "manual" and (not old["geometry"]["linked"] or not old["geometry"]["location"]):
        raise ValueError("현재 곡선과 대응이 분명한 수동 항목만 갱신할 수 있습니다")
    row = deepcopy(old)
    row.update(standard=standard, standard_id=standard["standard_id"], road_type=road_type,
               design_speed_kmh=speed, max_superelevation_pct=superelevation, reviewed_at=timestamp,
               problem="")
    if row["manual"]:
        row["manual"] = {k: row[k] for k in ("alignment_id", "kind", "station_id", "standard_id",
                                            *FIELDS, *CONDITIONS) if row[k] is not None}
    rows[target] = _evaluate(row, old, resource("resources/rules.json"), rechecked=True)


def changes(before, after):
    """판 사이에 신설·삭제된 항목까지 보존한다."""
    first = {r["uid"]: r for r in before}
    last = {r["uid"]: r for r in after}
    records = []
    for uid in dict.fromkeys([*first, *last]):
        a, b = first.get(uid), last.get(uid)
        if a == b:
            continue
        reason = ("신설" if not a else "삭제" if not b else b["reason"] or
                  ("담당자 확인" if a["reviewed_at"] != b["reviewed_at"] else "표시 변경"))
        records.append(dict(uid=uid, reason=reason, before=a, after=b))
    return records
