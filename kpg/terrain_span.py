"""구간의 필요 영역과 저장한 삼각망의 교집합. 양단면 수량과 지형 적분은 별도다."""

from itertools import pairwise
from math import fsum

import numpy as np
import shapely

from designcore.road_plan import geometry
from .evidence import fingerprint


def span_id(row):
    return row.get("station_id", str(row["station_m"])) + "/" + row["face"]


def _reason(mask):
    return [msg for k, msg in ((1, "최대변"), (2, "경사"), (4, "격자 결측")) if k & mask]


class SurfaceIndex:
    def __init__(self, mesh):
        self.mesh = mesh
        self.shapes = shapely.polygons(mesh.xyz[mesh.triangles, :2])
        self.tree = shapely.STRtree(self.shapes)
        self.keys = {}
        self.ids = [r[0] for r in mesh.link["nodes"]] if mesh.link else list(range(len(mesh.xyz)))

    def _key(self, i):
        if i not in self.keys:
            tri = self.mesh.triangles[i].tolist()
            nodes = sorted((self.ids[k], self.mesh.xyz[k].tolist()) for k in tri)
            constraints = []
            for a, b in pairwise(tri + [tri[0]]):
                info = self.mesh.constraints.get(tuple(sorted((a, b))))
                if info:
                    constraints.append((info[0], info[1], self.ids[info[2]], self.ids[info[3]]))
            self.keys[i] = fingerprint([nodes, sorted(constraints), int(self.mesh.reasons[i])])
        return self.keys[i]

    def _integrate(self, ids, pieces):
        """면 내부는 선형이므로 교집합 무게중심의 표고 × 면적은 표고 적분과 같다."""
        if not len(ids):
            return 0.0
        a, b, c = self.mesh.xyz[self.mesh.triangles[ids]].transpose(1, 0, 2)
        n = np.cross(b - a, c - a)
        xy = shapely.get_coordinates(shapely.centroid(pieces))
        z = a[:, 2] - np.sum((xy - a[:, :2]) * n[:, :2], axis=1) / n[:, 2]
        return fsum(z * shapely.area(pieces))

    def inspect(self, polygon, *, allowed=None, curve=False):
        if polygon.is_empty or not polygon.is_valid or polygon.area <= 0:
            return dict(
                blocked=True,
                reason="필요 영역이 뒤집히거나 폭이 0입니다",
                missing_m2=None,
                missing_wkt=None,
                terrain_sha256=None,
                z_integral_m3=None,
                footprint_sha256=None,
            )
        ids = np.sort(self.tree.query(polygon, predicate="intersects"))
        mask = self.mesh.accepted if allowed is None else self.mesh.accepted & allowed
        pieces = shapely.intersection(self.shapes[ids], polygon)
        positive = shapely.area(pieces) > 0
        touched = ids[positive]
        used = positive & mask[ids]
        area = shapely.union_all(self.shapes[ids[mask[ids]]])
        missing = polygon.difference(area)
        missing_area = missing.area
        reasons = []
        if missing_area > 0:
            reasons.extend(
                sorted({reason for i in touched[~mask[touched]] for reason in _reason(self.mesh.reasons[i])})
            )
            if allowed is not None and (~allowed[touched]).any():
                reasons.append("추가 제한")
            if not reasons:
                reasons.append("유효면 밖")
        if curve:
            # 구간 양 끝의 측선은 현 근사 대상이 아니다. 외곽 두 변의 시고 범위만 추가 대조한다.
            sides = curve
            envelope = shapely.union_all(
                [shapely.LineString(edge).buffer(0.001, cap_style="flat") for edge in sides]
            )
            near = self.tree.query(envelope, predicate="intersects")
            if envelope.difference(shapely.union_all(self.shapes[near[mask[near]]])).area > 1e-10:
                reasons.append("곡선 현 근사 경계 1 mm 재검토")
        contact = not missing_area and any(~mask[ids])
        footprint = fingerprint(polygon.wkb_hex)
        digest = fingerprint([footprint, sorted(self._key(int(i)) for i in touched), reasons, contact])
        return dict(
            required_m2=polygon.area,
            missing_m2=missing_area,
            missing_wkt=shapely.to_wkt(missing, rounding_precision=-1) if missing_area else None,
            blocked=bool(reasons),
            reason=" / ".join(reasons),
            boundary_contact=bool(contact),
            footprint_sha256=footprint,
            terrain_sha256=digest,
            z_integral_m3=None if reasons else self._integrate(ids[used], pieces[used]),
        )


def _edge_bounds(row):
    if row["design"]:
        return row["design"][0][0], row["design"][-1][0]
    return -row["left_width_m"], row["right_width_m"]


def _review(index, a, b, left, right, curve=False):
    if a["station_m"] == b["station_m"]:
        return
    polygon = shapely.Polygon([*left, *reversed(right)])
    result = index.inspect(polygon, curve=(left, right) if curve else False)
    result.update(
        start_id=span_id(a),
        end_id=span_id(b),
        start_m=a["station_m"],
        end_m=b["station_m"],
        length_m=b["station_m"] - a["station_m"],
        work_item=a.get("block_id", "토공선"),
        surface="미확인",
    )
    if (
        result.get("missing_wkt")
        and (a["right_e"], a["right_n"]) == (b["right_e"], b["right_n"])
        and not curve
    ):
        xy = shapely.get_coordinates(shapely.from_wkt(result["missing_wkt"]))
        bounds = xy @ np.array([a["right_e"], a["right_n"]])
        result["gap_extent_m"] = float(np.ptp(bounds))
    if a.get("issue") or b.get("issue") or not a["ground"] or not b["ground"]:
        result.update(blocked=True, reason="단면·사면 교점 미확인", z_integral_m3=None)
    b["terrain_span"] = result


def road_spans(terrain, rows, line):
    mesh = getattr(terrain, "mesh", None)
    if mesh is None or not mesh.link:
        return
    # 본체 밖의 측구와 사면을 포함한 실제 설계 끝점을 1 mm 현 오차 규칙으로 잇는다.
    probes = []
    for i, row in enumerate(rows):
        left, right = _edge_bounds(row)
        probes.append(
            dict(
                row,
                sheet_id=str(i),
                sheet_label=row["station_label"],
                issue="",
                left_width_m=-left,
                right_width_m=right,
                template="probe",
            )
        )
    plan = geometry(probes, line, {"probe": {}})
    index = SurfaceIndex(mesh)
    for (a, b), part in zip(pairwise(rows), plan["segments"], strict=True):
        left, right = part["left_edge"], part["right_edge"]
        if not left or not right:
            if a["station_m"] != b["station_m"]:
                raise ValueError("측선 사이 토공선 경계가 없습니다. 내측 곡선 반경을 확인하세요")
            continue
        curved = any(getattr(c, "st_m", c.ec_m) > a["axis_station_m"]
                     and getattr(c, "ts_m", c.bc_m) < b["axis_station_m"] for c in line.curves)
        _review(index, a, b, left, right, curved)
        if not a["stripped"] or not b["stripped"]:
            b["terrain_span"].update(blocked=True, reason="단면·사면 교점 미확인", z_integral_m3=None)


def site_spans(terrain, result):
    mesh = getattr(terrain, "mesh", None)
    if mesh is None or not mesh.link:
        return
    index = SurfaceIndex(mesh)
    failed = set()

    def xy(row, side):
        x = row["design"][side][0] if row["design"] else row["left_m" if side == 0 else "right_m"]
        return row["e_m"] + x * row["right_e"], row["n_m"] + x * row["right_n"]

    for a, b in pairwise(result["rows"]):
        if a["block_id"] != b["block_id"]:
            continue
        _review(index, a, b, [xy(a, 0), xy(b, 0)], [xy(a, -1), xy(b, -1)])
        if blocked(b):
            failed.add(b["block_id"])
            b.update(cut_m3=None, fill_m3=None)
        if b["block_id"] in failed:
            b.update(cumulative_cut_m3=None, cumulative_fill_m3=None)
    for row in result["summaries"]:
        if row["block_id"] in failed:
            row.update(quantity_complete=False, cut_m3=None, fill_m3=None)
    if failed:
        result.update(quantity_complete=False, cut_m3=None, fill_m3=None)


def blocked(row):
    return row.get("terrain_span", {}).get("blocked", False)


def summary(rows):
    spans = [dict(row["terrain_span"]) for row in rows if "terrain_span" in row]
    valid = [row for row in rows if row.get("cut_m3") is not None and not blocked(row)]
    return dict(
        intervals=spans,
        missing_m2=fsum(s["missing_m2"] or 0 for s in spans)
        if all(s["missing_m2"] is not None for s in spans)
        else None,
        missing_length_m=fsum(s["length_m"] for s in spans if s["blocked"]),
        subtotal_cut_m3=fsum(r["cut_m3"] for r in valid),
        subtotal_fill_m3=fsum(r["fill_m3"] for r in valid),
    )


def write(folder, record, rows):
    from .report import write_csv

    if not any("terrain_span" in r for r in rows):
        return
    data = summary(rows)
    record["terrain_coverage"] = data
    fields = "work_item surface start_id end_id start_m end_m length_m required_m2 missing_m2 gap_extent_m blocked reason boundary_contact missing_wkt z_integral_m3 terrain_sha256".split()
    write_csv(folder / "terrain_spans.csv", fields, data["intervals"])
    write_csv(folder / "supplement.csv", fields, [s for s in data["intervals"] if s["blocked"]])


def outlines(rows):
    for row in rows:
        wkt = row.get("terrain_span", {}).get("missing_wkt")
        if wkt:
            for poly in shapely.get_parts(shapely.from_wkt(wkt)):
                if poly.geom_type == "Polygon":
                    yield list(poly.exterior.coords)
