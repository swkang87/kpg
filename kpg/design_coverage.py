"""지형 TIN과 공종별 측선의 연속 교집합을 평가한다. 검증점은 지형에 넣지 않는다."""
from itertools import pairwise
from math import fsum, hypot, isclose, ulp
from pathlib import Path
from statistics import median

import numpy as np
from scipy.spatial import cKDTree
import shapely

from designcore.geometry import number
from designcore.project import parse_json
from . import __version__, tin, terrain_link, terrain_span
from .design_ground import _known
from .design_road import _fields, _label, _positive
from .design_task import _file, _publish, _save, _verify_inputs
from .design_terrain import _chord, _height
from .report import sha256, write_csv


CENTER = "중심"
_ROLES = ("reference", "survey", "independent")


def _numeric(x, title):
    if abs(number(x, title)) > 1e8:
        raise ValueError(f"{title} 값의 범위를 확인하세요")
    return float(x)


def _validate(p):
    _fields(p, "format alignment_id horizontal_crs vertical_datum max_edges_m max_slope_deg stations",
            "points terrain text_verified center_half_m block_m min_independent breaklines warn_edge_m review_m")
    if p["format"] != "KPG-coverage/1":
        raise ValueError("KPG-coverage/1 지형 피복 입력이 필요합니다")
    _label(p["alignment_id"], "노선")
    if ("points" in p) == ("terrain" in p) or "terrain" in p and "breaklines" in p:
        raise ValueError("절점 CSV 또는 설계 삼각망 하나를 선택하세요. 제약선은 지형에 저장한 값을 사용합니다")
    if "points" in p and (not isinstance(p["points"], str) or not p["points"].strip()):
        raise ValueError("지형 CSV 경로를 지정하세요")
    for field in ("horizontal_crs", "vertical_datum"):
        if not isinstance(p[field], str):
            raise ValueError("평면 및 표고 기준을 확인하세요")
    if _positive(p["max_slope_deg"], "최대 경사") >= 90:
        raise ValueError("최대 경사각은 90도 미만이어야 합니다")
    edges = p["max_edges_m"]
    if not isinstance(edges, list) or not 1 <= len(edges) <= 12:
        raise ValueError("최대변 조건을 1~12개 지정하세요")
    if len({_positive(e, "최대변") for e in edges}) != len(edges):
        raise ValueError("최대변 조건이 중복됩니다")
    for key in ("block_m", "warn_edge_m", "review_m"):
        if key in p:
            _positive(p[key], key)
    if type(p.get("text_verified", False)) is not bool:
        raise ValueError("문자 확인 여부는 참·거짓으로 입력하세요")
    count = p.get("min_independent", 1)
    if type(count) is not int or count < 1:
        raise ValueError("최소 독립점 수는 양의 정수여야 합니다")
    half = _numeric(p.get("center_half_m", 0), "중심 반폭")
    if half < 0:
        raise ValueError("중심 반폭은 음수일 수 없습니다")
    stations = p["stations"]
    if not isinstance(stations, list) or not stations:
        raise ValueError("측점 목록을 지정하세요")
    names, items = set(), [CENTER]
    previous = None
    for station in stations:
        _fields(station, "station_id station_m e_m n_m right_e right_n surface widths",
                "checks step_suspected slope_intersected")
        key = _label(station["station_id"], "측점 ID")
        _label(station["surface"], "지표 유형")
        for name in ("station_m", "e_m", "n_m", "right_e", "right_n"):
            _numeric(station[name], name)
        if key in names or (previous is not None and station["station_m"] <= previous):
            raise ValueError("고유 측점마다 한 행씩 누가거리 오름차순으로 지정하세요")
        previous = station["station_m"]
        names.add(key)
        if not isclose(hypot(station["right_e"], station["right_n"]), 1, rel_tol=1e-9):
            raise ValueError("우측 방향은 길이 1인 벡터여야 합니다")
        for flag in ("step_suspected", "slope_intersected"):
            if flag in station and type(station[flag]) is not bool:
                raise ValueError(f"{flag}에는 참 또는 거짓을 지정하세요")
        if not isinstance(station["widths"], dict) or CENTER in station["widths"]:
            raise ValueError("너비는 중심을 제외한 공종별 객체로 입력하세요")
        for item, span in station["widths"].items():
            _label(item, "공종")
            if item not in items:
                items.append(item)
            if span is not None and (not isinstance(span, list) or len(span) != 2 or
                                    _numeric(span[0], "좌측") >= _numeric(span[1], "우측")):
                raise ValueError("필요 폭은 좌우 횡거리를 오름차순으로 지정하세요")
        if not isinstance(station.get("checks", []), list):
            raise ValueError("검사점은 목록으로 지정하세요")
        for check in station.get("checks", []):
            _fields(check, "offset_m z_m role", "surface vertical_datum")
            if check["role"] not in _ROLES:
                raise ValueError("검사점은 reference, survey, independent 중 하나로 구분하세요")
            _numeric(check["offset_m"], "검사 횡거리")
            _numeric(check["z_m"], "검사 표고")
            _label(check.get("surface", station["surface"]), "지표 유형")
    if len(items) > 12 or len(edges)*sum(1+len(s["widths"])+len(s.get("checks", [])) for s in stations) > 150_000:
        raise ValueError("공종 수 또는 피복 검사 행이 많습니다. 노선이나 검사 조건을 나누세요")
    return items


def _crossings(mesh, tree, station, left, right):
    """측선의 연속 교집합을 구한다. 유효 폭을 확인할 때 등간격 표본을 사용하지 않는다."""
    e, n = station["e_m"], station["n_m"]
    u, v = station["right_e"], station["right_n"]
    tol = 4*max(map(ulp, (e, n, left, right)))
    x, y = e+u*left, n+v*left
    a, b = e+u*right, n+v*right
    box = shapely.box(min(x, a)-tol, min(y, b)-tol, max(x, a)+tol, max(y, b)+tol)
    indices = tree.query(box)
    indices = indices[mesh.accepted[indices]]
    ids, inverse = np.unique(mesh.triangles[indices], return_inverse=True)
    x, y, z = mesh.xyz[ids].T
    x, y = x-e, y-n
    off, dist = x*u+y*v, y*u-x*v
    dist[np.abs(dist) <= tol] = 0
    vertices = np.column_stack((off, dist, z))[inverse.reshape(-1, 3)]
    d = vertices[:, :, 1]
    mask = (d.min(axis=1) <= 0) & (d.max(axis=1) >= 0)
    hits = []
    for i, face in zip(indices[mask], vertices[mask].tolist()):
        pair = _chord(face)
        if pair is None:  # 경계의 꼭짓점 하나에 접한 경우, 점 표고만 확인할 수 있다.
            point = next((x, z) for x, y, z in face if y == 0)
            pair = point, point
        hits.append((*pair, float(mesh.longest[i]), float(mesh.slope[i])))
    return sorted(hits), tol


def _height_at(hits, x, tol):
    for a, b, _, _ in hits:
        if a[0]-tol <= x <= b[0]+tol:
            return _height(a, b, x)


def _coverage(hits, span, tol):
    if span is None:
        return dict(left_m=None, right_m=None, required_m=None, covered=False, valid_m=None, rate_pct=None,
                    left_missing_m=None, right_missing_m=None, internal_missing_m=None, gaps=[], longest_m=None,
                    continuous_m=None, continuous_rate_pct=None)
    left, right = span
    width = right-left
    if width and width <= 2*tol:
        raise ValueError("좌표 정밀도에 비해 필요한 폭이 너무 좁습니다")
    # 시작·끝의 수치 오차만 허용하며, 두 유효면 사이의 실제 결측은 아무리 짧아도 합치지 않는다.
    cursor, gaps, longest = left, [], 0.
    for a, b, edge, _ in hits:
        lo, hi = a[0], b[0]
        if hi < left-tol or lo > right+tol:
            continue
        if not width:
            longest = edge
            break
        if hi <= cursor or lo >= right or lo == hi:
            continue
        if lo > cursor and not (cursor == left and lo-left <= tol):
            gaps.append([cursor, lo])
        longest = max(longest, edge)
        cursor = hi
        if cursor >= right-tol:
            break
    if not width and not longest:
        gaps.append([left, right])
    elif cursor < right-tol:
        gaps.append([cursor, right])
    missing = fsum(b-a for a, b in gaps)
    valid = max(0., width-missing)
    # 중심을 포함하면 그 성분만, 편측 띠는 중심에 가까운 쪽 끝부터 끊기지 않은 폭만 표시한다.
    anchor = max(left, min(0., right))
    continuous = max((b-a for a, b in zip([left]+[x[1] for x in gaps], [x[0] for x in gaps]+[right])
                      if a <= anchor <= b), default=0.)
    return dict(left_m=left, right_m=right, required_m=width, valid_m=valid, covered=not gaps,
                rate_pct=100*valid/width if width else (0 if gaps else 100),
                continuous_m=continuous, continuous_rate_pct=100*continuous/width if width else (0 if gaps else 100),
                left_missing_m=fsum(min(0, b)-min(0, a) for a, b in gaps),
                right_missing_m=fsum(max(0, b)-max(0, a) for a, b in gaps),
                internal_missing_m=fsum(b-a for a, b in gaps if a > left and b < right),
                gaps=gaps, longest_m=longest or None)


def _checks(p, s, hits, tol, edge):
    rows = []
    for c in s.get("checks", []):
        x = c["offset_m"]
        z = _height_at(hits, x, tol)
        datum = p["vertical_datum"]
        same = _known(datum) and _known(p["horizontal_crs"]) and c.get("vertical_datum", datum) == datum
        rows.append(dict(station_id=s["station_id"], station_m=s["station_m"], max_edge_m=edge,
                         role=c["role"], surface=c.get("surface", s["surface"]), offset_m=x,
                         e_m=s["e_m"]+s["right_e"]*x, n_m=s["n_m"]+s["right_n"]*x,
                         z_m=c["z_m"], tin_z_m=z, delta_m=z-c["z_m"] if same and z is not None else None,
                         same_datum=same))
    return rows


def _rate(p, station, row, checks, blocked):
    stop, review = [], []
    if not row["covered"]:
        stop.append("필요 폭 미확인" if row["required_m"] is None else
                    "측선 내부 결측" if row["internal_missing_m"] else "지형 피복 부족")
    if not station.get("slope_intersected", True):
        stop.append("사면 미교차")
    if not _known(p["vertical_datum"]) or not _known(p["horizontal_crs"]) or any(not c["same_datum"] for c in checks):
        stop.append("좌표계 또는 표고 기준 미확인")
    if blocked:
        stop.append("표고차 중앙값 차단 기준 도달")
    if not p.get("text_verified", False):
        review.append("표고 대응 미확인")
    if station.get("step_suspected"):
        review.append("단차 확인 필요")
    if (row["longest_m"] or 0) > p.get("warn_edge_m", float("inf")):
        review.append("긴 보간")
    inside = [c for c in checks if row["left_m"] is not None and row["left_m"] <= c["offset_m"] <= row["right_m"]]
    count = sum(c["role"] == "independent" and c["delta_m"] is not None for c in inside)
    if count < p.get("min_independent", 1):
        review.append("독립점 부족")
    if any(c["delta_m"] is not None and abs(c["delta_m"]) >= p.get("review_m", p.get("block_m", 5)) for c in inside):
        review.append("표고차 확인")
    row.update(independent_count=count, status="hold" if stop else "review" if review else "covered",
               reason=" / ".join(stop+review))


def _span(leg, a, b, index, allowed):
    leg.update(missing_m2=None, missing_wkt=None)
    if a["station_m"] == b["station_m"] or None in (a["left_m"], b["left_m"]):
        return
    def xy(row, key):
        t = row[key]
        return row["e_m"]+t*row["right_e"], row["n_m"]+t*row["right_n"]
    poly = shapely.Polygon([xy(a, "left_m"), xy(b, "left_m"), xy(b, "right_m"), xy(a, "right_m")])
    if a["required_m"] == b["required_m"] == 0:
        return
    result = index.inspect(poly, allowed=allowed)
    leg.update(missing_m2=result["missing_m2"], missing_wkt=result["missing_wkt"])
    if result["blocked"]:
        leg.update(connected=False, blocked=True, reason=" / ".join(filter(None,[leg["reason"],result["reason"]])))


def _evaluate(p, items, mesh):
    tree = shapely.STRtree(shapely.linestrings(mesh.xyz[mesh.triangles, :2]))
    half = p.get("center_half_m", 0)
    rows, checks, intervals, summary, survey, statistics = [], [], [], [], [], []
    by_edge = {edge: [] for edge in p["max_edges_m"]}
    for s in p["stations"]:
        spans = {CENTER: [-half, half], **s["widths"]}
        points = [x for bounds in spans.values() if bounds for x in bounds]+[c["offset_m"] for c in s.get("checks", [])]
        hits, tol = _crossings(mesh, tree, s, min(points), max(points))
        for edge, batch in by_edge.items():
            selected = [h for h in hits if h[2] <= edge+mesh.tolerance and h[3] <= p["max_slope_deg"]+1e-10]
            observed = _checks(p, s, selected, tol, edge)
            checks.extend(observed)
            center = _height_at(selected, 0., tol)
            results = {}
            for item, bounds in spans.items():
                results[item] = dict(max_edge_m=edge, work_item=item, station_id=s["station_id"], station_m=s["station_m"],
                                     surface=s["surface"], center_z_m=center, e_m=s["e_m"], n_m=s["n_m"],
                                     right_e=s["right_e"], right_n=s["right_n"], **_coverage(selected, bounds, tol))
            batch.append((s, results, observed))
    index = terrain_span.SurfaceIndex(mesh) if mesh.link else None
    for edge, batch in by_edge.items():
        allowed = (mesh.longest <= edge+mesh.tolerance) & (mesh.slope <= p["max_slope_deg"]+1e-10)
        blocked = False
        for role in _ROLES:
            group = [c for _, _, observed in batch for c in observed if c["role"] == role]
            values = [c["delta_m"] for c in group if c["delta_m"] is not None]
            bias = median(values) if values else None
            block = bias is not None and abs(bias) >= p.get("block_m", 5)
            blocked |= block
            statistics.append(dict(max_edge_m=edge, role=role, total=len(group), valid=len(values), median_m=bias, blocked=block))
        for s, results, observed in batch:
            for row in results.values():
                _rate(p, s, row, observed, blocked)
                rows.append(row)
                if row["status"] != "covered":
                    for a, b in row["gaps"] or [(row["left_m"], row["right_m"])]:
                        survey.append(dict(max_edge_m=edge, work_item=row["work_item"], station_id=s["station_id"],
                            station_m=s["station_m"], surface=s["surface"], status=row["status"], start_offset_m=a,
                            end_offset_m=b, missing_m=b-a if row["gaps"] else None, reason=row["reason"],
                            start_e_m=None if a is None else s["e_m"]+s["right_e"]*a,
                            start_n_m=None if a is None else s["n_m"]+s["right_n"]*a,
                            end_e_m=None if b is None else s["e_m"]+s["right_e"]*b,
                            end_n_m=None if b is None else s["n_m"]+s["right_n"]*b,
                            action="양 끝 및 꺾임점 표고 측량" if row["gaps"] else "측선, 표고 기준과 독립점 확인"))
        for item in items:
            applicable = [data[item] for _, data, _ in batch if item in data]
            legs = []
            for (_, left, _), (_, right, _) in pairwise(batch):
                if item not in left or item not in right:
                    continue
                a, b = left[item], right[item]
                legs.append(dict(max_edge_m=edge, work_item=item, start_id=a["station_id"], end_id=b["station_id"],
                                 start_m=a["station_m"], end_m=b["station_m"], connected=a["covered"] and b["covered"],
                                 blocked=a["status"] != "covered" or b["status"] != "covered",
                                 reason=" / ".join(dict.fromkeys([x for x in [a["reason"], b["reason"]] if x]))))
                if index:
                    _span(legs[-1], a, b, index, allowed)
            intervals.extend(legs)
            good = sum(row["covered"] for row in applicable)
            summary.append(dict(max_edge_m=edge, work_item=item, covered=good, total=len(applicable),
                                rate_pct=100*good/len(applicable), connected=sum(leg["connected"] for leg in legs),
                                intervals=len(legs), blocked=sum(leg["blocked"] for leg in legs),
                                hold=sum(r["status"] == "hold" for r in applicable),
                                review=sum(r["status"] == "review" for r in applicable),
                                excluded=[s["station_id"] for s, data, _ in batch if item not in data]))
    for records in (summary, rows, intervals, checks, survey, statistics):
        for record in records:
            record["alignment_id"] = p["alignment_id"]
    return dict(summary=summary, rows=rows, checks=checks, intervals=intervals, survey=survey, statistics=statistics,
                messages=["보완측량 또는 검토가 필요한 측점이 있습니다."] if survey else [])


def _independence(p, mesh):
    points = [(s["e_m"]+s["right_e"]*c["offset_m"], s["n_m"]+s["right_n"]*c["offset_m"])
              for s in p["stations"] for c in s.get("checks", []) if c["role"] == "independent"]
    if points and (np.min(cKDTree(mesh.xyz[:, :2]).query(points)[0]) <= mesh.tolerance or
                   np.min(cKDTree(points).query(points, k=2)[0][:, 1]) <= mesh.tolerance):
        raise ValueError("독립 검사점의 위치가 삼각망 절점 또는 다른 독립 검사점과 중복됩니다")


def run(path: Path, output: Path):
    path = _file(path)
    if path.stat().st_size > 32*1024**2:
        raise ValueError("지형 피복 JSON은 32 MiB 이하여야 합니다")
    tracked = {path: sha256(path)}
    p = parse_json(path.read_text(encoding="utf-8-sig"))
    items = _validate(p)
    if "terrain" in p:
        from .design_road import _source
        points, _ = _source(path.parent, p["terrain"], tracked)
        nodes, mesh, _ = terrain_link.read(points, p["terrain"], dict(p, length_unit="m"))
    else:
        points = _file(path.parent / p["points"])
        tracked[points] = sha256(points)
        nodes = tin._csv(points, tin.MAX_NODES, None)
        xyz = np.asarray(list(nodes.values()), dtype=float)
        tin._validate_mesh_points(None, xyz)
        # 한 번 만든 동일한 TIN에서 최대변과 경사 조건만 따로 적용한다. 유효면 0개도 결과로 남긴다.
        mesh = tin.triangulate(xyz, tin._index_lines(p.get("breaklines", []), nodes), 1e10, 90)
    _independence(p, mesh)
    result = _evaluate(p, items, mesh)
    if any(leg.get("missing_m2") for leg in result["intervals"]):
        result["messages"].append("측선 사이에 지형 결측이 있습니다. intervals.csv의 결측 경계를 확인하세요.")
    result.update(format="KPG-coverage-result/1", version=__version__, alignment_id=p["alignment_id"],
                  project_sha256=tracked[path], points_sha256=tracked[points], point_count=len(nodes),
                  horizontal_crs=p["horizontal_crs"], vertical_datum=p["vertical_datum"],
                  min_independent=p.get("min_independent", 1), text_verified=p.get("text_verified", False),
                  warn_edge_m=p.get("warn_edge_m"), review_m=p.get("review_m", p.get("block_m", 5)),
                  max_slope_deg=p["max_slope_deg"], center_half_m=p.get("center_half_m", 0), block_m=p.get("block_m", 5))

    def publish(folder):
        from .design_coverage_plot import render
        result["status"] = "review" if result["messages"] else "calculated"
        render(folder / "coverage.png", p, result)
        _save(folder / "coverage.json", result)
        for key, name, empty in (("summary", "summary", ()), ("rows", "coverage", ()),
                                 ("intervals", "intervals", ["max_edge_m", "work_item", "start_id", "end_id"]),
                                 ("checks", "checks", ["station_id", "station_m", "role", "delta_m"]),
                                 ("survey", "survey", ["station_id", "work_item", "reason"]),
                                 ("statistics", "statistics", ())):
            values = result[key]
            write_csv(folder / (name+".csv"), list(values[0]) if values else empty, values)
        _verify_inputs(tracked)
        return result

    return _publish(output, "design-coverage", publish)


def command(args):
    folder, result = run(args.project, args.output)
    print(f"지형 피복 결과 {folder}")
    for row in result["summary"]:
        print(f"최대변 {row['max_edge_m']} m  {row['work_item']}  {row['covered']}/{row['total']}곳")
    return 3 if result["messages"] else 0
