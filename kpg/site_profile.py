"""단지의 블록 도심을 통과하는 기선 평행 종단. 횡단 토공량에 관여하지 않는다."""
from math import hypot
from shapely import LineString, Polygon

from designcore.alignment import Position
from .report import write_csv
from .terrain_link import describe, notice


def alignment(axis, block):
    """기선 누가거리로 표시한다. 볼록 블록 본체의 좌우 경계 사이만 자른다."""
    x, y = axis["start"]
    u, v = axis["end"][0]-x, axis["end"][1]-y
    length = hypot(u, v)
    u, v = u/length, v/length
    poly = Polygon(block["boundary"])
    c = poly.centroid
    offset = (c.x-x)*v-(c.y-y)*u
    a, b = x+offset*v, y-offset*u
    trace = poly.intersection(LineString([(a, b), (a+length*u, b+length*v)]))
    if trace.is_empty or trace.geom_type != "LineString" or not trace.length:
        raise ValueError("블록 종단과 경계 교점을 확인하세요.")
    low, high = sorted((e-x)*u+(n-y)*v for e, n in (trace.coords[0], trace.coords[-1]))
    return offset, low, high, a, b, u, v


def profile(axis, block, terrain):
    offset, low, high, a, b, u, v = alignment(axis, block)
    mid = (low+high)/2
    p = Position(mid, a+u*mid, b+v*mid, -v, u, u, v)
    original = terrain.section(p, mid-low, high-mid)
    e0, n0 = block["boundary"][0]

    def row(s, z):
        e, n = a+u*s, b+v*s
        h = block["elevation_m"]+((e-e0)*block.get("grade_e_pct", 0)+(n-n0)*block.get("grade_n_pct", 0))/100
        return dict(block_id=block["id"], station_m=s, offset_m=offset, e_m=e, n_m=n,
                    ground_m=z, design_m=h, cut_height_m=None if z is None else z-h)

    if not original:
        return [row(low, None), row(high, None)]
    return [row(mid+pt.offset_m, pt.elevation_m) for pt in original]


def crossing(rows, station):
    """도심 종단의 범위 안에서만 교점을 구한다. 결측 표고는 그대로 남긴다."""
    from itertools import pairwise

    for a, b in pairwise(rows):
        lo, hi = a["station_m"], b["station_m"]
        if lo-1e-9 <= station <= hi+1e-9 and hi > lo:
            t = max(0., min(1., (station-lo)/(hi-lo)))
            result = dict(a, station_m=station)
            for key in ("e_m", "n_m", "ground_m", "design_m", "cut_height_m"):
                result[key] = (None if a[key] is None or b[key] is None else
                               a[key]+t*(b[key]-a[key]))
            return result
    return None


class Profiles:
    """같은 기선·같은 횡거리인 판만 겹친다. 블록별 종단은 한 번만 자른다."""

    def __init__(self, doc, project):
        self.doc = doc
        self.axis = project["axis"]
        self.blocks = {b["id"]: b for b in project["blocks"]}
        self.old = {b["id"]: b for b in doc.initial.project["blocks"]}
        self.cache = {}

    def at(self, row):
        name = row["block_id"]
        block = self.blocks[name]
        if name not in self.cache:
            new = profile(self.axis, block, self.doc.terrain)
            old = []
            axis = self.doc.initial.project["axis"]
            if (name in self.old and all(axis[k] == self.axis[k] for k in ("start", "end"))
                    and abs(alignment(axis, self.old[name])[0]-new[0]["offset_m"]) <= 1e-9):
                old = profile(axis, self.old[name], self.doc.terrain)
                lo = max(old[0]["station_m"], new[0]["station_m"])
                hi = min(old[-1]["station_m"], new[-1]["station_m"])
                old = ([crossing(old, lo), *(p for p in old if lo < p["station_m"] < hi),
                        crossing(old, hi)] if hi > lo else [])
            self.cache[name] = new, old
        new, old = self.cache[name]
        return block, new, old, crossing(new, row["station_m"])


def picture(rows, warning=""):
    from PIL import Image, ImageDraw, ImageFont
    from .cad_preview import _korean_font
    face = _korean_font()
    if not face:
        raise ValueError("단지 종단 그림에 사용할 한글 글꼴을 확인하세요.")
    path, index = face
    im = Image.new("RGB", (1500, 640), "#13232e")
    draw = ImageDraw.Draw(im)
    ink, quiet, green, gold = "#e6eef2", "#a6bdca", "#63dfc5", "#ffc06a"
    fonts = {n: ImageFont.truetype(path, n, index=index) for n in (21, 23, 32)}

    def text(x, y, title, size=23, color=ink, anchor="lm"):
        draw.text((x, y), title, font=fonts[size], fill=color, anchor=anchor)

    a, b = rows[0], rows[-1]
    start, end = a["station_m"], b["station_m"]
    text(44, 48, a["block_id"][:20]+"    /    블록 종단", 32)
    text(1448, 48, f'연장 {end-start:,.2f} m     |     기선 횡거리 {a["offset_m"]:+,.2f} m', color=green, anchor="rm")
    text(44, 103, f'시점   E {a["e_m"]:.3f}    N {a["n_m"]:.3f}        종점   E {b["e_m"]:.3f}    N {b["n_m"]:.3f}', 21, quiet)
    heights = [r[k] for r in rows for k in ("ground_m", "design_m") if r[k] is not None]
    z0, z1 = min(heights), max(heights)
    pad = max(.1, (z1-z0)*.22)
    z0, z1 = z0-pad, z1+pad

    def at(s, h):
        return 155+1260*(s-start)/(end-start), 483-295*(h-z0)/(z1-z0)

    for i in range(5):
        z = z0+i*(z1-z0)/4
        x, y = at(start, z)
        draw.line((x, y, 1415, y), fill="#345061", width=2)
        text(139, y, f"{z:.3f}", 21, quiet, "rm")
    for i in range(7):
        s = start+i*(end-start)/6
        x, y = at(s, z0)
        draw.line((x, 188, x, y), fill="#284151", width=1)
        text(x, 518, f"{s:.2f}", 21, quiet, "mm")
    text(44, 151, "표고 m", 21, quiet)
    text(1448, 560, "기선 누가거리 m", 21, quiet, "rm")
    for key, color, title, x in (("ground_m", green, "원지반", 1090), ("design_m", gold, "계획면", 1270)):
        text(x, 149, "━━  "+title, 23, color)
        if a[key] is not None:
            draw.line([at(r["station_m"], r[key]) for r in rows], fill=color, width=5)
    note = ("블록 도심을 지나는 기선 평행선   ·   본체 경계 안쪽   ·   가로와 세로 축척은 다릅니다."
            if a["ground_m"] is not None else "종단 지형 범위 부족   /   지반선 미표시")
    if warning:
        note += "    /    "+warning
    text(44, 597, note, 21, quiet if a["ground_m"] is not None else gold)
    return im


def export(output, project, terrain):
    """평면·횡단 DXF와 별도로 1:1 종단을 저장한다. 결측부는 계획선만 그린다."""
    import ezdxf
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.styles.add("KPG_KR", font="malgun.ttf")
    for layer, color in (("지반", 3), ("계획", 1), ("주기", 7)):
        doc.layers.add("종단_"+layer, color=color)
    ms = doc.modelspace()
    warning = notice(describe(terrain))
    profiles = [profile(project["axis"], block, terrain) for block in project["blocks"]]
    width = max(p[-1]["station_m"]-p[0]["station_m"] for p in profiles)
    h = width/65
    top = 0
    for i, rows in enumerate(profiles, 1):
        a = rows[0]
        vals = [r[k] for r in rows for k in ("ground_m", "design_m") if r[k] is not None]
        datum = min(vals)
        base = top-(max(vals)-datum)-5*h
        heading = (f'{a["block_id"]}   종단   시작 {a["station_m"]:.3f} m    횡거리 {a["offset_m"]:+.3f} m'
                   f'    기준고 {datum:.3f} m' + ("   지반 미확인" if a["ground_m"] is None else ""))
        ms.add_text(heading, height=h, dxfattribs=dict(insert=(0, top-2*h), layer="종단_주기", style="KPG_KR"))
        for key, layer in (("ground_m", "지반"), ("design_m", "계획")):
            if a[key] is not None:
                ms.add_lwpolyline([(r["station_m"]-a["station_m"], base+r[key]-datum) for r in rows],
                                  dxfattribs={"layer": "종단_"+layer})
        if warning:
            ms.add_text(warning, height=h, dxfattribs=dict(insert=(0, base-2.6*h), layer="종단_주기", style="KPG_KR"))
        ms.add_line((0, base-h), (rows[-1]["station_m"]-a["station_m"], base-h), dxfattribs={"layer": "종단_주기"})
        if i == 1:
            picture(rows, warning).save(output/"site_profile.png")
        top = base-4*h
    doc.set_modelspace_vport(height=max(width, -top*1.2), center=(width/2, top/2))
    doc.saveas(output/"site_profile.dxf")
    write_csv(output/"site_profile.csv", list(profiles[0][0]), (r for rows in profiles for r in rows))


def show(editor):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QPixmap
    from PySide6.QtWidgets import QDialog, QVBoxLayout
    from PIL.ImageQt import ImageQt
    from .desktop_widgets import label, button

    data = editor.state.project
    block = next(b for b in data["blocks"] if b["id"] == editor.model.rows[editor.index]["block_id"])
    view = QDialog(editor)
    view.setWindowTitle("단지 종단")
    layout = QVBoxLayout(view)
    rows = profile(data["axis"], block, editor.doc.terrain)
    graph = label()
    width = min(1180, editor.screen().availableGeometry().width()-100)
    image = picture(rows, notice(editor.record.get("terrain_review")))
    graph.setPixmap(QPixmap.fromImage(ImageQt(image)).scaledToWidth(width, Qt.SmoothTransformation))
    layout.addWidget(graph)
    layout.addWidget(label("새 판 저장 시 전체 블록의 종단은 site_profile.dxf와 CSV에, 첫 블록 그림은 PNG에 저장됩니다."))
    layout.addWidget(button("닫기", "", view.accept))
    view.exec()
    view.deleteLater()
