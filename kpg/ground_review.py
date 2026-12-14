"""측선을 다시 고르지 않고 TIN·현황 지형선·실측 횡단을 같은 좌표에서 대조한다."""
from collections import Counter, defaultdict
from copy import copy
from math import fsum
from statistics import median

import numpy as np

from designcore.alignment import Position
from . import terrain_link, terrain_span
from .design_ground_stats import survey_points
from .design_lines import LineTerrain
from .design_terrain import _height
from .report import sha256, write_csv


def reference(doc, state, path, layer, gap, *, expected=None):
    """지형만 바꾼 메모리 사본으로 재계산한다. 원판의 캐시·검토 기록은 쓰지 않는다."""
    from .design_start import read_surface
    source = read_surface(path)
    if expected is not None and source.digest != expected:
        raise ValueError("현황도가 변경되었습니다. 다시 선택하세요.")
    if layer not in source.layers:
        raise ValueError("비교할 현황 DXF의 지형선 레이어를 선택하세요.")
    trial = copy(doc)
    trial.terrain = LineTerrain(path, layer, gap)
    result = trial.preview(state)
    if sha256(path) != source.digest:
        raise ValueError("현황도가 변경되었습니다. 다시 선택하세요.")
    return trial.terrain, result["sections"]


def screen_survey(path, mesh, project=None, history=None):
    """대장과 대조만 한다. 보류된 단차점은 짝도 제외한다."""
    from .observation_history import index_history
    digest = sha256(path)
    points = list(survey_points(path).values())
    if digest != sha256(path):
        raise ValueError("실측점 파일이 바뀌었습니다. 다시 선택하세요.")
    entries, seen, places = [], {}, {}
    if history is not None:
        entries, _, seen, places = index_history(history, project, mesh)
    patches = [p for r in (mesh.link or {}).get("revisions", []) for p in r["patches"]]
    used = patches+[p for p in points if p["role"] != "section"]
    ids = {p["id"].casefold() for p in used}
    xy = {(p["e_m"], p["n_m"]) for p in used}
    uids = Counter(p["observation_id"].casefold() for p in points if p["observation_id"])

    def exclusion(p):
        if p["role"] != "section":
            return "독립 횡단 외 용도"
        key = p["e_m"], p["n_m"]
        uid = (p["observation_id"] or "").casefold()
        if p["id"].casefold() in ids or key in xy:
            return "다른 용도의 점명 또는 위치"
        if uid and uids[uid] > 1:
            return "관측 ID 중복"
        if entries and not uid:
            return "최초 관측 ID 없음"
        prior = seen.get(uid)
        if prior and (prior["purpose"] != "독립" or prior["pending"]
                      or prior["xyz"] != [*key, p["z_m"]]):
            return "과거 관측 용도·좌표 충돌"
        if any(r["purpose"] != "독립" or r["pending"] for r in places.get(key, ())):
            return "과거 보완·높이 확인 또는 보류 위치"
        return ""

    reasons = {p["id"]: exclusion(p) for p in points}
    bad_pairs = {p["step_id"] for p in points if p["step_id"] and reasons[p["id"]]}
    for p in points:
        if p["step_id"] in bad_pairs and not reasons[p["id"]]:
            reasons[p["id"]] = "단차 짝 제외"
    return dict(points=[p for p in points if not reasons[p["id"]]],
                excluded=[(p["id"], p["role"], reasons[p["id"]]) for p in points if reasons[p["id"]]],
                digest=digest, history=entries[-1]["sha256"] if entries else None)


def independent(path, mesh):
    result = screen_survey(path, mesh)
    if not result["points"]:
        raise ValueError("보완·중복 관측을 제외한 독립 횡단점(section)이 없습니다.")
    return result["points"], len(result["excluded"])


def frame(row):
    return Position(row["station_m"], row["e_m"], row["n_m"], row["tangent_e"],
                    row["tangent_n"], row["right_e"], row["right_n"])


def _width(parts):
    return fsum(b[0]-a[0] for a, b, _ in parts)


def _gaps(parts, lo, hi):
    cursor = lo
    for a, b, _ in parts:
        if a[0] > cursor:
            yield cursor, a[0]
        cursor = max(cursor, b[0])
    if cursor < hi:
        yield cursor, hi


def _z(parts, x):
    for a, b, _ in parts:
        if a[0] <= x <= b[0]:
            return _height(a, b, x)


def _samples(points, pos, lo, hi, tin, dxf):
    rows = []
    steps = defaultdict(list)
    for p in points:
        de, dn = p["e_m"]-pos.e_m, p["n_m"]-pos.n_m
        x = de*pos.right_e + dn*pos.right_n
        if abs(de*pos.tangent_e+dn*pos.tangent_n) > 1e-6 or not lo <= x <= hi:
            continue
        row = dict(id=p["id"], observation_id=p.get("observation_id"), offset_m=x, surface=p["surface"], step_id=p["step_id"],
                   survey_m=p["z_m"], tin_m=_z(tin, x), dxf_m=_z(dxf, x))
        for key in ("tin", "dxf"):
            z = row[key+"_m"]
            row[key+"_error_m"] = None if z is None else z-p["z_m"]
        row["common"] = all(row[k] is not None for k in ("tin_m", "dxf_m"))
        rows.append(row)
        if p["step_id"]:
            steps[p["step_id"]].append(row)
    for pair in steps.values():
        if len(pair) != 2 or abs(pair[0]["offset_m"]-pair[-1]["offset_m"]) <= 1e-8:
            for r in pair:
                r["common"] = False
                r["hold"] = "단차 짝 확인" if len(pair) != 2 else "동일 횡거리 단차"
                r["tin_error_m"] = r["dxf_error_m"] = None
        else:
            a, b = sorted(pair, key=lambda r: r["offset_m"])
            for k in ("survey", "tin", "dxf"):
                z, h = a[k+"_m"], b[k+"_m"]
                if z is not None and h is not None:
                    b[k+"_step_m"] = h-z
    return sorted(rows, key=lambda r: r["offset_m"])


def statistics(rows):
    grouped = defaultdict(list)
    for r in rows:
        if r["common"]:
            grouped[r["surface"]].append(r)
    for name, samples in grouped.items():
        result = dict(surface=name, count=len(samples))
        for key in ("tin", "dxf"):
            errors = [p[key+"_error_m"] for p in samples]
            result[key+"_median_m"] = median(errors)
            result[key+"_mae_m"] = fsum(map(abs, errors))/len(errors)
        yield result


class GroundReview:
    def __init__(self, terrain):
        self.terrain = terrain
        mesh = terrain.mesh
        self.ids = np.flatnonzero(mesh.accepted)
        data = mesh.link or {}
        self.observed = (terrain_link.original_only(mesh)
                         if (data.get("grid") or {}).get("observed") else None)
        self.patches = {p["target_id"] for r in data.get("revisions", []) for p in r["patches"]}
        self.edits = {r[1] for r in data.get("edits", [])}

    def _kind(self, i):
        mesh = self.terrain.mesh
        if self.edits or self.patches:
            nodes = {mesh.link["nodes"][j][0] for j in mesh.triangles[i]}
            if self.patches & nodes:
                return "보완 실측 영향"
            if self.edits & nodes:
                return "절점 편집"
        if self.observed is None:
            return "관측 미확인"
        return "관측 격자 기반" if self.observed[i] else "보간 칸 영향"

    def _parts(self, pos, lo, hi):
        chords, _ = self.terrain.chords(pos.e_m, pos.n_m, pos.right_e, pos.right_n, lo, hi)
        unique = {}
        nodes = set()
        for i, pair in chords:
            if not pair:
                continue
            a, b = pair
            left, right = max(lo, a[0]), min(hi, b[0])
            if right <= left:
                continue
            segment = tuple((x, _height(a, b, x)) for x in (left, right))
            nodes.update(self.terrain.mesh.triangles[self.ids[i]])
            kind = self._kind(self.ids[i])
            if segment in unique and unique[segment] != kind:
                kind = "혼합 경계"
            unique[segment] = kind
        on_line = []
        mesh = self.terrain.mesh
        for j in sorted(nodes):
            e, n, z = mesh.xyz[j]
            x = (e-pos.e_m)*pos.right_e+(n-pos.n_m)*pos.right_n
            y = (e-pos.e_m)*pos.tangent_e+(n-pos.n_m)*pos.tangent_n
            if abs(y) <= 1e-8 and lo <= x <= hi:
                tag = mesh.link["nodes"][j][0] if mesh.link else None
                on_line.append((x, z, "보완점" if tag in self.patches else "측선 위 절점"))
        return [(*pair, unique[pair]) for pair in sorted(unique)], on_line

    def inspect(self, row, index, ref=None, points=()):
        pos = frame(row)
        lo, hi = row["design"][0][0], row["design"][-1][0]
        tin, nodes = self._parts(pos, lo, hi)
        lines, other = [], None
        if ref:
            source, rows = ref
            other = rows[index]
            if frame(other) != pos or other["face"] != row["face"]:
                raise ValueError("비교 대상의 측선 방향·위치·전후 면을 확인하세요.")
            lines = [(*seg, "현황 DXF") for seg in source.segments(pos, -lo, hi)]
        samples = _samples(points, pos, lo, hi, tin, lines)
        common = None
        if ref:
            common = hi-lo-fsum(b-a for a, b in _gaps(sorted(tin+lines), lo, hi))
            common = max(0., _width(tin)+_width(lines)-common)
        return dict(tin=tin, nodes=nodes, common_m=common, gaps=list(_gaps(tin, lo, hi)), dxf=lines, other=other, samples=samples, stats=list(statistics(samples)),
                    tin_gap_m=max(0., hi-lo-_width(tin)), blocked=terrain_span.blocked(row),
                    dxf_gap_m=max(0., hi-lo-_width(lines)) if ref else None)


def export(path, row, data):
    if not data["samples"]:
        raise ValueError("이 측선에 실측 횡단점이 없습니다.")
    keys = ("station_m", "face", "e_m", "n_m", "right_e", "right_n")
    extra = {k: row[k] for k in keys}
    extra.update(common_m=data["common_m"], tin_gap_m=data["tin_gap_m"], dxf_gap_m=data["dxf_gap_m"], status="검토용 · 독립성 별도 확인")
    for k in ("cut_m3", "fill_m3"):
        extra["tin_"+k] = row[k]
        extra["dxf_"+k] = data["other"][k] if data["other"] else None
    fields = (*extra, "surface", "id", "offset_m", "step_id", "survey_m", "tin_m", "dxf_m",
              "tin_error_m", "dxf_error_m", "common", "hold", "survey_step_m", "tin_step_m", "dxf_step_m")
    write_csv(path, fields, (dict(extra, **r) for r in data["samples"]))
