"""계획선만 있는 DXF와 원도에 독립 레이어로 합성한 DXF를 각각 쓰고 재검산한다."""

import ezdxf

from . import road_plan_world
from .design_sheets import _cell
from .plan_base import read_dxf
from .report import write_csv


_COLORS = {"AXIS": 4, "EDGE_L": 1, "EDGE_R": 1, "TOE_L": 3, "TOE_R": 3,
           "SECTION": 8, "STATION": 4, "NOTE": 5, "CHECK": 30}


def _original_geometry(e):
    """해석하는 현황 객체의 XY 외에도 지형선의 Z, 원호와 문자 원문을 보존해야 한다."""
    kind, d = e.dxftype(), e.dxf
    if kind == "POLYLINE":
        return d.flags, tuple(d.elevation), tuple((tuple(v.dxf.location), v.dxf.bulge) for v in e.vertices)
    if kind == "LWPOLYLINE":
        return d.flags, d.elevation, tuple(d.extrusion), tuple(e.get_points())
    if kind == "ARC":
        return tuple(d.center), d.radius, d.start_angle, d.end_angle, tuple(d.extrusion)
    if kind == "MTEXT":
        return tuple(d.insert), e.text
    if kind == "INSERT":
        return d.name, tuple(d.insert), d.xscale, d.yscale, d.zscale, d.rotation
    if kind in ("LINE", "POINT", "CIRCLE", "TEXT"):
        return _signature(e)
    return None


def _identities(doc):
    return {(layout.name, e.dxf.handle): (e.dxftype(), e.dxf.layer, _original_geometry(e))
            for layout in doc.layouts for e in layout}


def _signature(entity):
    d = entity.dxf
    if entity.dxftype() == "LWPOLYLINE":
        return tuple(entity.get_points("xyb"))
    if entity.dxftype() == "POINT":
        return tuple(d.location)
    if entity.dxftype() == "LINE":
        return tuple(d.start), tuple(d.end)
    if entity.dxftype() == "CIRCLE":
        return tuple(d.center), d.radius, tuple(d.extrusion)
    return d.text, tuple(d.insert), d.style


def combine(folder, review):
    path = folder/"combined.dxf"
    doc = read_dxf(folder/"base.dxf")
    original = _identities(doc)
    space = doc.modelspace()
    doc.units = ezdxf.units.M
    # 기존 레이어 이름, 표시 상태, 색과 문자 스타일은 건드리지 않는다.
    n = 1
    prefix = "KPG_P_"
    while any(prefix+k in doc.layers for k in _COLORS) or prefix+"TEXT" in doc.styles:
        n += 1
        prefix = f"KPG_P{n}_"
    names = {key: prefix+key for key in _COLORS}
    for key, color in _COLORS.items():
        doc.layers.add(names[key], color=color, lineweight=35 if key.startswith(("EDGE", "TOE")) else 18)
    doc.styles.add(prefix+"TEXT", font="malgun.ttf")
    road_plan_world.write(folder/"plan_world.dxf", review.layout.plan)
    standalone = ezdxf.readfile(folder/"plan_world.dxf")
    additions = []
    for entity in standalone.modelspace():
        copy = entity.copy()
        copy.dxf.layer = names[entity.dxf.layer]
        if copy.dxftype() == "TEXT":
            copy.dxf.style = prefix+"TEXT"
        space.add_entity(copy)
        additions.append(copy)
    for i, item in enumerate(review.conflicts, 1):
        x, y = item["e_m"], item["n_m"]
        attrs = {"layer": names["CHECK"]}
        additions.append(space.add_circle((x, y), .4, dxfattribs=attrs))
        label = space.add_text(f"C{i:03}", height=.35, dxfattribs={**attrs, "style": prefix+"TEXT"})
        label.set_placement((x+.5, y+.25))
        additions.append(label)
        item["id"] = f"C{i:03}"
    new = {e.dxf.handle: (e.dxf.layer, e.dxftype(), _signature(e)) for e in additions}
    doc.saveas(path)
    result = read_dxf(path)
    after = _identities(result)
    if (result.units != ezdxf.units.M or len(after) != len(original)+len(new)
            or any(after.get(h) != v for h, v in original.items())):
        raise ValueError("합성 DXF의 원본 객체, 좌표, 레이어 또는 단위가 달라졌습니다")
    for handle, signature in new.items():
        e = result.entitydb.get(handle)
        if e is None or (e.dxf.layer, e.dxftype(), _signature(e)) != signature:
            raise ValueError("재개방한 합성 DXF의 계획 도형이 달라졌습니다")
    audit = result.audit()
    if audit.has_errors or audit.has_fixes:
        raise ValueError("합성 DXF에 복구가 필요한 객체가 있습니다. 원도를 정리한 사본으로 다시 확인하세요")
    return names


def _table(path, rows, columns):
    write_csv(path, tuple(columns.values()),
              ({label: _cell(row.get(k)) for k, label in columns.items()} for row in rows))


def tables(folder, review):
    _table(folder/"conflicts.csv", review.conflicts,
           dict(id="번호", role="구분", layer="현황 레이어", handle="객체 핸들", zone="계획 범위",
                start_m="구간 시점(m)", end_m="구간 종점(m)", e_m="대표 E(m)", n_m="대표 N(m)", status="상태"))
    rows = []
    for st, r in zip(review.layout.plan["stations"], review.layout.rows, strict=True):
        row = {k: r.get(k) for k in ("sheet_label", "face", "station_m", "axis_station_m", "e_m", "n_m",
                                      "left_width_m", "right_width_m", "ground_z_m", "design_z_m",
                                      "cut_m2", "fill_m2", "cut_m3", "fill_m3", "issue")}
        for side in ("left", "right"):
            for part in ("edge", "toe"):
                key = side+"_"+part
                row[key+"_e"], row[key+"_n"] = st[key] or (None, None)
        rows.append(row)
    keys = dict(sheet_label="측점", face="전후", station_m="누가거리(m)", axis_station_m="평면 측선(m)",
                e_m="중심 E(m)", n_m="중심 N(m)", left_width_m="좌폭(m)", right_width_m="우폭(m)")
    for side, title in (("left", "좌"), ("right", "우")):
        for part, label in (("edge", "포장"), ("toe", "사면")):
            for coord in ("e", "n"):
                keys[f"{side}_{part}_{coord}"] = f"{title}측 {label} 끝 {coord.upper()}(m)"
    keys.update(ground_z_m="지반고(m)", design_z_m="계획고(m)", cut_m2="절토(㎡)", fill_m2="성토(㎡)",
                cut_m3="구간 절토(㎥)", fill_m3="구간 성토(㎥)", issue="검토 사항")
    _table(folder/"stations.csv", rows, keys)
    return rows
