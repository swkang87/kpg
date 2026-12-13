"""검토용 계획평면도의 실좌표 DXF. 좌표는 동·북 순이며 단위는 m다."""
from math import atan2, degrees, dist
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .civil_sheets_layout import _drawing


_PATHS = {"left_edge": "EDGE_L", "right_edge": "EDGE_R", "left_toe": "TOE_L", "right_toe": "TOE_R"}


def _limits(station):
    return tuple(station[side+"_toe"] or station[side+"_edge"] for side in ("left", "right"))


def _mark(space, station):
    """동일 측점의 직전·직후는 좌우를 나눠 표기하고 동일한 실좌표 점을 유지한다."""
    a, b = _limits(station)
    center = station["center"]
    space.add_point(center, dxfattribs={"layer": "STATION"})
    space.add_line(a, b, dxfattribs={"layer": "SECTION"})
    end = a if station["face"] == "before" else b
    length = dist(end, center)
    dx, dy = ((p-q)/length for p, q in zip(end, center))
    angle = (degrees(atan2(dy, dx)) + 90) % 180 - 90
    # 표기는 도로 바깥쪽에 두고 수평 기준으로 뒤집히지 않게 한다.
    along = dx > 0 or (dx == 0 and dy < 0)
    text = space.add_text(station["sheet_label"], height=.4, rotation=angle,
                          dxfattribs={"layer": "NOTE", "style": "KPG"})
    alignment = TextEntityAlignment.MIDDLE_LEFT if along else TextEntityAlignment.MIDDLE_RIGHT
    text.set_placement((end[0]+dx*.5, end[1]+dy*.5), align=alignment)


def _verify(path, geometry):
    doc = ezdxf.readfile(path)
    audit = doc.audit()
    if doc.units != ezdxf.units.M or audit.has_errors or audit.has_fixes:
        raise ValueError("실좌표 평면도 DXF의 단위나 객체를 확인하세요")
    space = doc.modelspace()
    centers = space.query('POINT[layer=="STATION"]')
    lines = space.query('LINE[layer=="SECTION"]')
    for station, center, line in zip(geometry["stations"], centers, lines, strict=True):
        left, right = _limits(station)
        if (tuple(center.dxf.location)[:2] != station["center"] or
                tuple(line.dxf.start)[:2] != left or tuple(line.dxf.end)[:2] != right):
            raise ValueError(f"{station['sheet_label']} 실좌표 평면도 측선이 횡단과 다릅니다")
    axes = space.query('LWPOLYLINE[layer=="AXIS"]')
    if len(axes) != 1 or axes[0].get_points("xyb") != geometry["axis_cad"]:
        raise ValueError("실좌표 평면도 중심선의 원호나 좌표가 다릅니다")
    for key, layer in _PATHS.items():
        paths = [s[key] for s in geometry["segments"] if s[key]]
        if [e.get_points("xy") for e in space.query(f'LWPOLYLINE[layer=="{layer}"]')] != paths:
            raise ValueError(f"실좌표 평면도 {layer}의 경계 좌표가 다릅니다")


def write(path: Path, geometry: dict, warning=""):
    """새 DXF의 평면선형·횡단·사면을 저장한 뒤 다시 읽어 도면 좌표를 대조한다."""
    doc = _drawing(ezdxf.units.M)
    doc.layers.add("SECTION", color=9, lineweight=13)
    for layer in _PATHS.values():
        doc.layers.add(layer, color=1 if layer.startswith("EDGE") else 3, lineweight=35)
    space = doc.modelspace()
    space.add_lwpolyline(geometry["axis_cad"], format="xyb", dxfattribs={"layer": "AXIS"})
    for segment in geometry["segments"]:
        for key, layer in _PATHS.items():
            if segment[key]:
                space.add_lwpolyline(segment[key], dxfattribs={"layer": layer})
    for station in geometry["stations"]:
        _mark(space, station)
    if warning:
        limits = [p for s in geometry["stations"] for p in _limits(s)]
        text = space.add_text(warning, height=.5, dxfattribs={"layer": "NOTE", "style": "KPG"})
        text.set_placement((min(p[0] for p in limits), max(p[1] for p in limits) + 3))
    with path.open("x", encoding="utf-8") as stream:
        doc.write(stream)
    _verify(path, geometry)
