"""현황도에서 선택한 축, 새로 그린 축 또는 저장한 도로 판으로 계획선을 만든다."""
from dataclasses import dataclass
from math import tan
from pathlib import Path

import ezdxf

from designcore.alignment import build_alignment
from designcore.geometry import number
from designcore.road_plan import geometry
from designcore.revisions import fingerprint

from . import design_alignment, design_dxf
from .design_document import _road_preview
from .design_lines import LineTerrain
from .design_road import _fields, _label, _positive
from .design_task import _file
from .plan_base import AXES, ROLES
from .report import sha256
from .road_sheets import road_input
from .sheet_drawing import _label as station_label


@dataclass
class Layout:
    plan: dict
    rows: list
    tracked: dict
    axis: list | None = None
    road: dict | None = None
    revision: str = ""
    road_digest: str = ""
    cut_m3: float | None = None
    fill_m3: float | None = None


def widths(spec):
    """기존 좌우 반폭을 보존하고 증가분만 지정한 쪽에 더한다. 좌우는 진행 방향 기준."""
    _fields(spec, "left_m right_m", "target_m side")
    a, b = (number(spec[k], k) for k in ("left_m", "right_m"))
    if min(a, b) <= 0:
        raise ValueError("중심에서 양쪽 포장 끝까지의 거리는 각각 양수여야 합니다")
    if "target_m" not in spec and "side" not in spec:
        return float(a), float(b)
    if spec.get("side") not in ("left", "right", "both"):
        raise ValueError("확장 방향은 left, right, both 중 하나를 지정하세요")
    extra = number(spec.get("target_m"), "계획 폭") - a - b
    if extra < 0:
        raise ValueError("확장 후 계획 폭은 기존 좌우 폭의 합 이상이어야 합니다")
    left = {"left": extra, "right": 0, "both": extra/2}[spec["side"]]
    return float(a+left), float(b+extra-left)


def _from_points(points, radius):
    if (not isinstance(points, list) or not 2 <= len(points) <= 10000
            or any(not isinstance(p, list) or len(p) != 2 for p in points)):
        raise ValueError("새 중심선을 그릴 시점과 종점 등 두 점 이상을 순서대로 지정하세요")
    ips = [dict(e_m=float(number(x, "동좌표")), n_m=float(number(y, "북좌표"))) for x, y in points]
    if number(radius, "곡선 반지름") < 0:
        raise ValueError("곡선 반지름에 음수를 사용할 수 없습니다")
    if not radius or len(ips) == 2:
        return [(ip["e_m"], ip["n_m"], 0.) for ip in ips]
    for ip in ips[1:-1]:
        ip["radius_m"] = radius
    line = build_alignment(ips, 0.)
    marks = sorted({0., line.end_sta_m, *(c.bc_m for c in line.curves), *(c.ec_m for c in line.curves)})
    arcs = {c.bc_m: (1 if c.direction == "left" else -1)*tan(c.arc_length_m/(4*c.radius_m))
            for c in line.curves}
    return [(p.e_m, p.n_m, arcs.get(p.station_m, 0.)) for p in map(line.at, marks)]


def _selected(base, axis):
    _fields(axis, "layer", "handles")
    layer = axis["layer"]
    if not isinstance(layer, str) or layer not in base.candidates:
        raise ValueError("시점과 종점이 있는 중심선 레이어를 지정하세요")
    handles = axis.get("handles")
    if handles is not None:
        if (not isinstance(handles, list) or not handles or not all(isinstance(h, str) for h in handles)
                or len(set(handles)) != len(handles)):
            raise ValueError("선택 도형의 핸들을 확인하세요")
        wanted = set(handles)
        entities = [e for e in base.doc.modelspace() if e.dxf.handle in wanted]
        if len(entities) != len(handles) or any(e.dxf.layer.casefold() != layer.casefold()
                                                or e.dxftype() not in AXES for e in entities):
            raise ValueError("선택한 중심선이 현황 레이어와 일치하지 않습니다")
    else:
        entities = base.doc.modelspace()
    edges, anchor = design_dxf._collect(entities, layer)
    chain = list(design_dxf._ordered(edges, anchor, False))
    vertices = [(seg.a.real, seg.a.imag, tan(seg.angle/4)) for seg in chain]
    vertices.append((chain[-1].b.real, chain[-1].b.imag, 0.))
    return vertices


def axis_document(vertices):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.layers.add("AXIS", color=5)
    doc.modelspace().add_lwpolyline(vertices, format="xyb", dxfattribs={"layer": "AXIS"})
    return doc


def draw_axis(base, spec):
    axis = spec["axis"]
    if isinstance(axis, dict) and "points" in axis:
        _fields(axis, "points", "radius_m")
        vertices = _from_points(axis["points"], axis.get("radius_m", 0))
    else:
        vertices = _selected(base, axis)
    reverse = spec.get("reverse", False)
    if type(reverse) is not bool:
        raise ValueError("역방향은 참 또는 거짓으로 입력하세요")
    start = float(number(spec["start_m"], "시점"))
    if start < 0:
        raise ValueError("시점은 0 이상이어야 합니다")
    # 저장할 중심선과 동일한 벌지, 진행 방향으로 평가한다. 중간 교점도 그대로 보존한다.
    edges, anchor = design_dxf._collect(axis_document(vertices).modelspace(), "AXIS")
    return vertices, design_dxf._build(design_dxf._ordered(edges, anchor, reverse), start)


def _road(spec, line, left, right):
    section = spec["section"]
    linked = "terrain" in spec
    _fields(section, "datum start_z_m end_z_m slope_pct pavement_m removal_m cut_hv fill_hv max_width_m" +
            ("" if linked else " layer max_gap_m"), "fixed_edges layer max_gap_m")
    if type(section.get("fixed_edges", False)) is not bool:
        raise ValueError("고정 단부는 참·거짓으로 입력하세요")
    slope = dict(slope={k: section[k] for k in ("cut_hv", "fill_hv", "max_width_m")})
    template = dict(left=dict(width_m=left, slope_pct=section["slope_pct"]),
                    right=dict(width_m=right, slope_pct=section["slope_pct"]),
                    pavement_m=section["pavement_m"], edges={} if section.get("fixed_edges") else dict(left=slope, right=slope))
    removal = number(section["removal_m"], "기존 포장 철거 두께")
    if removal < 0:
        raise ValueError("기존 포장 철거 두께를 확인하세요")
    if removal:
        if "target_m" not in spec["width"]:
            raise ValueError("기존 포장 철거에는 확장 모드에서 기존 좌우 폭을 지정하세요")
        template["removal"] = dict(left_m=spec["width"]["left_m"], right_m=spec["width"]["right_m"],
                                   depth_m=section["removal_m"])
    return dict(schema_version="KPG-road/1", name=spec["name"], revision="P01", alignment_id="본선",
                length_unit="m", horizontal_crs=spec["horizontal_crs"], vertical_datum=_label(section["datum"], "표고 기준"),
                alignment=dict(path="axis.dxf", layer="AXIS", start_sta_m=line.start_sta_m,
                               station_interval_m=spec["interval_m"], reverse=spec.get("reverse", False)),
                terrain=spec["terrain"] if linked else dict(kind="lines", path="base.dxf", layer=_label(section["layer"], "지형선 레이어"),
                             max_gap_m=section["max_gap_m"]),
                profile=[dict(station_m=line.start_sta_m, elevation_m=section["start_z_m"]),
                         dict(station_m=line.end_sta_m, elevation_m=section["end_z_m"])],
                templates={"계획": template}, template="계획", work_items={},
                quantity_policy=dict(transition_mode="existing_only"))


def _layout(rows, line, templates, tracked, **kwargs):
    rows = [dict(row, sheet_id=f"S{i:04d}", sheet_label=station_label(row)) for i, row in enumerate(rows, 1)]
    data = geometry(rows, line, templates)
    if getattr(line, "corner_stations", ()):
        data["issues"].append("원곡선이 없는 절점은 두 접선의 이등분 방향으로 폭을 표시합니다. 모서리 접속을 확인하세요")
    return Layout(data, rows, tracked, **kwargs)


def layout(base, spec, root, terrain_cache=None):
    shared = "format name base horizontal_crs unit_m roles"
    if not isinstance(spec, dict) or spec.get("format") != "KPG-plan/1":
        raise ValueError("KPG-plan/1 현황도 설계 설정을 선택하세요")
    if "road" in spec:
        _fields(spec, shared+" road", "base_sha256 road_sha256")
    else:
        _fields(spec, shared+" axis start_m interval_m width", "reverse section base_sha256 terrain")
    if spec.get("base_sha256", base.digest) != base.digest:
        raise ValueError("현황도 지문이 다릅니다")
    if spec["unit_m"] is not True:
        raise ValueError("현황도의 모형 공간 1단위가 1 m인지 확인하세요")
    _label(spec["name"], "공사명")
    crs = _label(spec["horizontal_crs"], "평면 좌표계")
    roles = spec["roles"]
    if not isinstance(roles, dict) or any(k not in base.layers or not isinstance(v, str) or v not in ROLES
                                         for k, v in roles.items()):
        raise ValueError("현황도에서 검사할 레이어와 역할을 확인하세요")
    tracked = {base.path: base.digest}
    if "road" in spec:
        if not isinstance(spec["road"], str):
            raise ValueError("도로 설계 또는 판 이력 파일을 지정하세요")
        source = _file(Path(root)/spec["road"])
        linked = {source: sha256(source)}
        doc, project, record, revision, line = road_input(source)
        if project["horizontal_crs"] != crs:
            raise ValueError("현황도와 도로 설계의 평면 좌표계가 다릅니다")
        linked.update(doc.tracked)
        digest = fingerprint(sorted(linked.values()))
        tracked.update(linked)
        if "road_sha256" in spec and digest != spec["road_sha256"]:
            raise ValueError("연결한 도로 설계 지문이 다릅니다")
        return _layout(record["sections"], line, project["templates"], tracked, revision=revision, road_digest=digest,
                       cut_m3=record["cut_m3"], fill_m3=record["fill_m3"])
    from .terrain_select import resolve_input
    spec = resolve_input(dict(spec), root)
    left, right = widths(spec["width"])
    interval = _positive(spec["interval_m"], "측점 간격")
    vertices, line = draw_axis(base, spec)
    if "section" in spec:
        road = _road(spec, line, left, right)
        cache = terrain_cache if terrain_cache is not None else {}
        if "terrain" in spec:
            from .terrain_select import load_cached
            surface = load_cached(road, tracked, cache)
        else:
            key = base.digest, road["terrain"]["layer"], road["terrain"]["max_gap_m"]
            _positive(key[2], "지형선 최대 간격")
            if key not in cache:
                cache.clear()
                cache[key] = LineTerrain(base.path, *key[1:])
            surface = cache[key]
        record = _road_preview(road, line, interval, surface, None)
        return _layout(record["sections"], line, road["templates"], tracked, axis=vertices, road=road,
                       revision=road["revision"], cut_m3=record["cut_m3"], fill_m3=record["fill_m3"])
    rows = [dict(r, station_id="S"+str(r["station_m"]), axis_station_m=r["station_m"], face="single",
                 template="계획", left_width_m=left, right_width_m=right, issue="")
            for r in design_alignment._stations(line, interval)]
    return _layout(rows, line, {"계획": {}}, tracked, axis=vertices)
