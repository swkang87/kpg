"""cross-sections: 점군에서 측점별 횡단 지반선과 중심선 종단 지반선을 뽑아 ZWCAD용 DXF와 CSV로 낸다.

입력은 중심선(꼭짓점 CSV 또는 DXF의 선, kpg.centerline), 측점 간격, 좌우 폭이다. DXF에 횡단선을 직접 그려 줄 수도 있다.
횡단선 양쪽 band_m 안의 점을 (중심선 기준 거리, 높이)로 옮기고, 거리 step_m 칸마다 대표 높이를
구해 지반선을 만든다. 왼쪽 거리는 음수, 오른쪽은 양수다(측점이 커지는 방향을 볼 때).
종단은 측점에서는 그 횡단의 중심 높이를, 측점 사이에서는 중심선을 따라가는 좁은 띠의 중앙값을 쓴다.
"""
from concurrent.futures import CancelledError
from dataclasses import dataclass, field
from math import atan2, ceil, degrees, floor, hypot

from pyproj import Transformer
from pyproj.exceptions import ProjError

from .centerline import TOLERANCE, Route, read_route, station_value
from .config import InputError, boolean, choice, number, positive, required
from .crs import Plane, projected
from .dxf import Dxf
from .marks import table
from .report import write_csv
from .sheets import draw_profile, draw_section_sheets, drawing_style

PROFILE_FIELDS = ("station", "offset_m", "elevation_m", "points", "easting_m", "northing_m")
SUMMARY_FIELDS = ("station", "station_m", "center_easting_m", "center_northing_m", "azimuth_right_deg",
                  "left_m", "right_m", "points", "filled_bins", "total_bins", "coverage", "median_points_per_bin", "gaps",
                  "largest_gap_m", "min_elevation_m", "max_elevation_m", "center_elevation_m", "datum_m", "note")
MEASURED_COLUMNS = dict(name="점명", x_north="X", y_east="Y", h="H")
COMPARE_FIELDS = ("point", "station", "offset_m", "line_distance_m", "centerline_station_m", "easting_m", "northing_m",
                  "measured_h_m", "cloud_h_m", "dh_m", "basis", "cloud_se_m", "left_h_m", "right_h_m", "cloud_step_m",
                  "left_points", "right_points", "left_radius_m", "right_radius_m", "roughness_m", "note")
STEP_FIELDS = ("station", "left_point", "right_point", "offset_m", "width_m", "measured_step_m", "cloud_step_m", "diff_m")
COMPARE_SUMMARY_FIELDS = ("station", "points", "compared", "mean_dh_m", "std_dh_m", "rmse_dh_m", "max_abs_dh_m",
                          "steps", "rmse_step_diff_m", "max_abs_step_diff_m")
LONG_FIELDS = ("station_m", "station", "elevation_m", "points", "easting_m", "northing_m", "basis")
SIDE_NAMES = dict(left="왼쪽", right="오른쪽")
CHUNK = 2_000_000


def whole(value, label, minimum=1):
    if type(value) is not int or value < minimum:
        raise InputError(f"{label}: {minimum} 이상의 정수가 필요합니다 (입력 {value!r})")
    return value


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
    band: float = None     # 횡단선 앞뒤로 쓰는 폭. None이면 sections.band_m
    note: str = ""

    @property
    def normal(self):
        """오른쪽 방향 단위 벡터. 북쪽으로 진행하면 동쪽이 오른쪽이다. 도면에 그린 횡단선이면 그 선의 방향이다."""
        return self.tangent[1], -self.tangent[0]

    def at(self, offset):
        ne, nn = self.normal
        return self.center[0] + offset * ne, self.center[1] + offset * nn


@dataclass
class Probe:
    """실측점 하나. 주변 점군의 (동 차이, 북 차이, 높이) 조각을 모은다."""
    name: str
    e: float
    n: float
    h: float
    parts: list = field(default_factory=list)
    section: object = None
    offset: float = None
    along: float = None
    chainage: float = None
    tangent: tuple = None
    sides: dict = field(default_factory=dict)       # 평면으로 잡힌 면: {"left"|"right": 맞춤 결과}
    loose: dict = field(default_factory=dict)       # 평면으로 잡히지 않은 쪽의 대략 높이
    result: dict = field(default_factory=dict)


@dataclass
class Sheet:
    """도면에 그릴 횡단 하나. grounds는 [(레이어, [선, ...])]이고 선은 (거리, 높이, 점 수)의 목록이다."""
    section: Section
    grounds: list
    datum: float
    top: float
    center: float = None
    raw: tuple = None
    measured: list = field(default_factory=list)


def station_name(station, base):
    """국내 관례의 측점명: No.3, No.3+10.5 (base m마다 번호가 하나씩 오른다)."""
    k = floor((station + 1e-6) / base)
    rest = station - k * base
    if abs(rest) < 0.0005:
        return f"No.{k}"
    return f"No.{k}+" + f"{rest:.3f}".rstrip("0").rstrip(".")


def start_station(group):
    """(중심선 첫 꼭짓점의 측점 거리, 측점 번호 하나의 길이)"""
    base = positive(group.get("station_base_m", 20), "sections.station_base_m")
    start = station_value(group.get("start_station_m", 0), base, "sections.start_station_m")
    if start < 0:
        raise InputError("sections.start_station_m은 0 이상이어야 합니다")
    return start, base


def make_sections(cfg, route, drawn=()):
    """횡단 목록. 측점 간격·끝점·추가 측점에는 중심선에 직각인 횡단을, 도면에 그린 횡단선(drawn)에는 그 선대로 낸다."""
    group = cfg.section("sections")
    start, base = start_station(group)
    total = route.total
    extra = group.get("extra_stations_m", [])
    if not isinstance(extra, list):
        raise InputError("sections.extra_stations_m은 측점 거리(m) 목록이어야 합니다")
    # 도면에 횡단선을 그려 주었으면 측점 간격은 없어도 된다(그린 선만 낸다).
    interval = group.get("interval_m")
    if interval is not None or not drawn:
        interval = positive(required(group, "interval_m"), "sections.interval_m")
    # 좌표는 mm로 적히므로 중심선 길이가 측점 간격의 배수에서 1 mm쯤 어긋난다. 그 차이로 끝 측점이 빠지거나
    # 같은 자리에 측점이 둘 생기지 않게 TOLERANCE 안은 같은 위치로 본다.
    wanted = set()
    if interval is not None:
        wanted = {round(k * interval, 3)
                  for k in range(ceil((start - TOLERANCE) / interval), floor((start + total + TOLERANCE) / interval) + 1)}

    def add(value):
        if not any(abs(value - w) < TOLERANCE for w in wanted):
            wanted.add(round(value, 3))
    if boolean(group.get("include_ends", True), "sections.include_ends"):
        add(start)
        add(start + total)
    for value in extra:
        s = station_value(value, base, "sections.extra_stations_m")
        if not start - TOLERANCE <= s <= start + total + TOLERANCE:
            raise InputError(f"추가 측점 {s} m가 중심선 범위({start} ~ {start + total:.3f}) 밖입니다")
        add(s)
    sections = []
    for line in drawn:
        s = round(start + line["distance"], 3)
        if any(abs(s - other.station) < TOLERANCE for other in sections):
            raise InputError(f"도면의 횡단선 두 개가 같은 측점({station_name(s, base)})에서 중심선과 만납니다")
        wanted -= {w for w in wanted if abs(w - s) < TOLERANCE}       # 같은 측점이면 그린 선이 우선이다
        note = "도면의 횡단선" + (f"(직각에서 {line['skew']:g}도)" if line["skew"] >= 0.05 else "")
        sections.append(Section(station_name(s, base), s, line["center"], line["tangent"], line["left"], line["right"], note=note))
    if wanted:
        left = positive(required(group, "left_m"), "sections.left_m")
        right = positive(required(group, "right_m"), "sections.right_m")
        for s in wanted:
            center, tangent = route.locate(s - start, f"측점 {s} m")
            sections.append(Section(station_name(s, base), s, center, tangent, left, right))
    if not sections:
        raise InputError(f"중심선 범위({start:g} ~ {start + total:.3f} m)에 측점이 하나도 없습니다. "
                         "sections.interval_m, include_ends, extra_stations_m을 확인하세요")
    return sorted(sections, key=lambda s: s.station)


def make_strips(cfg, route, sections):
    """종단용 띠. 측점 사이의 지반고를 뽑을 위치마다 중심선 좌우 half_width_m, 앞뒤 step_m/2의 작은 횡단을 만든다.

    횡단이 있는 측점에는 만들지 않는다(그 측점의 지반고는 횡단 중심 높이를 쓴다. 두 도면의 값이 같아야 하므로).
    """
    group = cfg.section("profile")
    step = positive(group.get("step_m", 1.0), "profile.step_m")
    half = positive(group.get("half_width_m", 0.25), "profile.half_width_m")
    start, _ = start_station(cfg.section("sections"))
    wanted = {round(k * step, 3) for k in range(ceil((start - TOLERANCE) / step), floor((start + route.total + TOLERANCE) / step) + 1)}
    for end in (start, start + route.total):
        if not any(abs(end - w) < TOLERANCE for w in wanted):
            wanted.add(round(end, 3))
    stations = sorted(s.station for s in sections)
    strips = []
    for c in sorted(wanted):
        if any(abs(c - s) < TOLERANCE for s in stations):
            continue
        center, tangent = route.locate(c - start, f"측점 {c} m")
        strips.append(Section("", c, center, tangent, half, half, band=step / 2))
    return strips


def cloud_classes(group):
    value = required(group, "classes")
    if value == "all":
        return None
    if not isinstance(value, list) or not value or any(type(v) is not int or not 0 <= v <= 255 for v in value):
        raise InputError("pointcloud.classes는 all 또는 분류 번호 목록이어야 합니다 (지면은 보통 [2])")
    return set(value)


def horizontal(crs):
    return crs.sub_crs_list[0] if crs.is_compound else crs


def plane_gap(stored, wanted, corners):
    """LAS에 기록된 좌표계와 설정한 좌표계가 같은 평면 좌표를 주는지 본다. 파일 범위의 점을 한쪽에서 다른 쪽으로
    변환했을 때 움직이는 최대 거리(m)를 돌려준다. 0이면 같은 좌표계다. 견줄 수 없으면(지역 좌표계 등) None.

    이름이나 정의를 글자로 견주면 안 된다. LAS는 좌표계를 옛 표기(WKT1)로 적는데, 그 표기에는 축 순서가 없어서
    EPSG:5187(북, 동 순서로 정의됨)을 적었다 읽으면 pyproj가 '다른 좌표계'라고 답한다."""
    if stored.equals(wanted, ignore_axis_order=True):
        return 0.0
    try:
        transformer = Transformer.from_crs(stored, wanted, always_xy=True)
        return max(hypot(mx - x, my - y) for (x, y), (mx, my) in
                   ((corner, transformer.transform(*corner, errcheck=True)) for corner in corners))
    except (ProjError, ValueError, OverflowError):
        return None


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
        try:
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
                else:
                    low, high = header.mins, header.maxs
                    gap = plane_gap(horizontal(stored), cloud_crs, [
                        (low[0], low[1]), (high[0], high[1]), ((low[0] + high[0]) / 2, (low[1] + high[1]) / 2)])
                    if gap is None and (horizontal(stored).is_projected or horizontal(stored).is_geographic):
                        raise InputError(f"점군에 기록된 좌표계 {horizontal(stored).name}의 좌표를 pointcloud.crs "
                                         f"{cloud_crs.name}로 바꿔 볼 수 없습니다. 점군의 좌표계와 좌표 범위를 확인하세요")
                    if gap is None:
                        run.warn("cloud_crs", f"점군에 기록된 좌표계({horizontal(stored).name})가 지역 좌표계라 pointcloud.crs와 "
                                 "견줄 수 없습니다. 설정값을 사용합니다")
                    elif gap > 0.001:
                        raise InputError(f"점군에 기록된 좌표계 {horizontal(stored).name}와 pointcloud.crs "
                                         f"{cloud_crs.name}가 다릅니다(이 점군 범위에서 좌표가 {gap:.3f} m 차이)")
                    elif not horizontal(stored).equals(cloud_crs, ignore_axis_order=True):
                        run.note(f"점군에 기록된 좌표계 {horizontal(stored).name}: 표기는 다르지만 pointcloud.crs와 같은 좌표를 줌")
                total = 0
                for chunk in reader.chunk_iterator(CHUNK):
                    total += len(chunk)
                    yield (np.asarray(chunk.x, dtype=np.float64), np.asarray(chunk.y, dtype=np.float64),
                           np.asarray(chunk.z, dtype=np.float64), np.asarray(chunk.classification, dtype=np.int16))
                # 복사가 중간에 끊긴 파일은 앞부분만 읽히고도 오류가 나지 않을 수 있다.
                if total != header.point_count:
                    raise InputError(f"점군 파일이 잘렸습니다: 머리글의 점 수 {header.point_count}개, 실제로 읽은 점 {total}개")
        except InputError:
            raise
        except Exception as exc:               # laspy·lazrs가 내는 오류는 종류가 여럿이라 한데 받아 사유를 남긴다
            raise InputError(f"점군 파일을 읽지 못했습니다(손상되었거나 LAS/LAZ가 아님): {type(exc).__name__}: {exc}") from exc
    elif suffix in (".txt", ".xyz", ".csv"):
        with path.open(encoding="utf-8-sig") as stream:
            first = stream.readline()
        try:
            data = np.loadtxt(path, delimiter="," if "," in first else None, ndmin=2, encoding="utf-8-sig")
        except ValueError as exc:
            raise InputError(f"텍스트 점군은 머리글 없이 E N H [분류] 숫자 열이어야 합니다: {exc}") from exc
        if data.shape[1] < 3:
            raise InputError("텍스트 점군에는 E N H 세 열이 필요합니다")
        if not np.isfinite(data[:, :3]).all():
            raise InputError(f"텍스트 점군에 숫자가 아닌 값(nan, inf)이 {int((~np.isfinite(data[:, :3])).any(axis=1).sum())}행 있습니다")
        classes = None
        if data.shape[1] == 4:
            if not (np.isfinite(data[:, 3]).all() and (data[:, 3] == np.round(data[:, 3])).all()
                    and ((data[:, 3] >= 0) & (data[:, 3] <= 255)).all()):
                raise InputError("텍스트 점군의 넷째 열은 분류 번호(0~255의 정수)여야 합니다. 색이나 강도라면 그 열을 지우세요")
            classes = data[:, 3].astype(np.int16)
        elif data.shape[1] > 4:
            # E N H R G B 같은 파일의 넷째 열(R)을 분류로 읽으면 R=2인 점만 '지면'으로 남는다.
            run.note(f"텍스트 점군이 {data.shape[1]}열이라 넷째 열을 분류로 보지 않음 (E N H 분류 네 열일 때만 분류로 읽는다)")
        yield data[:, 0], data[:, 1], data[:, 2], classes
    else:
        raise InputError(f"지원하지 않는 점군 형식입니다: {path.suffix} (.las .laz .txt .xyz .csv)")


def chainage(vertices, start, e, n):
    """점을 중심선에 내린 발의 측점 거리(m)와 그 구간의 진행 방향. 가장 가까운 구간을 쓴다."""
    best, done = None, start
    for a, b in zip(vertices, vertices[1:]):
        de, dn = b[0] - a[0], b[1] - a[1]
        length = hypot(de, dn)
        t = min(max(((e - a[0]) * de + (n - a[1]) * dn) / length, 0.0), length)
        gap = hypot(e - a[0] - t * de / length, n - a[1] - t * dn / length)
        if best is None or gap < best[0]:
            best = (gap, done + t, (de / length, dn / length))
        done += length
    return best[1], best[2]


def read_measured(cfg, run, plane, sections, vertices, start, max_distance):
    """실측점 CSV(점명, X=북, Y=동, H)를 읽고 가장 가까운 횡단에 배정한다."""
    probes, seen = [], set()
    for row, raw in table(cfg, run, "measured", MEASURED_COLUMNS, True):
        try:
            name = raw["name"].strip()
            if not name or name in seen:
                raise InputError(f"실측 점명이 비었거나 중복입니다: {raw['name']!r}")
            seen.add(name)
            e, n, h = (float(number(raw[k], k)) for k in ("y_east", "x_north", "h"))
            plane.check(e, n)
            probes.append(Probe(name, e, n, h))
        except InputError as exc:
            run.error("measured_row", exc, source="measured", row=row, point=raw.get("name", ""))
    for p in probes:
        p.chainage, p.tangent = chainage(vertices, start, p.e, p.n)
        best = None
        for s in sections:
            de, dn = p.e - s.center[0], p.n - s.center[1]
            along = de * s.tangent[0] + dn * s.tangent[1]
            offset = de * s.normal[0] + dn * s.normal[1]
            if abs(along) <= max_distance and -s.left <= offset <= s.right and (best is None or abs(along) < abs(best[1])):
                best = (s, along, offset)
        if best:
            p.section, p.along, p.offset = best
    return probes


def fit_plane(u, v, z):
    """평면 z = a + b·u + c·v를 맞춘다. 원점 높이 a, 잔차 표준편차, a의 표준오차, 버린 점 비율, 계수를 돌려준다.

    점이 20개 이상이면 평면에서 크게 벗어난 점(잔차가 강건 표준편차의 3배 또는 1 cm 중 큰 값 초과)을 버리고 다시 맞춘다.
    모서리가 뭉개진 구간의 점 몇 개가 평면을 기울이는 것을 막기 위해서다. 점이 그보다 적을 때 버리면 남은 점에
    평면이 지나치게 잘 맞아 표준오차가 실제보다 작게 나오므로 버리지 않는다.
    점이 한 줄로 늘어서 평면이 정해지지 않으면 None이다. 그런 곳의 중앙값은 경사만큼 틀리므로 대신 쓰지 않는다.
    stepped는 그 점들이 평면보다 단차(높이 두 개)에 훨씬 잘 맞는다는 표시다.
    """
    import numpy as np
    count = len(z)
    if count < 6:
        return None
    design = np.column_stack([np.ones(count), u, v])
    keep = np.ones(count, dtype=bool)

    def solve():
        solution, _, rank, _ = np.linalg.lstsq(design[keep], z[keep], rcond=None)
        return solution if rank == 3 else None
    for _ in range(6):
        solution = solve()
        if solution is None or count < 20:
            break
        residual = np.abs(z - design @ solution)
        used = int(keep.sum())                # 맞춤이 잔차를 줄이는 만큼(자유도 3) 기준을 넓힌다
        wanted = residual <= max(3 * 1.4826 * float(np.median(residual[keep])) * (used / (used - 3)) ** 0.5, 0.01)
        if wanted.sum() < 6 or (wanted == keep).all():
            break
        keep = wanted
    else:
        solution = solve()                 # 마지막에 바뀐 점 집합으로 한 번 더 맞춘다
    used = int(keep.sum())
    if solution is None or used <= 3:
        return None
    residual = z[keep] - design[keep] @ solution
    rough = float(np.sqrt(residual @ residual / (used - 3)))
    # 높이가 다른 두 면에 걸친 점들은 기울어진 평면 하나로도 그럴듯하게 맞는다(늘인 높이는 두 면 어느 쪽도 아니다).
    # 횡단 방향으로 둘로 갈라 높이 두 개로 맞춘 쪽이 훨씬(잔차 제곱합 1/4 미만) 잘 맞으면 평면이 아니라 단차다.
    stepped = False
    if used >= 6:
        order = np.argsort(u[keep], kind="stable")
        level = (z[keep] - solution[2] * v[keep])[order]
        total, squares, k = np.cumsum(level), np.cumsum(level ** 2), np.arange(3, used - 2)
        split = (squares[k - 1] - total[k - 1] ** 2 / k
                 + squares[-1] - squares[k - 1] - (total[-1] - total[k - 1]) ** 2 / (used - k))
        stepped = float(split.min()) < 0.25 * float(residual @ residual)
    # 점이 적으면 잔차 표준편차 자체가 부정확하다. 그만큼(자유도 used-3의 t 분포 95% 폭에 맞춰) 표준오차를 키운다.
    error = rough * float(np.sqrt(np.linalg.inv(design[keep].T @ design[keep])[0, 0])) * (1 + 1.5 / (used - 3))
    return dict(h=float(solution[0]), rough=rough, error=error, dropped=1 - used / count, plane=solution, stepped=stepped)


def side_height(u, v, z, radii, min_points, planar):
    """꺾임선 한쪽 면의 높이. 실측점에 가장 가까운 점들에서 시작해 반경을 넓히며 평면을 맞춘다.

    - 잔차 표준편차가 planar 이하, 버린 점이 1/4 이하이고 단차로 보이지 않는(fit_plane) 첫 반경의 평면을 받아들인다.
    - 그 뒤로 넓힌 맞춤은 정밀도를 높이려는 것이다. 잔차가 처음의 3배(또는 1 cm)를 넘거나, 처음에 평면 위에 있던
      가까운 점들이 새 평면에서 그만큼 벗어나면 다른 면이 섞이기 시작한 것이므로 그 전 반경에서 멈춘다.
      3배인 까닭: 점 10개로 구한 처음 잔차는 우연히 작게 나올 수 있어, 2배로는 멀쩡한 면에서도 자주 멈춘다.
    (맞춤 결과 또는 None, 평면으로 잡히지 않았을 때 가까운 점들의 대략 높이 또는 None)을 돌려준다.
    맞춤 결과의 stray는 실측점에 가장 가까운 min_points개 가운데 평면에서 벗어난 점들의 잔차다. 그 점들이
    모서리의 뭉개진 구간인지, 잡지 못한 다른 면인지는 반대쪽 면을 알아야 가릴 수 있어 find_sides가 판정한다.
    """
    import numpy as np
    distance = np.hypot(u, v)
    order = np.argsort(distance, kind="stable")
    nearest = order[distance[order] <= radii[-1]][:min_points]
    if len(nearest) < min_points:
        return None, (float(np.median(z[nearest])) if len(nearest) >= 3 else None)
    start = float(distance[nearest[-1]])
    best = limit = on_plane = None

    def off(plane, index):
        return z[index] - (plane[0] + plane[1] * u[index] + plane[2] * v[index])
    for radius in [start] + [r for r in radii if r > start]:
        inside = distance <= radius
        fit = fit_plane(u[inside], v[inside], z[inside])
        accepted = fit is not None and fit["rough"] <= planar and fit["dropped"] <= 0.25 and not fit["stepped"]
        if accepted and best is not None:
            accepted = fit["rough"] <= limit and float(np.sqrt((off(fit["plane"], on_plane) ** 2).mean())) <= limit
        if not accepted:
            if best is not None:
                break
            continue
        if best is None:
            limit = max(3 * fit["rough"], 0.01)
            residual = off(fit["plane"], nearest)
            on_plane = nearest[np.abs(residual) <= limit]
            if len(on_plane) < 3:              # 가까운 점이 거의 다 평면 밖이면 이 평면은 실측점 옆의 면이 아니다
                break
            stray = residual[np.abs(residual) > limit]
        best = dict(h=fit["h"], rough=fit["rough"], error=fit["error"], points=int(inside.sum()), radius=radius, stray=stray)
    if best is None:
        return None, float(np.median(z[nearest]))
    best["near"] = float(np.median(z[nearest]))
    return best, None


def find_sides(probe, radius, guard, planar, min_points):
    """실측점의 왼쪽 면과 오른쪽 면을 따로 맞춰 실측점 위치의 높이 후보를 구한다(probe.sides, probe.loose).

    실측점은 경계석 모서리, 측구 구석, 법면 꺾임점처럼 꺾임선 위에 찍는 것이 보통이다. 주변 점을 한꺼번에 쓰면
    위아래 면이 섞이므로, 중심선과 나란한 꺾임선을 가정해 좌우로 나눈다. 꺾임선에서 guard 안쪽의 점은 모서리가
    뭉개진 구간이라 쓰지 않는다.

    가까운 점들이 평면에서 벗어나 있을 때(stray)의 판정:
    - 벗어난 점이 반대쪽 면을 향해, 두 면의 높이 차 안에서 벗어나 있으면 모서리가 guard보다 넓게 뭉개진 것이다. 쓴다.
    - 그렇지 않은 점이 30%를 넘으면, 맞춘 평면은 실측점 옆의 면이 아니라 그 너머의 면이다(점이 드문 좁은 면을
      건너뛴 경우). 그 쪽은 평면으로 잡지 못한 것으로 친다.
    점은 있는데 평면으로 잡히지 않은 쪽은 가까운 점들의 중앙값을 대략 높이로 남긴다(loose). 그 값은 대조에 쓰지 않고,
    실측점이 어느 쪽 면에 놓였는지 가리는 데만 쓴다.
    """
    import numpy as np
    probe.sides, probe.loose, probe.result = {}, {}, {}
    if not probe.parts:
        probe.result["note"] = "주변에 점 없음"
        return
    de, dn, h = (np.concatenate([part[i] for part in probe.parts]) for i in range(3))
    tangent = probe.tangent
    u = de * tangent[1] - dn * tangent[0]              # 횡단 방향(오른쪽 +)
    v = de * tangent[0] + dn * tangent[1]              # 진행 방향
    radii, r = [], max(2 * guard, 0.06)
    while r < radius:
        radii.append(r)
        r *= 1.5
    radii.append(radius)
    found = {}
    for name, mask in (("left", u < -guard), ("right", u > guard)):
        found[name], level = side_height(u[mask], v[mask], h[mask], radii, min_points, planar)
        if level is not None:
            probe.loose[name] = level
    for name, other in (("left", "right"), ("right", "left")):
        side = found[name]
        if side is None:
            continue
        stray = side.pop("stray")
        toward = found[other]["h"] - side["h"] if found[other] else probe.loose.get(other, side["h"]) - side["h"]
        slack = max(3 * side["rough"], 0.01)
        blurred = (stray * np.sign(toward) > 0) & (np.abs(stray) <= abs(toward) + slack)
        if (~blurred).sum() > 0.3 * min_points:
            probe.loose[name] = side["near"]
        else:
            probe.sides[name] = side
            probe.result.update({f"{name}_h_m": side["h"], f"{name}_points": side["points"],
                                 f"{name}_radius_m": side["radius"]})
    if not probe.sides:
        probe.result["note"] = (f"실측점 옆의 점들이 한 평면을 이루지 않음(잔차 기준 {planar:g} m)" if probe.loose
                                else f"반경 {radius:g} m 안에 점이 거의 없음")


def candidates_of(probe, break_m):
    """실측점 위치의 점군 높이 후보. 평면으로 잡힌 면이 먼저 오고, 서로 break_m 안에서 같은 높이는 하나로 친다."""
    heights = [side["h"] for side in probe.sides.values()]
    if len(heights) == 2 and abs(heights[1] - heights[0]) <= break_m:
        heights = [sum(heights) / 2]
    if heights:
        heights += [level for level in probe.loose.values() if all(abs(level - value) > break_m for value in heights)]
    return heights


def height_offset(probes, break_m, window=0.10):
    """점군 전체가 실측보다 얼마나 높은가(치우침, m)와 그 값에 동의하는 실측점 수.

    단차 위의 실측점은 위 면과 아래 면 중 어느 것과 비교할지 정해야 한다. 실측 높이에 그냥 가까운 쪽을 고르면,
    점군 전체가 단차의 절반 넘게 위아래로 밀려 있을 때(지오이드, 기준점 문제) 모든 점에서 같은 쪽 면이 뽑혀
    단차까지 틀리게 나온다. 그래서 먼저 치우침을 구한다. 실측점마다 후보(이어진 면이면 하나, 단차면 둘)를 내고,
    폭 window 안에 가장 많은 실측점의 후보가 모이는 값을 고른다. 같은 수면 0에 가까운 쪽이다.
    """
    candidates = [(value - p.h, index) for index, p in enumerate(probes) for value in candidates_of(p, break_m)]
    if not candidates:
        return None, 0
    grouped = {}
    for value, index in candidates:
        grouped.setdefault(index, []).append(value)
    candidates.sort()
    best, start, inside = None, 0, {}
    for value, index in candidates:
        inside[index] = inside.get(index, 0) + 1
        while value - candidates[start][0] > window:
            left = candidates[start][1]
            inside[left] -= 1
            if not inside[left]:
                del inside[left]
            start += 1
        middle = (value + candidates[start][0]) / 2
        if best is None or (len(inside), -abs(middle)) > (best[0], -abs(best[1])):
            best = (len(inside), middle, value)
    count, offset, _ = best
    # 창의 가운데에서 시작해, 실측점마다 가장 가까운 후보 하나만 골라 그 중앙값으로 다듬는다.
    for _ in range(3):
        picked = sorted(min((abs(value - offset), value) for value in values)[1] for values in grouped.values())
        offset = picked[len(picked) // 2] if len(picked) % 2 else (picked[len(picked) // 2 - 1] + picked[len(picked) // 2]) / 2
    return offset, count


def resolve(probe, offset, break_m, max_se):
    """좌우 후보에서 실측점과 비교할 점군 높이를 정한다.

    - 두 면의 높이가 break_m 안에서 같으면(평지, 꺾임점): 두 값의 평균
    - 다르면(단차): 점군 전체의 치우침 offset을 뺀 뒤 실측 높이에 가까운 쪽 면. 두 면의 차이는 cloud_step_m에 남긴다.
    - 한쪽 면만 평면으로 잡혔으면 그 면. 다만 반대쪽에 높이가 다른 점들이 있고 실측 높이가 그쪽에 더 가까우면,
      실측점이 놓인 면을 잡지 못한 것이므로 높이를 내지 않는다(엉뚱한 면과 비교하지 않는다).
    구한 높이의 표준오차가 max_se보다 크면 믿을 수 없으므로 높이를 내지 않는다.
    """
    sides, result = probe.sides, probe.result
    if not sides:
        return
    used = list(sides.values())
    name = next(iter(sides))
    basis = SIDE_NAMES[name] + "만"
    if len(sides) == 2:
        step = sides["right"]["h"] - sides["left"]["h"]
        result["cloud_step_m"] = step
        if abs(step) <= break_m:
            basis = "양쪽"
        else:
            name = min(sides, key=lambda k: abs(sides[k]["h"] - offset - probe.h))
            used, basis = [sides[name]], SIDE_NAMES[name]
    else:
        other = "right" if name == "left" else "left"
        level = probe.loose.get(other)
        if level is not None and abs(level - used[0]["h"]) > break_m:
            if abs(level - offset - probe.h) < abs(used[0]["h"] - offset - probe.h):
                result.update(basis="", note=f"실측점이 놓인 {SIDE_NAMES[other]} 면(대략 {level:.2f} m)이 평면으로 잡히지 않아 "
                                             "대조하지 않음")
                return
            result["note"] = f"{SIDE_NAMES[other]}은 평면으로 잡히지 않음(대략 {level - used[0]['h']:+.2f} m)"
    value = sum(s["h"] for s in used) / len(used)
    error = sum(s["error"] ** 2 for s in used) ** 0.5 / len(used)
    result.update(basis=basis, cloud_se_m=error, roughness_m=max(s["rough"] for s in used))
    if error > max_se:
        result["note"] = f"점군 높이가 불확실해 대조하지 않음(표준오차 {error:.3f} m, 기준 {max_se:g} m)"
        return
    result.update(cloud_h_m=value, dh_m=value - probe.h)


def evaluate(probe, radius, guard, break_m, planar, min_points, max_se=0.02, offset=0.0):
    """실측점 하나의 점군 높이(검사용). 여러 점을 다룰 때는 find_sides, height_offset, resolve 순서로 쓴다."""
    find_sides(probe, radius, guard, planar, min_points)
    resolve(probe, offset, break_m, max_se)
    return probe.result


def collect(cfg, run, plane, sections, band, probes=(), reach=0.0, strips=(), *, cancel=None):
    """각 횡단의 띠, 종단용 띠(strips), 각 실측점 주변(reach)에 든 점을 모은다. 점 수에 비례하는 시간만 쓰도록 격자로 먼저 나눈다."""
    import numpy as np
    crossings = len(sections)
    sections = [*sections, *strips]
    bands = [band if s.band is None else s.band for s in sections]
    widest = max(bands)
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
    corners = [s.at(o) for s, half in zip(sections, bands) for o in (-s.left - half, s.right + half)]
    corners += [(p.e + dx, p.n + dy) for p in probes for dx in (-reach, reach) for dy in (-reach, reach)]
    ce, cn = [c[0] for c in corners], [c[1] for c in corners]
    if inverse:
        ce, cn = inverse.transform(ce, cn, errcheck=True)
    margin = widest + 2.0
    box = (min(ce) - margin, max(ce) + margin, min(cn) - margin, max(cn) + margin)
    cell = max(5.0, 2 * widest)
    e0, n0 = min(c[0] for c in corners) - 2 * cell, min(c[1] for c in corners) - 2 * cell
    width = int((max(c[1] for c in corners) - n0) / cell) + 4
    cells = []
    for s, half in zip(sections, bands):
        keys = set()
        steps = int((s.left + s.right + 2 * half) / (cell / 2)) + 2
        for k in range(steps + 1):
            e, n = s.at(-s.left - half + k * (s.left + s.right + 2 * half) / steps)
            ix, iy = int((e - e0) // cell), int((n - n0) // cell)
            keys |= {(ix + dx) * width + iy + dy for dx in (-1, 0, 1) for dy in (-1, 0, 1)}
        cells.append(np.array(sorted(keys), dtype=np.int64))
    # 실측점 주변은 훨씬 좁으므로 잔 격자(한 칸 = 2 x reach)를 따로 쓴다. 반경 reach인 원은 3 x 3칸 안에 든다.
    fine = max(2 * reach, 0.1)
    fine_width = int((max(c[1] for c in corners) - n0) / fine) + 4
    probe_cells = []
    for p in probes:
        ix, iy = int((p.e - e0) // fine), int((p.n - n0) // fine)
        probe_cells.append(np.array(sorted((ix + dx) * fine_width + iy + dy for dx in (-1, 0, 1) for dy in (-1, 0, 1)),
                                    dtype=np.int64))
    probe_all = np.unique(np.concatenate(probe_cells)) if probe_cells else None
    totals = dict(read=0, classed=0, boxed=0, used=0, strips=0)
    seen_classes = {}
    for e, n, h, c in read_cloud(cfg, run, cloud_crs):
        if cancel is not None and cancel.is_set():
            raise CancelledError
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
        for position, (s, wanted, half) in enumerate(zip(sections, cells, bands)):
            lo, hi = np.searchsorted(key, wanted, "left"), np.searchsorted(key, wanted, "right")
            index = np.concatenate([np.arange(a, b) for a, b in zip(lo, hi) if b > a] or [np.empty(0, dtype=np.int64)])
            if not len(index):
                continue
            de, dn = e[index] - s.center[0], n[index] - s.center[1]
            along = de * s.tangent[0] + dn * s.tangent[1]
            off = de * s.normal[0] + dn * s.normal[1]
            inside = (np.abs(along) <= half) & (off >= -s.left) & (off <= s.right)
            if inside.any():
                s.offsets.append(off[inside])
                s.heights.append(h[index][inside])
                totals["used" if position < crossings else "strips"] += int(inside.sum())
        if not probes:
            continue
        key = np.floor((e - e0) / fine).astype(np.int64) * fine_width + np.floor((n - n0) / fine).astype(np.int64)
        near = np.isin(key, probe_all)
        key, e, n, h = key[near], e[near], n[near], h[near]
        order = np.argsort(key, kind="stable")
        key, e, n, h = key[order], e[order], n[order], h[order]
        for p, wanted in zip(probes, probe_cells):
            lo, hi = np.searchsorted(key, wanted, "left"), np.searchsorted(key, wanted, "right")
            index = np.concatenate([np.arange(a, b) for a, b in zip(lo, hi) if b > a] or [np.empty(0, dtype=np.int64)])
            if not len(index):
                continue
            de, dn = e[index] - p.e, n[index] - p.n
            inside = de * de + dn * dn <= reach * reach
            if inside.any():
                p.parts.append((de[inside], dn[inside], h[index][inside]))
    run.note(f"점군 분류별 점 수: {dict(sorted(seen_classes.items())) or '분류 열 없음'}")
    run.summary(f"점군 {totals['read']}점 중 분류 선택 {totals['classed']}점, 횡단 주변 {totals['boxed']}점, 횡단 띠 안 {totals['used']}점"
                + (f", 종단 띠 안 {totals['strips']}점" if strips else ""))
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
    # 오른쪽 끝점도 마지막 칸에 포함한다. 별도 칸으로 세면 충족률이 100%를 넘는다.
    np.minimum(bins, ceil((section.left + section.right) / step) - 1, out=bins)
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


def ground_lines(runs, center, tolerance):
    """도면에 그릴 지반선(단순화한 것). 중심(거리 0)에는 표에 적는 지반고 그대로의 꼭짓점을 둔다.

    단순화만 하면 선이 중심에서 허용차만큼 지반고와 어긋나, 도면에서 잰 중심 높이와 적힌 지반고(GH)가 달라진다.
    """
    lines = []
    for points in runs:
        if center is not None and points[0][0] < 0 < points[-1][0]:
            middle = (0.0, center, 0)
            left = simplify([p for p in points if p[0] < 0] + [middle], tolerance)
            lines.append(left + simplify([middle] + [p for p in points if p[0] > 0], tolerance)[1:])
        else:
            lines.append(simplify(points, tolerance))
    return lines


def interpolate(runs, offset):
    """이어진 구간 안에서만 선형 보간한다. 빈 구간이면 None."""
    for run_points in runs:
        if run_points[0][0] <= offset <= run_points[-1][0]:
            for (x1, y1, _), (x2, y2, _) in zip(run_points, run_points[1:]):
                if x1 <= offset <= x2:
                    return y1 if x2 == x1 else y1 + (y2 - y1) * (offset - x1) / (x2 - x1)
            return run_points[0][1]
    return None


def draw_sections(sheets, group, path, with_points, grounds=(("KPG_GROUND", 3),)):
    """횡단을 아래에서 위로 쌓고, rows_per_column개마다 오른쪽 열로 넘긴다. 도면 단위는 m다.

    grounds는 지반선 레이어와 색이다. 둘 이상이면(여러 점군 비교) 도면 왼쪽 아래에 범례를 그린다.
    """
    rows = whole(group.get("rows_per_column", 10), "sections.rows_per_column")
    text = positive(group.get("text_height_m", 0.3), "sections.text_height_m")
    scale = positive(group.get("vertical_exaggeration", 1), "sections.vertical_exaggeration")
    tick = positive(group.get("offset_tick_m", 5), "sections.offset_tick_m")
    dxf = Dxf()
    for name, color in (*grounds, ("KPG_POINTS", 8), ("KPG_DATUM", 7), ("KPG_CENTER", 1), ("KPG_TEXT", 2),
                        ("KPG_MEASURED", 6), ("KPG_MEASURED_TEXT", 6)):
        dxf.layer(name, color)
    if len(grounds) > 1:
        x = -sheets[0].section.left
        for name, _ in grounds:
            label = name.removeprefix("KPG_GROUND_")
            dxf.line(name, x, -8.5 * text, x + 2, -8.5 * text)
            dxf.text(name, x + 2 + 0.5 * text, -8.5 * text - 0.5 * text, text, label)
            x += 2 + (len(label) + 2.5) * text
    x0 = y0 = 0.0
    column_width = max(sheet.section.left + sheet.section.right for sheet in sheets) + 12 * text + 5
    for i, sheet in enumerate(sheets):
        s, raw, datum, top, measured = sheet.section, sheet.raw, sheet.datum, sheet.top, sheet.measured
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
        if sheet.center is not None:
            dxf.text("KPG_TEXT", x0 + 0.5 * text, y0 + height + 0.5 * text, text, f"GH={sheet.center:.3f}")
        for layer, lines in sheet.grounds:
            for line in lines:
                if len(line) >= 2:
                    dxf.polyline(layer, [xy(o, z) for o, z, _ in line])
                else:
                    dxf.point(layer, *xy(line[0][0], line[0][1]))
        if with_points and raw is not None:
            for o, z in zip(raw[0].tolist(), raw[1].tolist()):
                if datum <= z <= top:          # 틀 밖으로 튄 점(공중의 잡점)은 위아래 횡단을 덮으므로 그리지 않는다
                    dxf.point("KPG_POINTS", *xy(o, z))
        # 실측점: 거리 순으로 이은 선, 점마다 원, 높이 차이(점군 - 실측, m)
        if len(measured) >= 2:
            dxf.polyline("KPG_MEASURED", [xy(p.offset, p.h) for p in measured])
        # 글자는 세로로 쓴다. 점 바로 위에 쓰되, 먼저 쓴 글자와 겹치면 점 아래, 그다음은 더 위·더 아래로 옮긴다.
        small = 0.5 * text
        placed = []
        for p in measured:
            px, py = xy(p.offset, p.h)
            dxf.circle("KPG_MEASURED", px, py, 0.15 * text)
            if p.result.get("dh_m") is None:
                continue
            label = f"{p.result['dh_m']:+.3f}"
            length = len(label) * small
            for level in range(6):
                spots = (py + 0.6 * small + level * (length + small), py - 0.6 * small - length - level * (length + small))
                free = [y for y in spots if not any(abs(px - x) < 1.4 * small and y < top and bottom < y + length
                                                    for x, bottom, top in placed)]
                if free:
                    break
            else:
                free = spots
            placed.append((px, free[0], free[0] + length))
            dxf.text("KPG_MEASURED_TEXT", px + 0.5 * small, free[0], small, label, 90)
        y0 += height + 10 * text + 2
    dxf.save(path)


def draw_plan(vertices, sections, path, text, *, align_labels=False):
    """횡단 위치 확인용 평면도. 도면 X=동, Y=북 실제 좌표."""
    dxf = Dxf()
    for name, color in (("KPG_CENTERLINE", 1), ("KPG_SECTION_LINE", 3), ("KPG_TEXT", 2)):
        dxf.layer(name, color)
    dxf.polyline("KPG_CENTERLINE", vertices)
    for i, s in enumerate(sections):
        left, right = s.at(-s.left), s.at(s.right)
        dxf.line("KPG_SECTION_LINE", *left, *right)
        if align_labels:
            # 직선 측량에서는 긴 분류·결측 표시도 횡단선 연장선에 놓는다.
            # 마지막 측점과 종점 사이가 설정 간격보다 좁을 수 있다.
            height = text
            for j in (i - 1, i + 1):
                if 0 <= j < len(sections):
                    height = min(height, 0.4 * abs(s.station - sections[j].station))
            dx, dy = s.normal
            dxf.text("KPG_TEXT", *s.at(s.right + text), max(0.0001, height), s.name,
                     degrees(atan2(dy, dx)) % 360)
        else:
            dxf.text("KPG_TEXT", right[0] + text, right[1], text, s.name)
    dxf.save(path)


def cross_sections(cfg, run, stage, args, *, review=None, cancel=None):
    plane = Plane(cfg)
    group = cfg.section("sections")
    band = positive(group.get("band_m", 0.15), "sections.band_m")
    step = positive(group.get("step_m", 0.05), "sections.step_m")
    statistic = choice(group.get("statistic", "median"), ("median", "min", "mean"), "sections.statistic")
    min_points = whole(group.get("min_points_per_bin", 1), "sections.min_points_per_bin")
    whole(group.get("rows_per_column", 10), "sections.rows_per_column")        # 도면을 그릴 때 쓰지만 점군을 읽기 전에 걸러 둔다
    tolerance = float(number(group.get("simplify_m", 0.01), "sections.simplify_m"))
    max_gap = positive(group.get("max_gap_m", 0.5), "sections.max_gap_m")
    min_coverage = positive(group.get("min_coverage", 0.8), "sections.min_coverage")
    with_points = boolean(group.get("dxf_points", True), "sections.dxf_points")
    if tolerance < 0 or max_gap < step:
        raise InputError("sections.simplify_m은 0 이상, max_gap_m은 step_m 이상이어야 합니다")
    style = drawing_style(cfg)                 # 도면 설정도 점군을 읽기 전에 걸러 둔다
    long_group = cfg.section("profile")
    long_points = whole(long_group.get("min_points", 3), "profile.min_points")
    long_gap = positive(long_group.get("max_gap_m", 5.0), "profile.max_gap_m")
    vertices, lines = read_route(cfg, run, plane)
    if run.errors:
        return
    route = Route(vertices)
    start, base = start_station(group)
    sections = make_sections(cfg, route, lines)
    strips = make_strips(cfg, route, sections)
    run.summary(f"중심선 꼭짓점 {len(vertices)}개, 횡단 {len(sections)}개 ({sections[0].name} ~ {sections[-1].name})"
                + (f", 그중 도면에 그린 횡단선 {len(lines)}개" if lines else ""))
    measured = cfg.section("measured")
    probes, radius = [], 0.0
    if measured.get("file"):
        radius = positive(measured.get("radius_m", 0.30), "measured.radius_m")
        guard = positive(measured.get("guard_m", 0.03), "measured.guard_m")
        if radius < 3 * guard:
            raise InputError("measured.radius_m은 guard_m의 3배 이상이어야 합니다")
        break_m = positive(measured.get("break_m", 0.03), "measured.break_m")
        planar = positive(measured.get("planar_m", 0.03), "measured.planar_m")
        max_se = positive(measured.get("max_se_m", 0.02), "measured.max_se_m")
        probe_points = whole(measured.get("min_points", 10), "measured.min_points", 6)
        probes = read_measured(cfg, run, plane, sections, vertices, start,
                               positive(measured.get("max_line_distance_m", 1.0), "measured.max_line_distance_m"))
        if run.errors:
            return
        if not probes:
            raise InputError("실측 파일에 자료 행이 없습니다. 대조하지 않으려면 measured.file을 비우세요")
    try:
        collect(cfg, run, plane, sections, band, probes, radius, strips, cancel=cancel)
    except ProjError as exc:
        raise InputError(f"점군 좌표 변환 실패: {exc}") from exc
    if probes:
        for p in probes:
            if cancel is not None and cancel.is_set():
                raise CancelledError
            find_sides(p, radius, guard, planar, probe_points)
        offset, agreed = height_offset(probes, break_m)
        with_sides = sum(bool(p.sides) for p in probes)
        if offset is None:
            # 축이 바뀌었거나 좌표계가 다른 실측 파일이면 모든 점이 점군 밖에 놓인다. 경고만 하고 넘어가면 안 된다.
            raise InputError(f"실측점 {len(probes)}개 중 점군 높이를 구한 점이 하나도 없습니다. 실측 파일의 X(북)·Y(동) 열 순서와 "
                             "좌표계, 점군의 밀도를 확인하세요")
        run.note(f"점군 전체의 높이 치우침 추정 {offset:+.3f} m (실측점 {agreed}/{with_sides}개가 0.1 m 폭 안에서 동의). "
                 "단차 위의 실측점은 이 값을 뺀 뒤 가까운 쪽 면과 비교")
        if agreed * 2 < with_sides:
            run.warn("measured_offset_unclear", f"점군과 실측의 높이 차가 한 값으로 모이지 않습니다(가장 많이 모인 {offset:+.3f} m에 "
                     f"{agreed}/{with_sides}점). 단차 위 실측점에서 위·아래 면을 잘못 골랐을 수 있습니다")
        for p in probes:
            resolve(p, offset, break_m, max_se)
        if not any(p.result.get("dh_m") is not None for p in probes):
            raise InputError(f"실측점 {len(probes)}개 모두 점군 높이가 불확실해 대조하지 못했습니다. measured_compare.csv 대신 "
                             "점군의 밀도와 measured.planar_m, max_se_m을 확인하세요")
    profile_rows, summary, drawn = [], [], []
    for s in sections:
        if cancel is not None and cancel.is_set():
            raise CancelledError
        profile, raw, per_bin = build_profile(s, step, statistic, min_points)
        total_bins = ceil((s.left + s.right) / step)
        row = dict(station=s.name, station_m=round(s.station, 3), center_easting_m=round(s.center[0], 3),
                   center_northing_m=round(s.center[1], 3),
                   azimuth_right_deg=round(degrees(atan2(s.normal[0], s.normal[1])) % 360, 3),
                   left_m=s.left, right_m=s.right,
                   points=0 if raw is None else len(raw[0]), filled_bins=len(profile), total_bins=total_bins,
                   coverage=round(len(profile) / total_bins, 3), median_points_per_bin=per_bin, note=s.note)
        summary.append(row)
        if not profile:
            row["note"] = "; ".join(filter(None, (s.note, "점 없음")))
            run.warn("section_empty", "이 횡단 띠 안에 점이 없습니다", point=s.name)
            continue
        runs = split_runs(profile, max_gap)
        gaps = [b[0][0] - a[-1][0] for a, b in zip(runs, runs[1:])]
        edges = [profile[0][0] + s.left, s.right - profile[-1][0]]
        elevations = [p[1] for p in profile]
        own = sorted((p for p in probes if p.section is s), key=lambda p: p.offset)
        elevations_all = elevations + [p.h for p in own]
        datum = float(floor(min(elevations_all) - 1.0))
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
        drawn.append(Sheet(s, [("KPG_GROUND", ground_lines(runs, center, tolerance))], datum,
                           float(ceil(max(elevations_all) + 0.5)), center, raw, own))
    write_csv(run.path / "section_summary.csv", SUMMARY_FIELDS, summary)
    if not drawn:
        raise InputError("지반선을 만든 횡단이 없습니다")
    write_csv(stage / "section_profile.csv", PROFILE_FIELDS, profile_rows)
    draw_sections(drawn, group, stage / "sections.dxf", with_points)
    draw_plan(vertices, sections, stage / "section_plan.dxf", positive(group.get("text_height_m", 0.3), "sections.text_height_m"))
    run.summary(f"지반선 {len(drawn)}/{len(sections)}개 작성, 칸 {step:g} m, 띠 반폭 {band:g} m, 대표값 {statistic}")
    overlays = review(probes, drawn, sections) if review else None
    pages = [(sheet.section.name, sheet.section.left, sheet.section.right, sheet.center, sheet.grounds[0][1])
             for sheet in drawn]
    for name, reason in draw_section_sheets(stage / "section_sheets.dxf", style, pages, overlays=overlays):
        run.warn("sheet_overflow", f"횡단면도 양식(section_sheets.dxf)에서 이웃 횡단이나 도곽과 겹칩니다: {reason}. "
                 "drawing.sections_per_sheet를 줄이거나 section_scale을 키우세요", point=name)
    long_profile(run, stage, style, start, start + route.total, base, sections, strips,
                 {row["station"]: row.get("center_elevation_m") for row in summary}, long_points, long_gap, min_coverage)
    if probes:
        compare_measured(run, stage, probes, sections, positive(measured.get("step_min_m", 0.05), "measured.step_min_m"),
                         positive(measured.get("step_max_width_m", 0.5), "measured.step_max_width_m"),
                         positive(measured.get("step_min_slope", 1.0), "measured.step_min_slope"))
    return "횡단·종단 지반선 DXF·CSV" + (" 및 실측 대조" if probes else "")


def long_profile(run, stage, style, start, end, base, sections, strips, centers, min_points, max_gap, min_coverage):
    """종단: profile.csv와 종단면도 양식 profile.dxf. 횡단이 있는 측점은 그 횡단의 중심 높이, 그 사이는 띠의 중앙값이다."""
    import numpy as np
    rows = []
    for s in sections:
        rows.append(dict(station_m=round(s.station, 3), station=s.name, elevation_m=centers.get(s.name),
                         easting_m=round(s.center[0], 3), northing_m=round(s.center[1], 3), basis="횡단 중심"))
    for s in strips:
        count = sum(len(part) for part in s.heights)
        z = round(float(np.median(np.concatenate(s.heights))), 3) if count >= min_points else None
        rows.append(dict(station_m=round(s.station, 3), station="", elevation_m=z, points=count,
                         easting_m=round(s.center[0], 3), northing_m=round(s.center[1], 3), basis="띠 중앙값"))
    rows.sort(key=lambda row: row["station_m"])
    write_csv(stage / "profile.csv", LONG_FIELDS, rows)
    # 높이가 없는 행을 사이에 두고 max_gap보다 멀리 떨어진 곳에서 지반선을 끊는다.
    runs, current, missing = [], [], False
    for row in rows:
        if row["elevation_m"] is None:
            missing = True
            continue
        if current and missing and row["station_m"] - current[-1][0] > max_gap:
            runs.append(current)
            current = []
        current.append((row["station_m"], row["elevation_m"]))
        missing = False
    if current:
        runs.append(current)
    found = sum(len(line) for line in runs)
    if not found:
        run.warn("profile_empty", "중심선 위에서 지반고를 하나도 구하지 못해 종단면도(profile.dxf)를 만들지 않았습니다")
        return
    if found < min_coverage * len(rows):
        run.warn("profile_coverage", f"종단 위치 {len(rows)}곳 중 {found}곳만 지반고를 구했습니다(기준 {min_coverage:.0%}). "
                 f"지반선이 {len(runs)}구간으로 끊겼습니다")
    datum = draw_profile(stage / "profile.dxf", style, start, end, base,
                         [(s.station, centers.get(s.name)) for s in sections], runs)
    heights = [z for line in runs for _, z in line]
    run.summary(f"종단 지반선 {found}/{len(rows)}곳(횡단 측점 {len(sections)}곳 포함), 지반고 {min(heights):.2f} ~ {max(heights):.2f} m, "
                f"종단면도 기준고 {datum:g} m")


def rms(values):
    return (sum(v * v for v in values) / len(values)) ** 0.5 if values else None


def rounded(value, digits=3):
    return None if value is None else round(value, digits)


def compare_measured(run, stage, probes, sections, step_min, step_width, step_slope):
    """실측점별 높이 차이(점군 - 실측), 이웃한 실측점 사이의 단차 대조, 횡단별·전체 요약."""
    rows = []
    for p in probes:
        r = p.result
        rows.append(dict(
            point=p.name, station=p.section.name if p.section else "", offset_m=rounded(p.offset),
            line_distance_m=rounded(p.along), centerline_station_m=round(p.chainage, 3),
            easting_m=round(p.e, 3), northing_m=round(p.n, 3), measured_h_m=round(p.h, 3),
            basis=r.get("basis"), left_points=r.get("left_points"), right_points=r.get("right_points"), note=r.get("note", ""),
            **{k: rounded(r.get(k)) for k in ("cloud_h_m", "dh_m", "cloud_se_m", "left_h_m", "right_h_m", "cloud_step_m",
                                               "left_radius_m", "right_radius_m", "roughness_m")}))
        if r.get("dh_m") is None:
            run.warn("measured_no_cloud", r.get("note", "점군 높이를 구하지 못했습니다"), point=p.name)
    write_csv(stage / "measured_compare.csv", COMPARE_FIELDS, rows)

    # 단차: 한 횡단에서 가까이 붙은 두 실측점의 높이 차이(오른쪽 - 왼쪽). 경계석 단차, 측구 깊이가 여기에 잡힌다.
    # 완만한 법면은 빼려고 기울기(높이 차/폭)가 step_slope 이상인 것만 센다.
    # 두 점의 높이 차이끼리 비교하므로 점군 전체가 위아래로 밀린 것과는 무관하다.
    steps = {}
    for s in sections:
        own = sorted((p for p in probes if p.section is s), key=lambda p: p.offset)
        for a, b in zip(own, own[1:]):
            if b.offset - a.offset <= step_width and abs(b.h - a.h) >= max(step_min, step_slope * (b.offset - a.offset)) \
                    and a.result.get("cloud_h_m") is not None and b.result.get("cloud_h_m") is not None:
                cloud = b.result["cloud_h_m"] - a.result["cloud_h_m"]
                steps.setdefault(s.name, []).append(dict(
                    station=s.name, left_point=a.name, right_point=b.name, offset_m=round((a.offset + b.offset) / 2, 3),
                    width_m=round(b.offset - a.offset, 3), measured_step_m=round(b.h - a.h, 3),
                    cloud_step_m=round(cloud, 3), diff_m=round(cloud - (b.h - a.h), 3)))
    write_csv(stage / "measured_steps.csv", STEP_FIELDS, [row for group in steps.values() for row in group])

    def summarize(label, group, found):
        dh = [p.result["dh_m"] for p in group if p.result.get("dh_m") is not None]
        row = dict(station=label, points=len(group), compared=len(dh), steps=len(found))
        if dh:
            mean = sum(dh) / len(dh)
            row.update(mean_dh_m=round(mean, 3), std_dh_m=round(rms([v - mean for v in dh]), 3),
                       rmse_dh_m=round(rms(dh), 3), max_abs_dh_m=round(max(map(abs, dh)), 3))
        if found:
            diffs = [r["diff_m"] for r in found]
            row.update(rmse_step_diff_m=round(rms(diffs), 3), max_abs_step_diff_m=round(max(map(abs, diffs)), 3))
        return row
    summary = [summarize(s.name, [p for p in probes if p.section is s], steps.get(s.name, []))
               for s in sections if any(p.section is s for p in probes)]
    loose = [p for p in probes if p.section is None]
    if loose:
        summary.append(summarize("(횡단 밖)", loose, []))
        stations = sorted({round(p.chainage, 1) for p in loose})
        run.warn("measured_unassigned", f"실측점 {len(loose)}개는 어느 횡단선에도 가깝지 않아 도면에 그리지 않았습니다(높이 대조는 함). "
                 f"중심선 측점 거리 {', '.join(f'{v:g}' for v in stations[:10])}{' …' if len(stations) > 10 else ''} m 부근입니다. "
                 "그 위치에 횡단이 필요하면 sections.extra_stations_m에 넣으세요")
    total = summarize("전체", list(probes), [row for group in steps.values() for row in group])
    summary.append(total)
    write_csv(stage / "measured_summary.csv", COMPARE_SUMMARY_FIELDS, summary)
    if total.get("rmse_dh_m") is not None:
        run.summary(f"실측 대조 {total['compared']}/{total['points']}점: 높이 차(점군 - 실측) 평균 {total['mean_dh_m']:+.3f} m, "
                    f"표준편차 {total['std_dh_m']} m, RMSE {total['rmse_dh_m']} m, 최대 {total['max_abs_dh_m']} m")
    if total.get("rmse_step_diff_m") is not None:
        run.summary(f"단차 대조 {total['steps']}곳(실측 높이 차 {step_min:g} m 이상, 폭 {step_width:g} m 이하, "
                    f"기울기 1:{1 / step_slope:g}보다 급함): "
                    f"단차의 차이 RMSE {total['rmse_step_diff_m']} m, 최대 {total['max_abs_step_diff_m']} m")
