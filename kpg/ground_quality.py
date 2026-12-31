"""지반선이 보간한 지면이나 거친 지면을 지나는 폭을 찾는다. 표시만 하고 표고와 수량은 바꾸지 않는다."""
from math import fsum

import numpy as np

from .config import InputError

MIN_POINTS = 6
ROUGH_LIMIT = .08
INTERPOLATED, ROUGH, SPARSE = 1, 2, 4
_KINDS = ((INTERPOLATED, "interpolated"), (ROUGH, "rough"), (SPARSE, "sparse"))
_NAMES = {"interpolated": "보간 지반", "rough": "의심 지면"}


class Roughness:
    """칸마다 기울어진 평면을 맞추고 남은 높이의 표준편차를 구한다. 경사지는 거칠다고 보지 않는다."""

    def __init__(self, shape):
        self.sums = np.zeros((9, *shape))

    def add(self, key, u, v, z):
        """u와 v는 칸 중심에서의 거리(칸 단위), z는 정밀도를 위해 기준고를 뺀 높이다."""
        for total, value in zip(self.sums, (u, v, z, u*u, v*v, u*v, u*z, v*z, z*z), strict=True):
            np.add.at(total, key, value)

    def result(self, counts):
        """점이 적거나 한 줄로 놓여 평면을 정할 수 없는 관측 칸은 NaN으로 둔다."""
        out = np.full(counts.shape, np.nan)
        use = counts >= MIN_POINTS
        n = counts[use]
        u, v, z, uu, vv, uv, uz, vz, zz = self.sums[:, use]/n
        uu, vv, uv = uu-u*u, vv-v*v, uv-u*v
        uz, vz, zz = uz-u*z, vz-v*z, zz-z*z
        det = uu*vv-uv*uv
        flat = det > 1e-4
        det = np.where(flat, det, 1.)
        a, b = (uz*vv-vz*uv)/det, (vz*uu-uz*uv)/det
        rms = np.sqrt(np.clip(zz-a*uz-b*vz, 0, None)*n/(n-3))
        out[use] = np.where(flat, rms, np.nan)
        return out


def node_flags(mesh):
    """절점 높이를 가져온 격자 칸의 상태. 원관측 기록이 없는 지형은 None이다."""
    from .terrain_link import _mask

    grid = mesh.link and mesh.link.get("grid")
    if not grid or not grid.get("observed"):
        return None
    shape = grid["height"], grid["width"]
    valid, observed = _mask(grid["valid"], shape), _mask(grid["observed"], shape)
    cells = (valid & ~observed)*INTERPOLATED
    for key, flag in (("rough", ROUGH), ("sparse", SPARSE)):
        if grid.get(key):
            cells = cells + _mask(grid[key], shape)*flag
    a = grid["transform"]
    col = (mesh.xyz[:, 0]-a[2])/a[0]-.5
    row = (mesh.xyz[:, 1]-a[5])/a[4]-.5
    c, r = np.rint(col).astype(int), np.rint(row).astype(int)
    inside = (c >= 0) & (r >= 0) & (c < shape[1]) & (r < shape[0])
    # 직접 추가한 절점의 높이는 격자에서 오지 않았다.
    inside &= (abs(col-c) < 1e-5) & (abs(row-r) < 1e-5)
    flags = np.zeros(len(mesh.xyz), dtype=int)
    flags[inside] = cells[r[inside], c[inside]]
    return flags


def check_masks(grid, valid, observed, decode):
    """저장된 지면 상태가 원관측 칸 안에 있는지 확인한다. 구판에는 기록이 없다."""
    rough, sparse = grid.get("rough"), grid.get("sparse")
    if rough is None and sparse is None:
        return None
    if observed is None or rough is None or sparse is None:
        raise InputError("지면 거칠기와 원관측 기록이 일치하지 않습니다")
    rough, sparse = decode(rough, valid.shape), decode(sparse, valid.shape)
    if (rough & ~observed).any() or (sparse & ~observed).any() or (rough & sparse).any():
        raise InputError("지면 거칠기와 원관측 범위가 일치하지 않습니다")
    return rough


def _merge(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1]+1e-9:
            out[-1][1] = max(b, out[-1][1])
        else:
            out.append([a, b])
    return out


def _side(x):
    return "중심" if abs(x) < .05 else f"{'좌' if x < 0 else '우'} {abs(x):.1f}"


def _note(marks):
    parts = []
    for key, name in _NAMES.items():
        ranges = marks[key]
        if not ranges:
            continue
        text = f"{name} {fsum(b-a for a, b in ranges):.1f} m"
        text += f" ({_side(ranges[0][0])} ~ {_side(ranges[-1][1])}"
        parts.append(text + (f", {len(ranges)}곳)" if len(ranges) > 1 else ")"))
    return " / ".join(parts)


def annotate(terrain, rows):
    """계산에 쓴 지반선 폭에서만 검사한다. 관측 기록이 없는 지형에는 항목을 추가하지 않는다."""
    mesh = getattr(terrain, "mesh", None)
    flags = node_flags(mesh) if mesh is not None else None
    if flags is None:
        return
    faces = np.bitwise_or.reduce(flags[mesh.triangles[mesh.accepted]], axis=1)
    for row in rows:
        marks = {name: [] for _, name in _KINDS}
        ground = row["ground"]
        if ground and ground[0][0] < 0 < ground[-1][0]:
            left, right = ground[0][0], ground[-1][0]
            chords, _ = terrain.chords(row["e_m"], row["n_m"], row["right_e"], row["right_n"], left, right)
            for index, pair in chords:
                if pair is None or not faces[index]:
                    continue
                a, b = max(left, pair[0][0]), min(right, pair[1][0])
                if b-a > 1e-6:
                    for flag, name in _KINDS:
                        if faces[index] & flag:
                            marks[name].append((a, b))
        marks = {name: _merge(ranges) for name, ranges in marks.items()}
        for name, ranges in marks.items():
            row[name+"_m"] = fsum(b-a for a, b in ranges)
        row["ground_marks"] = marks
        row["ground_note"] = _note(marks)


def center_flagged(row):
    marks = row.get("ground_marks", {})
    return any(a <= 0 <= b for name in _NAMES for a, b in marks.get(name, ()))


def polyline(points, a, b):
    """지반선에서 표시할 횡거리 구간만 잘라낸다. 수직 단차의 양 끝도 유지한다."""
    xs, zs = zip(*points)
    ends = [(x, float(np.interp(x, xs, zs))) for x in (a, b)]
    return [ends[0], *((x, z) for x, z in points if a < x < b), ends[1]]


def spans(row):
    """원지반선 위에 덧그릴 구간. 보간과 의심이 겹치면 한 번만 그린다."""
    marks = row.get("ground_marks", {})
    for a, b in _merge(r for name in _NAMES for r in marks.get(name, ())):
        a, b = max(a, row["ground"][0][0]), min(b, row["ground"][-1][0])
        if b > a:
            yield polyline(row["ground"], a, b)


def summary(rows):
    """도면과 토적표 머리에 넣을 짧은 문구. 확인할 단면이 없으면 빈 문자열이다."""
    counts = {name: sum(row.get(name+"_m", 0) > 0 for row in rows) for name in _NAMES}
    total = sum(bool(row.get("ground_note")) for row in rows)
    if not total:
        return ""
    return (f"지반 확인 {total}단면 (" + " · ".join(
        f"{_NAMES[name][:2]} {n}" for name, n in counts.items() if n) + ")")


def station(row):
    text = f"{row['station_m']:.3f}".rstrip("0").rstrip(".")
    return f"STA {text}" + {"before": " 직전", "after": " 직후"}.get(row["face"], "")


def lines(rows):
    """측점별 확인 사항. 토적표 검토 기록과 명령행에서 같은 문장을 쓴다."""
    return [f"{station(row)}  {row['ground_note']}"
            for row in rows if row.get("ground_note")]


def review(info, rows):
    """지형 설명에 이번 도로의 확인 대상을 더한다."""
    text = summary(rows)
    return dict(info, ground_notice=text) if text else info
