"""횡단의 포장 가장자리와 실제 사면 교점을 평면선형의 동·북 좌표로 옮긴다."""
from bisect import bisect_left, bisect_right
from itertools import pairwise
from math import ceil, dist, isfinite, pi, sqrt, tan


_SIDES = (("left", 0, -1), ("right", -1, 1))
_PATHS = {"left_edge": "좌측 포장 끝", "right_edge": "우측 포장 끝",
          "left_toe": "좌측 사면 끝", "right_toe": "우측 사면 끝"}


def _xy(position, offset=0.):
    point = (position.e_m + position.right_e*offset, position.n_m + position.right_n*offset)
    if not all(map(isfinite, point)):
        raise ValueError("계획평면도 좌표의 계산 범위를 초과했습니다")
    return point


def _on_ground(tip, ground):
    x, z = tip
    for (a, u), (b, v) in pairwise(ground):
        if a <= x <= b:
            if a == b:
                if min(u, v)-1e-7 <= z <= max(u, v)+1e-7:
                    return True
            elif abs(u+(v-u)*(x-a)/(b-a)-z) <= 1e-7:
                return True
    return False


def _station(row, line, templates, issues):
    pos = line.at(row["axis_station_m"])
    label = row["sheet_label"]
    if not (dist(_xy(pos), (row["e_m"], row["n_m"])) <= 1e-7 and
            dist((pos.right_e, pos.right_n), (row["right_e"], row["right_n"])) <= 1e-9):
        raise ValueError(f"{label} 횡단 위치나 우측 방향이 평면선형과 다릅니다")
    item = dict(sheet_id=row["sheet_id"], sheet_label=label, face=row["face"],
                center=_xy(pos), axis_station_m=pos.station_m)
    edges = templates[row["template"]].get("edges", {})
    if row["issue"]:
        issues.append(f"{label} 사면 끝선 보류. {row['issue']}")
    for side, index, sign in _SIDES:
        edge = sign * row[f"{side}_width_m"]
        item[f"{side}_edge_m"] = edge
        item[f"{side}_edge"] = _xy(pos, edge)
        if item[f"{side}_edge"] == item["center"]:
            raise ValueError(f"{label} 포장 가장자리와 중심의 좌표를 구분할 수 없습니다")
        # 고정 구조물의 끝, 미교차 때 돌려받은 기본 토공선 끝은 사면 끝점이 아니다.
        toe = None
        if not row["issue"] and "ledger" in row:
            tip = row["design"][index]
            if sign*(tip[0]-edge) >= 0 and _on_ground(tip, row["stripped"]):
                toe = tip[0]
            else:
                issues.append(f"{label} {_PATHS[side+'_toe']} 지반 교점 미확인. 연결 보류")
        elif not row["issue"] and "slope" in edges.get(side, {}):
            if not row["design"] or not row["stripped"]:
                raise ValueError(f"{label} 사면 교점 검토에 필요한 횡단이 없습니다")
            tip = row["design"][index]
            if not dist(tip, row["stripped"][index]) <= 1e-7:
                raise ValueError(f"{label} 사면 끝점과 철거 반영 지반이 일치하지 않습니다")
            toe = tip[0]
            if sign * (toe-edge) < 0:
                raise ValueError(f"{label} 사면 끝점이 포장 폭 안에 있습니다")
        item[f"{side}_toe_m"] = toe
        item[f"{side}_toe"] = _xy(pos, toe) if toe is not None else None
    return item


def _pieces(line, stations):
    """원곡선과 DXF 절점을 포함한다. 실제 측선 위치가 표기 측점과 달라도 보존한다."""
    marks = set(getattr(line, "corner_stations", ()))
    for curve in line.curves:
        marks.update((curve.bc_m, curve.ec_m))
        if hasattr(curve, "ts_m"):
            marks.update((curve.ts_m, curve.st_m))
    marks = sorted(marks)
    starts = [curve.bc_m for curve in line.curves]
    for first, last in pairwise(stations):
        a, b = first["axis_station_m"], last["axis_station_m"]
        if (first["face"], last["face"]) == ("before", "after"):
            if a != b:
                raise ValueError("같은 측점 직전·직후의 실제 측선 위치가 다릅니다")
            yield first, last, []
            continue
        if b <= a:
            raise ValueError("실제 측선 위치는 같은 측점 직전·직후 외에는 증가해야 합니다")
        inner = marks[bisect_right(marks, a):bisect_left(marks, b)]
        parts = []
        for x, y in pairwise([a, *inner, b]):
            i = bisect_right(starts, x)-1
            curve = None
            for c in line.curves[max(i, 0):i+2]:
                if getattr(c, "ts_m", c.bc_m) <= x and y <= getattr(c, "st_m", c.ec_m):
                    curve = c
                    break
            parts.append((x, y, curve))
        yield first, last, parts


def _offset(first, last, key, station):
    start, end = first["axis_station_m"], last["axis_station_m"]
    t = (station-start)/(end-start)
    a, b = first[key+"_m"], last[key+"_m"]
    return a + (b-a)*t


def geometry(rows, line, templates):
    """도곽은 원곡선을 현으로 표시하고, 실좌표 DXF용 중심선에는 원호 벌지를 보존한다."""
    issues = []
    stations = [_station(row, line, templates, issues) for row in rows]
    if len(stations) < 2:
        raise ValueError("계획평면도에는 두 단면 이상 필요합니다")
    segments, cad = [], []
    budget = 100_000
    for first, last, parts in _pieces(line, stations):
        segment = {key: [] for key in ("axis", *_PATHS)}
        segments.append(segment)
        if not parts:
            continue
        paths = [k for k in _PATHS if first[k] is not None and last[k] is not None]
        # 폭이 안쪽 곡선 반지름에 이르면 법선이 교차한다. 뒤집힌 경계선을 그리지 않는다.
        for x, y, curve in parts:
            if curve:
                for key in paths.copy():
                    if key.startswith(curve.direction) and any(
                            abs(_offset(first, last, key, s)) >= curve.radius_m for s in (x, y)):
                        paths.remove(key)
                        issues.append(f"{first['sheet_label']}~{last['sheet_label']} {_PATHS[key]} 연결 보류. "
                                      "내측 횡거리가 원곡선 반지름 이상입니다")
        for x, y, curve in parts:
            angle, count = 0., 1
            spiral = curve and (x < curve.bc_m or y > curve.ec_m)
            if spiral:
                # 완화곡선의 최대 곡률과 곡률 변화율로 가변 폭 경계의 현 오차를 1 mm로 제한한다.
                k, dk = 1/curve.radius_m, 1/curve.spiral_a_m**2
                bound = k
                for key in paths:
                    a, b = (_offset(first, last, key, s) for s in (x, y))
                    bound = max(bound, k + (k*k+dk)*max(abs(a), abs(b)) + 2*k*abs(b-a)/(y-x))
                count = max(1, ceil((y-x)*sqrt(bound/.008)))
            elif curve:
                angle = (y-x)/curve.radius_m * (1 if curve.direction == "left" else -1)
                # 선형 가변 반경 r의 현 오차는 (max |r| + 2 |dr/dθ|) Δθ²/8 이하다.
                # 중심선 외에 포장 끝과 사면 끝까지 1 mm, 최대 각도 2도로 제한한다.
                bound = curve.radius_m
                for key in paths:
                    a, b = (_offset(first, last, key, s) for s in (x, y))
                    bound = max(bound, curve.radius_m + max(abs(a), abs(b)) + 2*abs(b-a)/abs(angle))
                count = max(1, ceil(abs(angle) / min(pi/90, sqrt(.008/bound))))
            budget -= count
            if budget < 0:
                raise ValueError("평면선형 표시 구간이 10만 개를 넘습니다. 범위를 나누세요")
            if not spiral:
                cad.append((*_xy(line.at(x)), tan(angle/4)))
            for i in range(count):
                s = x+(y-x)*i/count
                p = line.at(s)
                if spiral:
                    cad.append((*_xy(p), 0.))
                segment["axis"].append(_xy(p))
                # 단면 사이 횡거리는 도면 표시용으로만 보간한다. 수량 계산에는 사용하지 않는다.
                for key in paths:
                    segment[key].append(_xy(p, _offset(first, last, key, s)))
        segment["axis"].append(last["center"])
        for key in paths:
            segment[key].append(last[key])
    if not cad:
        raise ValueError("계획평면도에 길이가 있는 구간이 없습니다")
    cad.append((*stations[-1]["center"], 0.))
    return dict(stations=stations, segments=segments, issues=issues, axis_cad=cad)
