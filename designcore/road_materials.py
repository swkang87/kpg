"""토공선과 지반, 두 지층을 별도로 적분한다. 수량이나 저장 도면은 입력받지 않는다."""
from itertools import pairwise
from math import fsum

from .demolition import lower_for_slopes
from .geometry import profile
from .ground_features import clip
from .road import make_template
from .road_edges import build_edges
from .model import Point, Section
from .road_slopes import Slopes, fields, height, path, positive, side

ITEMS = {"soil": "토사", "ripping": "리핑암", "blasting": "발파암", "subgrade": "노상", "embankment": "노체"}


def _area(top, bottom):
    def points(values):
        return tuple(Point(x, z) for x, z in values)
    area, issue = profile(Section("", "", 0, "single", "", points(top), points(bottom)),
                          allow_vertical_chain=True)
    if issue:
        raise ValueError(issue)
    return area


def _crop(line, a, b):
    left, right = max(a, line[0][0]), min(b, line[-1][0])
    if left >= right:
        raise ValueError("암선 공통 폭 부족")
    if (left, right) == (line[0][0], line[-1][0]):
        return line
    pts = [(x, z) for x, z in line if left <= x <= right]
    if not pts or pts[0][0] > left:
        pts.insert(0, (left, height(line, left)))
    if pts[-1][0] < right:
        pts.append((right, height(line, right)))
    return pts


def _materials(g, line, layers, warnings):
    total = _area(g, line)
    above = g
    volumes = [total.cut]
    for layer in layers:
        if layer[0][0] > line[0][0] or layer[-1][0] < line[-1][0]:
            warnings.append("암선 피복 부족 · 공통 폭 시산")
        left = max(above[0][0], line[0][0])
        right = min(above[-1][0], line[-1][0])
        if _area(above, _crop(layer, left, right)).fill > 1e-6:
            raise ValueError("지층의 상하 순서가 역전됐습니다")
        volumes.append(_area(layer, _crop(line, layer[0][0], layer[-1][0])).cut)
        above = layer
    volumes.extend([0.]*(3-len(volumes)))
    soil, ripping = (a-b for a, b in pairwise(volumes))
    return [soil, ripping, volumes[-1]], total.fill


def planned_shape(spec, fh):
    """현황도 계획의 포장 저면 끝을 사면 시점으로 유지한다. RP식 상면 접속과 구분한다."""
    fields(spec, "left right pavement plan_edges subgrade_m fill_basis median_half_m")
    if spec["fill_basis"] != "design" or positive(spec["median_half_m"], "중앙 반폭", zero=True):
        raise ValueError("계획 단면은 중앙분리대 없이 토공선 기준으로만 연결합니다")
    layers = spec["pavement"]
    if isinstance(layers, dict) and "total_m" in layers:
        fields(layers, "total_m")
    else:
        fields(layers, "asphalt_m base_m subbase_m")
    raw = dict(pavement_m=fsum(positive(v, "포장 두께", zero=True) for v in layers.values()))
    for name in ("left", "right"):
        part = spec[name]
        fields(part, "bands", "structures")
        bands = part["bands"]
        if part.get("structures", []) != [] or not isinstance(bands, list) or len(bands) not in (1, 2):
            raise ValueError("계획 단면은 차도와 저면 수평 연장만 지원합니다")
        for band in bands:
            fields(band, "kind width_m slope_pct")
        if bands[0]["kind"] != "lane":
            raise ValueError("계획 단면의 첫 구성은 차도입니다")
        raw[name] = dict(width_m=bands[0]["width_m"], slope_pct=bands[0]["slope_pct"])
        if len(bands) == 2:
            if bands[1]["kind"] != "extension" or bands[1]["slope_pct"] != 0:
                raise ValueError("저면 연장은 수평으로만 지정하세요")
            raw[name]["extension_m"] = positive(bands[1]["width_m"], "저면 연장")
    edges = build_edges(spec["plan_edges"])
    if edges.left.path or edges.right.path:
        raise ValueError("구조물 경로가 있는 계획은 기존 설계 편집에서 확인하세요")
    template = make_template(raw)
    return template.design(fh), edges, template.surface(fh)


def _planned(ground, stripped, shape):
    base, edges, surface = shape
    points = tuple(Point(x, z) for x, z in stripped)
    terrain, design = edges.extend(base, points)
    if not terrain:
        raise ValueError("사면 미교차 · 좌우 최대 폭과 조사 반폭, 지형 피복을 확인하세요")
    original = clip(tuple(Point(x, z) for x, z in ground), design[0].offset_m, design[-1].offset_m)

    def pairs(values):
        return [(p.offset_m, p.elevation_m) for p in values]
    return pairs(original), pairs(terrain), pairs(design), pairs(surface)


def _standard(stripped, rocks, fh, subgrade, spec):
    median = positive(spec["median_half_m"], "중앙 반폭", zero=True)
    layers = spec["pavement"]
    fields(layers, "asphalt_m base_m subbase_m")
    depth = fsum(positive(v, "포장 두께", zero=True) for v in layers.values())
    slopes = Slopes.read(spec["slopes"])

    def half(name, sign):
        def outward(points):
            return [(sign*x, z) for x, z in points[::sign]]
        return side(outward(stripped), [outward(r) for r in rocks], fh, median,
                    depth, subgrade, spec[name], slopes, formation=spec["fill_basis"] == "formation")
    left, right = half("left", -1), half("right", 1)

    def both(key):
        a, b = left[key], right[key]
        if not median and a[0] != b[0]:
            raise ValueError("중심 위치 또는 높이가 다릅니다")
        middle = [(0., a[0][1])] if median else []
        return [(-x, z) for x, z in a[::-1]]+middle+b[0 if median else 1:]

    line, surface = both("design"), both("surface")
    events = {name: obj["events"] for name, obj in (("left", left), ("right", right))}
    formation = (both("formation"), both("bottom")) if spec["fill_basis"] == "formation" else None
    return line, surface, events, formation


def calculate_section(ground, fh, spec, station, ground_state):
    """각 폭의 경사는 중심에서 바깥 방향이 양수다. 중앙분리대는 반폭으로 받는다."""
    formation = None
    if isinstance(spec, dict) and "plan_edges" in spec:
        shape = planned_shape(spec, fh)
    else:
        fields(spec, "left right median_half_m pavement subgrade_m slopes fill_basis")
        shape = None
    subgrade = positive(spec["subgrade_m"], "노상 두께", zero=True)
    strips = station.get("removal", [])
    stripped, waste = lower_for_slopes(ground, strips, ground_state)
    rocks = station.get("rock_lines", [])
    if not isinstance(rocks, list) or len(rocks) not in (0, 2):
        raise ValueError("암선은 리핑암과 발파암 두 경계를 함께 입력하세요")
    rocks = [path(values, "암선") for values in rocks]
    if any(len(r) < 2 for r in rocks):
        raise ValueError("암선 정점 부족")
    if shape is None:
        line, surface, events, formation = _standard(stripped, rocks, fh, subgrade, spec)
    else:
        ground, stripped, line, surface = _planned(ground, stripped, shape)
        events = dict(left=[], right=[])
    limits = {}
    if "earthwork_limit" in station:
        bounds = station["earthwork_limit"]
        fields(bounds, "", "left right")
        if not bounds or formation is not None or station.get("step") or station.get("deduction"):
            raise ValueError("토공경계는 토공선 기준 단면에서 층따기·구간 공제 없이 지정하세요")
        a, b = line[0][0], line[-1][0]
        left = -positive(bounds["left"], "좌측 토공경계") if "left" in bounds else a
        right = positive(bounds["right"], "우측 토공경계") if "right" in bounds else b
        if not a <= left < 0 < right <= b:
            raise ValueError("토공경계는 중심에서 좌우 토공선 끝까지 지정하세요")
        # 범위를 제한해도 원래 포장과 사면 교점, 경계 바깥의 지반은 보존한다.
        limits = dict(earthwork_limit=dict(bounds), full_design=line, full_ground=ground)
        line = _crop(line, left, right)
        ground = _crop(ground, left, right)
        stripped = _crop(stripped, left, right)
    if any(r["start_m"] < line[0][0] or r["end_m"] > line[-1][0] for r in strips):
        raise ValueError("기존 포장 철거 범위가 토공선 밖입니다")
    warnings = ["암선 끝 확인"] if any("암선 끝 확인" in e for e in events.values()) else []
    areas, envelope = _materials(stripped, line, rocks, warnings)
    if formation is not None:
        top, bottom = formation
    elif spec["fill_basis"] == "design":
        top = line
        bottom = [(x, z-subgrade) for x, z in line]
    else:
        raise ValueError("성토 기준은 formation 또는 design입니다")
    total = _area(stripped, top).fill if top is not line else envelope
    body = _area(stripped, bottom).fill
    step = station.get("step")
    extra = 0.
    if step is not None:
        fields(step, "target path")
        if step["target"] not in ("subgrade", "embankment"):
            raise ValueError("층따기를 더할 공종을 지정하세요")
        extra = _area(stripped, path(step["path"], "층따기")).cut
    areas.extend([total-body, body])
    if min(areas) < -1e-6:
        raise ValueError("공종별 면적이 음수입니다. 암선·포장 두께를 확인하세요")
    raw = dict(zip(ITEMS, (max(0., a) for a in areas), strict=True))
    if step:
        raw[step["target"]] += extra
    return dict(raw_m2=raw, step_path=step["path"] if step else [], ground=ground, stripped=stripped, surface=surface,
                design=line, formation=top, bottom=bottom, rock_lines=rocks, events=events,
                warnings=list(dict.fromkeys(warnings)), waste_m2=waste, step_m2=extra,
                envelope_fill_m2=envelope, **limits)
