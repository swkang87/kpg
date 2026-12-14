"""선택한 두 측선 사이의 지반 대조. 같은 관측의 중복과 구간 밖 물량을 제외한다."""
from collections import defaultdict
from math import fsum, hypot

from scipy.spatial import cKDTree

from .design_ground_stats import SURFACES
from .ground_review import statistics
from .tin_mesh import check


def section_name(row):
    face = {"before": "직전", "after": "직후", "single": ""}[row["face"]]
    return f'{row["station_m"]:.12g} m {face}'.strip()


def _nearby(row, tree, points):
    if tree is None:
        return ()
    radius = max(abs(row["design"][i][0]) for i in (0, -1))
    indices = tree.query_ball_point((row["e_m"], row["n_m"]), hypot(radius, 1e-6)+1e-8)
    return (points[i] for i in sorted(indices))


def _count_once(details):
    groups = defaultdict(list)
    for item in details:
        for p in item["samples"]:
            groups[p["id"]].append((item, p))
    for hits in groups.values():
        if len(hits) < 2:
            continue
        # 같은 방향의 전후 단면은 한 번만 센다. 교차 측선에는 귀속을 추측하지 않는다.
        frames = {(i["station_m"], i["e_m"], i["n_m"], i["right_e"], i["right_n"])
                  for i, _ in hits}
        same = len(frames) == 1
        if same:
            hits.sort(key=lambda h: not h[1]["common"])
        for _, p in (hits[1:] if same else hits):
            p["common"] = False
            p["hold"] = "전후 중복" if same else "측선 중복 확인"
    return groups


def _surface_stats(points):
    stats = {r["surface"]: r for r in statistics(points)}
    result = []
    for name in SURFACES:
        rows = [r for r in points if r["surface"] == name]
        record = stats.get(name, dict(surface=name, count=0))
        record.update(total=len(rows), tin_missing=sum(r["tin_m"] is None for r in rows),
                      dxf_missing=sum(r["dxf_m"] is None for r in rows),
                      held=sum(bool(r.get("hold")) for r in rows))
        result.append(record)
    return result


def compare(engine, rows, first, last, ref, points=(), cancel=None):
    if not 0 <= first <= last < len(rows):
        raise ValueError("시작 측선부터 끝 측선까지 순서대로 선택하세요.")
    if ref is None or len(ref[1]) != len(rows):
        raise ValueError("현황 지형선을 같은 설계판에서 다시 계산하세요.")
    tree = cKDTree([(p["e_m"], p["n_m"]) for p in points]) if points else None
    items = []
    for index in range(first, last+1):
        check(cancel)
        row = rows[index]
        data = engine.inspect(row, index, ref, _nearby(row, tree, points))
        other = data["other"]
        if row["station_id"] != other["station_id"] or row["length_m"] != other["length_m"]:
            raise ValueError("양쪽 측선의 번호와 구간 길이가 다릅니다.")
        item = {k: row[k] for k in ("station_id", "station_m", "face", "e_m", "n_m", "right_e", "right_n")}
        item.update(index=index, label=section_name(row), length_m=None if index == first else row["length_m"],
                    samples=data["samples"], common_m=data["common_m"], tin_gap_m=data["tin_gap_m"],
                    dxf_gap_m=data["dxf_gap_m"], blocked=index > first and data["blocked"],
                    tin_start_m=row["design"][0][0], tin_end_m=row["design"][-1][0],
                    dxf_start_m=other["design"][0][0], dxf_end_m=other["design"][-1][0],
                    bands=[])
        for a, b, kind in data["tin"]:
            bands = item["bands"]
            if bands and bands[-1][1] == a[0] and bands[-1][2] == kind:
                bands[-1][1] = b[0]
            else:
                bands.append([a[0], b[0], kind])
        item["bands"].extend([a, b, "삼각망 결측"] for a, b in data["gaps"])
        item["bands"].sort()
        for key in ("cut_m2", "fill_m2", "cut_m3", "fill_m3"):
            for name, source in (("tin", row), ("dxf", other)):
                value = source[key]
                if key.endswith("m3") and (index == first or (item["blocked"] and name == "tin")):
                    value = None
                item[name+"_"+key] = value
        items.append(item)

    grouped = _count_once(items)
    unique = [hits[0][1] for hits in grouped.values()]
    for item in items:
        common = [r for r in item["samples"] if r["common"]]
        item["count"] = len(common)
        for name in ("tin", "dxf"):
            item[name+"_max_m"] = max((abs(p[name+"_error_m"]) for p in common), default=None)
        issues = []
        if item["blocked"]:
            issues.append("구간 지형 부족")
        if item["tin_gap_m"] > 1e-8 or item["dxf_gap_m"] > 1e-8:
            issues.append("결측")
        if item["length_m"] is not None and any(item[k] is None for k in
                ("tin_cut_m3", "tin_fill_m3", "dxf_cut_m3", "dxf_fill_m3")):
            issues.append("구간 미산정")
        if (item["tin_start_m"], item["tin_end_m"]) != (item["dxf_start_m"], item["dxf_end_m"]):
            issues.append("산정 폭 차이")
        if any(k == "보간 칸 영향" for _, _, k in item["bands"]):
            issues.append("보간")
        if not common:
            issues.append("공통점 없음")
        issues.extend(p["hold"] for p in item["samples"] if p.get("hold"))
        item["note"] = " / ".join(dict.fromkeys(issues))

    totals = {}
    for key in ("tin_cut_m3", "tin_fill_m3", "dxf_cut_m3", "dxf_fill_m3"):
        values = [r[key] for r in items[1:]]
        totals[key] = fsum(values) if values and None not in values else None
    return dict(first=first, last=last, sections=items, totals=totals,
                surfaces=_surface_stats(unique), count=sum(p["common"] for p in unique),
                outside=[p["id"] for p in points if p["id"] not in grouped])
