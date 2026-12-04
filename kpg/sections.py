"""cross-sections: 점군에서 측점별 횡단 지반선을 뽑아 ZWCAD용 DXF와 CSV로 낸다.

입력은 중심선 꼭짓점 CSV(측량표와 같이 X=북, Y=동), 측점 간격, 좌우 폭이다.
횡단선 양쪽 band_m 안의 점을 (중심선 기준 거리, 높이)로 옮기고, 거리 step_m 칸마다 대표 높이를
구해 지반선을 만든다. 왼쪽 거리는 음수, 오른쪽은 양수다(측점이 커지는 방향을 볼 때).
"""
from dataclasses import dataclass, field
from math import atan2, ceil, degrees, floor, hypot

from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError

from .config import InputError, boolean, choice, number, positive, required
from .crs import Plane, projected
from .dxf import Dxf
from .marks import table
from .report import write_csv

CENTERLINE_COLUMNS = dict(x_north="X", y_east="Y")
PROFILE_FIELDS = ("station", "offset_m", "elevation_m", "points", "easting_m", "northing_m")
SUMMARY_FIELDS = ("station", "station_m", "center_easting_m", "center_northing_m", "azimuth_right_deg",
                  "points", "filled_bins", "total_bins", "coverage", "median_points_per_bin", "gaps",
                  "largest_gap_m", "min_elevation_m", "max_elevation_m", "center_elevation_m", "datum_m", "note")
CHUNK = 2_000_000


@dataclass
class Section:
    name: str
    station: float
    center: tuple          # (E, N)
    tangent: tuple         # 측점이 커지는 방향 단위 벡터 (E, N)
    left: float
    right: float
    offsets: list = field(default_factory=list)     # numpy 배열 조각
    heights: list = field(default_factory=list)

    @property
    def normal(self):
        """오른쪽 방향 단위 벡터. 북쪽으로 진행하면 동쪽이 오른쪽이다."""
        return self.tangent[1], -self.tangent[0]

    def at(self, offset):
        ne, nn = self.normal
        return self.center[0] + offset * ne, self.center[1] + offset * nn


def station_name(station, base):
    """국내 관례의 측점명: No.3, No.3+10.5 (base m마다 번호가 하나씩 오른다)."""
    k = floor((station + 1e-6) / base)
    rest = station - k * base
    if abs(rest) < 0.0005:
        return f"No.{k}"
    return f"No.{k}+" + f"{rest:.3f}".rstrip("0").rstrip(".")


def read_centerline(cfg, run, plane):
    vertices = []
    for row, raw in table(cfg, run, "centerline", CENTERLINE_COLUMNS, True):
        try:
            e, n = float(number(raw["y_east"], "y_east")), float(number(raw["x_north"], "x_north"))
            plane.check(e, n)
            if vertices and hypot(e - vertices[-1][0], n - vertices[-1][1]) < 0.001:
                raise InputError("앞 꼭짓점과 같은 좌표입니다")
            vertices.append((e, n))
        except InputError as exc:
            run.error("centerline_row", exc, source="centerline", row=row)
    if len(vertices) < 2 and not run.errors:
        raise InputError("중심선에는 꼭짓점이 2개 이상 필요합니다")
    return vertices


def make_sections(cfg, vertices):
    group = cfg.section("sections")
    start = float(number(group.get("start_station_m", 0), "sections.start_station_m"))
    if start < 0:
        raise InputError("sections.start_station_m은 0 이상이어야 합니다")
    interval = positive(required(group, "interval_m"), "sections.interval_m")
    base = positive(group.get("station_base_m", 20), "sections.station_base_m")
    left = positive(required(group, "left_m"), "sections.left_m")
    right = positive(required(group, "right_m"), "sections.right_m")
    extra = group.get("extra_stations_m", [])
    if not isinstance(extra, list):
        raise InputError("sections.extra_stations_m은 측점 거리(m) 목록이어야 합니다")
    lengths = [hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(vertices, vertices[1:])]
    tangents = [((b[0] - a[0]) / d, (b[1] - a[1]) / d) for (a, b), d in zip(zip(vertices, vertices[1:]), lengths)]
    chain = [0.0]
    for d in lengths:
        chain.append(chain[-1] + d)
    total = chain[-1]
    wanted = {round(k * interval, 3) for k in range(ceil((start - 1e-6) / interval), floor((start + total + 1e-6) / interval) + 1)}
    if boolean(group.get("include_ends", True), "sections.include_ends"):
        wanted |= {round(start, 3), round(start + total, 3)}
    for value in extra:
        s = float(number(value, "sections.extra_stations_m"))
        if not start - 1e-6 <= s <= start + total + 1e-6:
            raise InputError(f"추가 측점 {s} m가 중심선 범위({start} ~ {start + total:.3f}) 밖입니다")
        wanted.add(round(s, 3))
    sections = []
    for s in sorted(wanted):
        c = min(max(s - start, 0.0), total)
        i = max(j for j in range(len(lengths)) if chain[j] <= c + 1e-9)
        tangent = tangents[i]
        if abs(c - chain[i]) < 1e-6 and i > 0:
            # 꺾이는 꼭짓점 위의 측점은 앞뒤 방향의 이등분 방향으로 횡단을 낸다.
            te, tn = tangents[i - 1][0] + tangent[0], tangents[i - 1][1] + tangent[1]
            norm = hypot(te, tn)
            if norm < 1e-6:
                raise InputError(f"중심선이 측점 {s} m에서 되돌아갑니다")
            tangent = (te / norm, tn / norm)
        center = (vertices[i][0] + (c - chain[i]) * tangents[i][0], vertices[i][1] + (c - chain[i]) * tangents[i][1])
        sections.append(Section(station_name(s, base), s, center, tangent, left, right))
    return sections


def cloud_classes(group):
    value = required(group, "classes")
    if value == "all":
        return None
    if not isinstance(value, list) or not value or any(type(v) is not int or not 0 <= v <= 255 for v in value):
        raise InputError("pointcloud.classes는 all 또는 분류 번호 목록이어야 합니다 (지면은 보통 [2])")
    return set(value)


def horizontal(crs):
    return crs.sub_crs_list[0] if crs.is_compound else crs


def read_cloud(cfg, run, cloud_crs):
    """점군을 (E, N, H, 분류) numpy 배열 조각으로 내놓는다. 분류가 없는 자료는 None."""
    import numpy as np
    path = cfg.file("pointcloud", "file")
    run.track(path)
    suffix = path.suffix.lower()
    if suffix in (".las", ".laz"):
        try:
            import laspy
        except ImportError as exc:
            raise InputError("LAS/LAZ 점군을 읽으려면 laspy가 필요합니다: pip install \"laspy[lazrs]\"") from exc
        with laspy.open(path) as reader:
            header = reader.header
            run.note(f"점군 {path.name}: LAS {header.version}, 점 {header.point_count}개, "
                     f"범위 E {header.mins[0]:.2f}~{header.maxs[0]:.2f}, N {header.mins[1]:.2f}~{header.maxs[1]:.2f}, "
                     f"H {header.mins[2]:.2f}~{header.maxs[2]:.2f}")
            try:
                stored = header.parse_crs()
            except Exception as exc:       # 손상된 좌표계 기록은 설정값만으로 진행하되 남긴다
                stored = None
                run.warn("cloud_crs", f"점군에 기록된 좌표계를 읽지 못했습니다: {exc}")
            if stored is None:
                run.note("점군에 좌표계 기록 없음. pointcloud.crs 설정값을 사용")
            elif not horizontal(stored).equals(cloud_crs, ignore_axis_order=True):
                raise InputError(f"점군에 기록된 좌표계 {horizontal(stored).name}와 pointcloud.crs "
                                 f"{cloud_crs.name}가 다릅니다")
            for chunk in reader.chunk_iterator(CHUNK):
                yield (np.asarray(chunk.x, dtype=np.float64), np.asarray(chunk.y, dtype=np.float64),
                       np.asarray(chunk.z, dtype=np.float64), np.asarray(chunk.classification, dtype=np.int16))
    elif suffix in (".txt", ".xyz", ".csv"):
        with path.open(encoding="utf-8-sig") as stream:
            first = stream.readline()
        try:
            data = np.loadtxt(path, delimiter="," if "," in first else None, ndmin=2, encoding="utf-8-sig")
        except ValueError as exc:
            raise InputError(f"텍스트 점군은 머리글 없이 E N H [분류] 숫자 열이어야 합니다: {exc}") from exc
        if data.shape[1] < 3:
            raise InputError("텍스트 점군에는 E N H 세 열이 필요합니다")
        yield data[:, 0], data[:, 1], data[:, 2], (data[:, 3].astype(np.int16) if data.shape[1] >= 4 else None)
    else:
        raise InputError(f"지원하지 않는 점군 형식입니다: {path.suffix} (.las .laz .txt .xyz .csv)")


def collect(cfg, run, plane, sections, band):
    """각 횡단의 띠 안에 든 점을 모은다. 점 수에 비례하는 시간만 쓰도록 격자로 먼저 나눈다."""
    import numpy as np
    group = cfg.section("pointcloud")
    cloud_crs, cloud_name = projected(required(group, "crs"))
    classes = cloud_classes(group)
    same = cloud_crs.equals(plane.crs)
    forward = inverse = None
    if not same:
        forward = Transformer.from_crs(cloud_crs, plane.crs, always_xy=True)
        inverse = Transformer.from_crs(plane.crs, cloud_crs, always_xy=True)
        run.note(f"점군 좌표계 {cloud_name} -> 현장 좌표계 {plane.header} 변환: {forward.description}")
    # 횡단 네 모서리로 점군 좌표계의 사전 범위를 정한다.
    corners = [s.at(o) for s in sections for o in (-s.left - band, s.right + band)]
    ce, cn = [c[0] for c in corners], [c[1] for c in corners]
    if inverse:
        ce, cn = inverse.transform(ce, cn, errcheck=True)
    margin = band + 2.0
    box = (min(ce) - margin, max(ce) + margin, min(cn) - margin, max(cn) + margin)
    cell = max(5.0, 2 * band)
    e0, n0 = min(c[0] for c in corners) - 2 * cell, min(c[1] for c in corners) - 2 * cell
    width = int((max(c[1] for c in corners) - n0) / cell) + 4
    cells = []
    for s in sections:
        keys = set()
        steps = int((s.left + s.right + 2 * band) / (cell / 2)) + 2
        for k in range(steps + 1):
            e, n = s.at(-s.left - band + k * (s.left + s.right + 2 * band) / steps)
            ix, iy = int((e - e0) // cell), int((n - n0) // cell)
            keys |= {(ix + dx) * width + iy + dy for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        cells.append(np.array(sorted(keys), dtype=np.int64))
    totals = dict(read=0, classed=0, boxed=0, used=0)
    seen_classes = {}
    for e, n, h, c in read_cloud(cfg, run, cloud_crs):
        totals["read"] += len(e)
        if c is None:
            if classes is not None:
                raise InputError("이 점군에는 분류 열이 없습니다. pointcloud.classes를 all로 두거나 분류된 점군을 쓰세요")
        else:
            values, counts = np.unique(c, return_counts=True)
            for value, count in zip(values.tolist(), counts.tolist()):
                seen_classes[value] = seen_classes.get(value, 0) + count
            if classes is not None:
                keep = np.isin(c, list(classes))
                e, n, h = e[keep], n[keep], h[keep]
        totals["classed"] += len(e)
        keep = (e >= box[0]) & (e <= box[1]) & (n >= box[2]) & (n <= box[3])
        e, n, h = e[keep], n[keep], h[keep]
        if forward and len(e):
            e, n = forward.transform(e, n, errcheck=True)
        totals["boxed"] += len(e)
        if not len(e):
            continue
        key = np.floor((e - e0) / cell).astype(np.int64) * width + np.floor((n - n0) / cell).astype(np.int64)
        order = np.argsort(key, kind="stable")
        key, e, n, h = key[order], e[order], n[order], h[order]
        for s, wanted in zip(sections, cells):
            lo, hi = np.searchsorted(key, wanted, "left"), np.searchsorted(key, wanted, "right")
            index = np.concatenate([np.arange(a, b) for a, b in zip(lo, hi) if b > a] or [np.empty(0, dtype=np.int64)])
            if not len(index):
                continue
            de, dn = e[index] - s.center[0], n[index] - s.center[1]
            along = de * s.tangent[0] + dn * s.tangent[1]
            off = de * s.normal[0] + dn * s.normal[1]
            inside = (np.abs(along) <= band) & (off >= -s.left) & (off <= s.right)
            if inside.any():
                s.offsets.append(off[inside])
                s.heights.append(h[index][inside])
                totals["used"] += int(inside.sum())
    run.note(f"점군 분류별 점 수: {dict(sorted(seen_classes.items())) or '분류 열 없음'}")
    run.summary(f"점군 {totals['read']}점 중 분류 선택 {totals['classed']}점, 횡단 주변 {totals['boxed']}점, 횡단 띠 안 {totals['used']}점")
    if classes is not None and totals["read"] and not totals["classed"]:
        raise InputError(f"분류 {sorted(classes)}인 점이 없습니다. 점군의 분류: {dict(sorted(seen_classes.items()))}. "
                         "지면 분류가 안 된 점군이면 ODX를 분류 옵션으로 다시 처리하거나 classes를 all로 두세요")
    if not totals["used"]:
        raise InputError("횡단 띠 안에 든 점이 하나도 없습니다. 점군 좌표계(pointcloud.crs)와 중심선 좌표를 확인하세요")


def build_profile(section, step, statistic, min_points):
    """거리 칸별 대표 높이: (거리, 높이, 점 수) 목록. 칸의 거리는 그 칸 점들의 평균 거리다."""
    import numpy as np
    if not section.offsets:
        return [], None, None
    off, h = np.concatenate(section.offsets), np.concatenate(section.heights)
    bins = np.floor((off + section.left) / step).astype(np.int64)
    order = np.lexsort((h, bins))
    bins, off, h = bins[order], off[order], h[order]
    starts = np.flatnonzero(np.r_[True, bins[1:] != bins[:-1]])
    ends = np.r_[starts[1:], len(bins)]
    profile, counts = [], []
    for a, b in zip(starts.tolist(), ends.tolist()):
        count = b - a
        counts.append(count)
        if count < min_points:
            continue
        z = h[a:b]                       # 칸 안에서 높이 순으로 정렬돼 있다
        if statistic == "median":
            value = (z[(count - 1) // 2] + z[count // 2]) / 2
        elif statistic == "min":
            value = z[0]
        else:
            value = z.mean()
        profile.append((float(off[a:b].mean()), float(value), count))
    return profile, (off, h), float(np.median(counts))


def split_runs(profile, max_gap):
    runs, current = [], []
    for point in profile:
        if current and point[0] - current[-1][0] > max_gap:
            runs.append(current)
            current = []
        current.append(point)
    if current:
        runs.append(current)
    return runs


def simplify(points, tolerance):
    """Douglas-Peucker. 꺾임점은 남기고 직선 구간의 중간점을 지운다."""
    if tolerance <= 0 or len(points) < 3:
        return list(points)
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = points[a][:2], points[b][:2]
        length = hypot(x2 - x1, y2 - y1)
        worst, index = 0.0, None
        for i in range(a + 1, b):
            x, y = points[i][:2]
            d = (abs((x2 - x1) * (y1 - y) - (x1 - x) * (y2 - y1)) / length) if length else hypot(x - x1, y - y1)
            if d > worst:
                worst, index = d, i
        if index is not None and worst > tolerance:
            keep[index] = True
            stack += [(a, index), (index, b)]
    return [p for p, k in zip(points, keep) if k]


def interpolate(runs, offset):
    """이어진 구간 안에서만 선형 보간한다. 빈 구간이면 None."""
    for run_points in runs:
        if run_points[0][0] <= offset <= run_points[-1][0]:
            for (x1, y1, _), (x2, y2, _) in zip(run_points, run_points[1:]):
                if x1 <= offset <= x2:
                    return y1 if x2 == x1 else y1 + (y2 - y1) * (offset - x1) / (x2 - x1)
            return run_points[0][1]
    return None


def draw_sections(drawn, group, path, with_points):
    """횡단을 아래에서 위로 쌓고, rows_per_column개마다 오른쪽 열로 넘긴다. 도면 단위는 m다."""
    rows = int(positive(group.get("rows_per_column", 10), "sections.rows_per_column"))
    text = positive(group.get("text_height_m", 0.3), "sections.text_height_m")
    scale = positive(group.get("vertical_exaggeration", 1), "sections.vertical_exaggeration")
    tick = positive(group.get("offset_tick_m", 5), "sections.offset_tick_m")
    dxf = Dxf()
    for name, color in (("KPG_GROUND", 3), ("KPG_POINTS", 8), ("KPG_DATUM", 7), ("KPG_CENTER", 1), ("KPG_TEXT", 2)):
        dxf.layer(name, color)
    x0 = y0 = 0.0
    column_width = max(s.left + s.right for s, *_ in drawn) + 12 * text + 5
    for i, (s, runs, lines, raw, datum, top) in enumerate(drawn):
        if i and i % rows == 0:
            x0, y0 = x0 + column_width, 0.0

        def xy(offset, elevation, x0=x0, y0=y0, datum=datum):
            return x0 + offset, y0 + (elevation - datum) * scale
        height = (top - datum) * scale
        dxf.line("KPG_DATUM", *xy(-s.left, datum), *xy(s.right, datum))
        dxf.line("KPG_DATUM", *xy(-s.left, datum), *xy(-s.left, top))
        dxf.line("KPG_CENTER", *xy(0, datum), *xy(0, top))
        dxf.text("KPG_TEXT", x0 - s.left, y0 - 3.4 * text, text, f"DL={datum:.2f}")
        dxf.text("KPG_TEXT", x0 - 2.5 * text, y0 - 5.6 * text, 1.3 * text, s.name)
        k = ceil(-s.left / tick)
        while k * tick <= s.right + 1e-9:
            dxf.line("KPG_DATUM", x0 + k * tick, y0, x0 + k * tick, y0 - 0.5 * text)
            dxf.text("KPG_TEXT", x0 + k * tick - text, y0 - 1.7 * text, 0.7 * text, f"{k * tick:g}")
            k += 1
        level = ceil(datum)
        while level <= top + 1e-9:
            dxf.line("KPG_DATUM", x0 - s.left, y0 + (level - datum) * scale, x0 - s.left - 0.5 * text, y0 + (level - datum) * scale)
            dxf.text("KPG_TEXT", x0 - s.left - 5 * text, y0 + (level - datum) * scale - 0.35 * text, 0.7 * text, f"{level:.2f}")
            level += 1
        center = interpolate(runs, 0.0)
        if center is not None:
            dxf.text("KPG_TEXT", x0 + 0.5 * text, y0 + height + 0.5 * text, text, f"GH={center:.3f}")
        for line in lines:
            if len(line) >= 2:
                dxf.polyline("KPG_GROUND", [xy(o, z) for o, z, _ in line])
            else:
                dxf.point("KPG_GROUND", *xy(line[0][0], line[0][1]))
        if with_points and raw is not None:
            for o, z in zip(raw[0].tolist(), raw[1].tolist()):
                dxf.point("KPG_POINTS", *xy(o, z))
        y0 += height + 10 * text + 2
    dxf.save(path)


def draw_plan(vertices, sections, path, text):
    """횡단 위치 확인용 평면도. 도면 X=동, Y=북 실제 좌표."""
    dxf = Dxf()
    for name, color in (("KPG_CENTERLINE", 1), ("KPG_SECTION_LINE", 3), ("KPG_TEXT", 2)):
        dxf.layer(name, color)
    dxf.polyline("KPG_CENTERLINE", vertices)
    for s in sections:
        left, right = s.at(-s.left), s.at(s.right)
        dxf.line("KPG_SECTION_LINE", *left, *right)
        dxf.text("KPG_TEXT", right[0] + text, right[1], text, s.name)
    dxf.save(path)


def cross_sections(cfg, run, stage, args):
    plane = Plane(cfg)
    group = cfg.section("sections")
    band = positive(group.get("band_m", 0.15), "sections.band_m")
    step = positive(group.get("step_m", 0.05), "sections.step_m")
    statistic = choice(group.get("statistic", "median"), ("median", "min", "mean"), "sections.statistic")
    min_points = int(positive(group.get("min_points_per_bin", 1), "sections.min_points_per_bin"))
    tolerance = float(number(group.get("simplify_m", 0.01), "sections.simplify_m"))
    max_gap = positive(group.get("max_gap_m", 0.5), "sections.max_gap_m")
    min_coverage = positive(group.get("min_coverage", 0.8), "sections.min_coverage")
    with_points = boolean(group.get("dxf_points", True), "sections.dxf_points")
    if tolerance < 0 or max_gap < step:
        raise InputError("sections.simplify_m은 0 이상, max_gap_m은 step_m 이상이어야 합니다")
    vertices = read_centerline(cfg, run, plane)
    if run.errors:
        return
    sections = make_sections(cfg, vertices)
    run.summary(f"중심선 꼭짓점 {len(vertices)}개, 횡단 {len(sections)}개 ({sections[0].name} ~ {sections[-1].name})")
    try:
        collect(cfg, run, plane, sections, band)
    except ProjError as exc:
        raise InputError(f"점군 좌표 변환 실패: {exc}") from exc
    profile_rows, summary, drawn = [], [], []
    for s in sections:
        profile, raw, per_bin = build_profile(s, step, statistic, min_points)
        total_bins = ceil((s.left + s.right) / step)
        row = dict(station=s.name, station_m=round(s.station, 3), center_easting_m=round(s.center[0], 3),
                   center_northing_m=round(s.center[1], 3),
                   azimuth_right_deg=round(degrees(atan2(s.normal[0], s.normal[1])) % 360, 3),
                   points=0 if raw is None else len(raw[0]), filled_bins=len(profile), total_bins=total_bins,
                   coverage=round(len(profile) / total_bins, 3), median_points_per_bin=per_bin)
        summary.append(row)
        if not profile:
            row["note"] = "점 없음"
            run.warn("section_empty", "이 횡단 띠 안에 점이 없습니다", point=s.name)
            continue
        runs = split_runs(profile, max_gap)
        gaps = [b[0][0] - a[-1][0] for a, b in zip(runs, runs[1:])]
        edges = [profile[0][0] + s.left, s.right - profile[-1][0]]
        elevations = [p[1] for p in profile]
        datum = float(floor(min(elevations) - 1.0))
        center = interpolate(runs, 0.0)
        row.update(gaps=len(gaps), largest_gap_m=round(max(gaps + edges), 3), min_elevation_m=round(min(elevations), 3),
                   max_elevation_m=round(max(elevations), 3), datum_m=datum,
                   center_elevation_m=None if center is None else round(center, 3))
        if row["coverage"] < min_coverage:
            run.warn("section_coverage", f"거리 칸의 {row['coverage']:.0%}만 점이 있습니다(기준 {min_coverage:.0%}). "
                     f"가장 큰 빈 구간 {row['largest_gap_m']} m", point=s.name)
        for o, z, count in profile:
            e, n = s.at(o)
            profile_rows.append(dict(station=s.name, offset_m=round(o, 3), elevation_m=round(z, 3), points=count,
                                     easting_m=round(e, 3), northing_m=round(n, 3)))
        drawn.append((s, runs, [simplify(r, tolerance) for r in runs], raw, datum, float(ceil(max(elevations) + 0.5))))
    write_csv(run.path / "section_summary.csv", SUMMARY_FIELDS, summary)
    if not drawn:
        raise InputError("지반선을 만든 횡단이 없습니다")
    write_csv(stage / "section_profile.csv", PROFILE_FIELDS, profile_rows)
    draw_sections(drawn, group, stage / "sections.dxf", with_points)
    draw_plan(vertices, sections, stage / "section_plan.dxf", positive(group.get("text_height_m", 0.3), "sections.text_height_m"))
    run.summary(f"지반선 {len(drawn)}/{len(sections)}개 작성, 칸 {step:g} m, 띠 반폭 {band:g} m, 대표값 {statistic}")
    return "횡단 지반선 DXF·CSV"
