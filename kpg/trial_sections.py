"""보관한 기준 단면과 제출 단면의 실좌표, 방향 및 횡단선 비교."""
from math import atan2, degrees, dist, hypot

from designcore.geometry import _line
from designcore.model import Point
from .design_overlay import _areas, _pair
from .design_road import _fields
from .trial_compare import _number


def _ends(row):
    x, y, dx, dy = (_number(row[k]) for k in ("e_m", "n_m", "right_e", "right_n"))
    if abs(hypot(dx, dy)-1) > 1e-8:
        raise ValueError("측선의 오른쪽 단위 법선을 확인하세요")
    return [(x+dx*t, y+dy*t) for t in (row["design"][0][0], row["design"][-1][0])]


def _spans(row, key):
    points = row.get(key)
    if not points:
        return []
    if (not isinstance(points, list) or any(not isinstance(p, list) or len(p) != 2 for p in points)):
        raise ValueError("기준 단면은 횡거리와 표고의 쌍이어야 합니다")
    return _line(tuple(Point(_number(x), _number(z)) for x, z in points), key)[0]


def _one(row, ref, limits):
    lines, stats, reasons = {}, {}, []
    for role in ("ground", "design", "stripped"):
        if role == "stripped" and not (ref.get(role) or row.get(role) != row.get("ground") and "stripped" in row):
            continue
        a, b = _spans(row, role), _spans(ref, role)
        stats[role] = metrics = _pair(a, b)
        if "max_abs_dz_m" not in metrics:
            reasons.append(role+" 공통폭 미확인")
            continue
        if (metrics["max_abs_dz_m"] > limits["height_m"]
                or abs(metrics.get("delta_step_m", 0)) > limits["step_m"]):
            reasons.append(role+" 표고·단차 차이")
        for side in ("left_m", "right_m"):
            delta = metrics["road_"+side] - metrics["ref_"+side]
            metrics["delta_"+side] = delta
            if abs(delta) > limits["endpoint_m"]:
                reasons.append(role+" 외측 경계 차이")
        if role != "stripped":
            lines[role], lines["ref_"+role] = a, b
    if len(lines) == 4:
        stats.update(_areas(lines))
        if "delta_cut_m2" not in stats or max(abs(stats[k]) for k in ("delta_cut_m2", "delta_fill_m2")) > limits["area_m2"]:
            reasons.append("공통폭 단면적 차이 또는 미산정")
        stats["left_distance_m"], stats["right_distance_m"] = [
            dist(a, b) for a, b in zip(_ends(row), _ends(ref), strict=True)]
        x, y = row["right_e"], row["right_n"]
        a, b = ref["right_e"], ref["right_n"]
        stats["direction_deg"] = degrees(abs(atan2(x*b-y*a, x*a+y*b)))
        if (max(stats["left_distance_m"], stats["right_distance_m"]) > limits["endpoint_m"]
                or stats["direction_deg"] > limits["direction_deg"]):
            reasons.append("측선 실좌표·방향 불일치")
    return dict(**stats, holds=list(dict.fromkeys(reasons)))


def compare(data, reference, limits):
    _fields(limits, "endpoint_m direction_deg height_m step_m area_m2")
    if any(_number(v) < 0 for v in limits.values()):
        raise ValueError("단면 허용값은 음수일 수 없습니다")
    _fields(reference, "horizontal_crs vertical_datum length_unit sections")
    if any(reference[k] != data["input"][k] for k in ("horizontal_crs", "vertical_datum", "length_unit")):
        raise ValueError("기준 횡단과 설계의 좌표계·표고·단위 불일치")
    index = {}
    if not isinstance(reference["sections"], list):
        raise ValueError("기준 횡단 목록을 확인하세요")
    for r in reference["sections"]:
        _fields(r, "line station_m face e_m n_m right_e right_n ground design", "stripped")
        key = r["line"], _number(r["station_m"]), r["face"]
        if not isinstance(r["line"], str) or r["face"] not in ("single", "before", "after") or key in index:
            raise ValueError("기준 횡단 식별자와 중복을 확인하세요")
        index[key] = r
    results = []
    for r in data.get("sections", data.get("rows")):
        line = r.get("block_id", data["input"].get("alignment_id"))
        ref = index.pop((line, r["station_m"], r["face"]), None)
        if not ref or r.get("issue"):
            values = dict(holds=["기준 횡단 없음" if not ref else r["issue"]])
        else:
            values = _one(r, ref, limits)
        for key, section in (("computed", r), ("reference", ref or {})):
            values[key] = {role: section[role] for role in ("ground", "design", "stripped") if section.get(role)}
        results.append(dict(line=line, station_m=r["station_m"], face=r["face"], **values))
    for line, s, face in index:
        results.append(dict(line=line, station_m=s, face=face, holds=["KPG 단면 없음"]))
    return results
