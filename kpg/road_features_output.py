"""후보와 승인 성과를 나눠 3차원 좌표 DXF와 측점·거리 검토 그림으로 내보낸다."""
from collections import Counter, defaultdict

import ezdxf
from PIL import Image, ImageDraw, ImageFont

from .cad_preview import _korean_font
from .config import InputError
from .road_features_model import LABELS, check, split

_COLORS = dict(zip(LABELS, ("#bd4338", "#135c99", "#148471", "#b87316", "#7254ab")))
_CAD = dict(zip(LABELS, (1, 5, 3, 30, 6)))


def _dxf(path, groups, approved, cancel):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.header["$PDMODE"] = 35
    msp = doc.modelspace()
    status = "APPROVED" if approved else "CANDIDATE"
    for i, points in enumerate(groups.values()):
        if i % 128 == 0:
            check(cancel)
        kind, side = points[0]["kind"], points[0]["side"]
        layer = f"KPG_{status}_{side}_{kind.upper()}"
        if layer not in doc.layers:
            doc.layers.add(layer, color=_CAD[kind])
        coords = [(p["easting_m"], p["northing_m"], p["elevation_m"]) for p in points]
        for location in coords:
            msp.add_point(location, dxfattribs=dict(layer=layer))
        if len(coords) > 1:
            msp.add_polyline3d(coords, dxfattribs=dict(layer=layer))
    check(cancel)
    doc.saveas(path)


def draw(path, session, points, approved, cancel):
    groups = defaultdict(list)
    for point in points:
        groups[point["segment"]].append(point)
    _dxf(path.with_suffix(".dxf"), groups, approved, cancel)
    check(cancel)
    face = _korean_font()
    if not face:
        raise InputError("도로 지형지물 미리보기에 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")
    fonts = {s: ImageFont.truetype(face[0], s, index=face[1]) for s in (19, 22, 28, 40)}
    image = Image.new("RGB", (1280, 1230), "white")
    d = ImageDraw.Draw(image)
    ink, muted, grid = "#19364b", "#486174", "#d2dde3"
    accent = "#046b5c" if approved else "#aa411c"

    def text(x, y, s, size=19, color=ink, anchor="lm"):
        d.text((x, y), str(s), fill=color, font=fonts[size], anchor=anchor)

    def mark(x, y, kind):
        # 도로 경계와 경계석 하단은 위치가 겹칠 수 있어 경계는 고리로 표시한다.
        if kind == "edge":
            d.ellipse((x-9, y-9, x+9, y+9), outline=_COLORS[kind], width=3)
        else:
            d.ellipse((x-5, y-5, x+5, y+5), fill=_COLORS[kind], outline="white")

    d.rectangle((0, 0, 1279, 13), fill=accent)
    text(54, 63, "KPG    /    도로 지형지물", 22, accent)
    text(1220, 63, f"{session.crs}    ·    단위 m", 22, muted, "rm")
    text(54, 123, "승인한 지형지물" if approved else "검토 후보   /   미승인 원안", 40)
    text(1220, 124, f"횡단 {len(session.sections):,}곳    ·    표시 {len(points):,}점", 22, ink, "rm")
    counts = Counter(p["kind"] for p in points)
    for i, (kind, label) in enumerate(LABELS.items()):
        x = 65+i*233
        mark(x, 199, kind)
        text(x+20, 199, f"{label}   {counts[kind]:,}점", 19, _COLORS[kind])

    def plot(rect, limits):
        x0, y0, x1, y1 = rect
        lo, hi, bottom, top = limits

        def project(x, y):
            return x0+(x-lo)/(hi-lo)*(x1-x0), y1-(y-bottom)/(top-bottom)*(y1-y0)

        d.rectangle(rect, fill="#f1f5f7")
        for i in range(5):
            x, y = lo+(hi-lo)*i/4, bottom+(top-bottom)*i/4
            u, v = project(x, y)
            d.line((x0, v, x1, v), grid)
            d.line((u, y0, u, y1), grid)
            text(x0-13, v, f"{y:.2f}", 19, muted, "rm")
            text(u, y1+24, f"{x:.2f}", 19, muted, "mm")
        return project

    text(54, 274, "측점별 연결 상태", 28)
    text(1220, 274, "가로 측점 거리    ·    세로 횡단 거리 (왼쪽 음수, 오른쪽 양수)", 19, muted, "rm")
    sections = list(session.sections.values())
    a, b = sections[0]["station_m"], sections[-1]["station_m"]
    width = max(max(s["left_m"], s["right_m"]) for s in sections)
    pad = .5 if a == b else 0.
    plan = plot((130, 325, 1188, 640), (a-pad, b+pad, -width, width))
    for group in groups.values():
        if len(group) > 1:
            d.line([plan(p["station_m"], p["offset_m"]) for p in group],
                   fill=_COLORS[group[0]["kind"]], width=3)
    for p in points:
        mark(*plan(p["station_m"], p["offset_m"]), p["kind"])
    # 상·하단이 한 기호 폭에 겹치는 경우 상단은 바깥쪽 눈금으로도 나타낸다.
    for p in points:
        if p["kind"] == "curb_top":
            x, y = plan(p["station_m"], p["offset_m"])
            sign = 1 if p["side"] == "L" else -1
            d.line((x, y+sign*7, x, y+sign*14), fill=_COLORS[p["kind"]], width=3)
    if not points:
        text(650, 484, "조건에 맞는 후보가 없습니다", 22, muted, "mm")

    check(cancel)
    counts = Counter(p["station"] for p in points)
    name = max(session.profiles, key=lambda n: (counts[n], len(session.profiles[n])))
    text(54, 752, f"대표 횡단    {name}", 28)
    text(1220, 752, "가로 횡단 거리    ·    세로 표고", 19, muted, "rm")
    profile = session.profiles[name]
    shown = [p for p in points if p["station"] == name]
    elevations = [p[1] for p in profile]+[p["elevation_m"] for p in shown]
    low, high = min(elevations, default=0), max(elevations, default=1)
    pad = max(.1, (high-low)*.1)
    s = session.sections[name]
    cross = plot((130, 805, 1188, 1085), (-s["left_m"], s["right_m"], low-pad, high+pad))
    for run in split(profile, session.gap):
        line = [cross(*pt) for pt in run]
        if len(line) == 1:
            d.point(line[0], ink)
        else:
            d.line(line, fill=ink, width=3)
    for p in shown:
        mark(*cross(p["offset_m"], p["elevation_m"]), p["kind"])
    note = ("승인 및 정정한 점을 표시합니다. 실측과 표고 기준을 확인하세요." if approved else
            "자동 추정한 후보입니다. 승인한 점만 별도 파일에 저장합니다.")
    text(54, 1179, note, 22, accent)
    image.save(path.with_suffix(".png"))
