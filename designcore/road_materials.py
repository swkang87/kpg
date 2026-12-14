"""토공선과 지반, 두 지층을 별도로 적분한다. 수량이나 저장 도면은 입력받지 않는다."""
from itertools import pairwise
from math import fsum

from .demolition import lower_for_slopes
from .geometry import profile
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


def calculate_section(ground, fh, spec, station, ground_state):
    """각 폭의 경사는 중심에서 바깥 방향이 양수다. 중앙분리대는 반폭으로 받는다."""
    fields(spec, "left right median_half_m pavement subgrade_m slopes fill_basis")
    median = positive(spec["median_half_m"], "중앙 반폭", zero=True)
    layers = spec["pavement"]
    fields(layers, "asphalt_m base_m subbase_m")
    depth = fsum(positive(v, "포장 두께", zero=True) for v in layers.values())
    subgrade = positive(spec["subgrade_m"], "노상 두께", zero=True)
    slopes = Slopes.read(spec["slopes"])
    strips = station.get("removal", [])
    stripped, waste = lower_for_slopes(ground, strips, ground_state)
    rocks = station.get("rock_lines", [])
    if not isinstance(rocks, list) or len(rocks) not in (0, 2):
        raise ValueError("암선은 리핑암과 발파암 두 경계를 함께 입력하세요")
    rocks = [path(values, "암선") for values in rocks]
    if any(len(r) < 2 for r in rocks):
        raise ValueError("암선 정점 부족")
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

    line = both("design")
    if any(r["start_m"] < line[0][0] or r["end_m"] > line[-1][0] for r in strips):
        raise ValueError("기존 포장 철거 범위가 토공선 밖입니다")
    events = {name: obj["events"] for name, obj in (("left", left), ("right", right))}
    warnings = ["암선 끝 확인"] if any("암선 끝 확인" in e for e in events.values()) else []
    areas, envelope = _materials(stripped, line, rocks, warnings)
    if spec["fill_basis"] == "formation":
        top, bottom = both("formation"), both("bottom")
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
    return dict(raw_m2=raw, step_path=step["path"] if step else [], ground=ground, stripped=stripped, surface=both("surface"),
                design=line, formation=top, bottom=bottom, rock_lines=rocks, events=events,
                warnings=list(dict.fromkeys(warnings)), waste_m2=waste, step_m2=extra,
                envelope_fill_m2=envelope)
