"""제약 삼각망의 검산표, ZWCAD용 3DFACE, LandXML과 휴대폰 검토용 그림."""
from datetime import datetime, timezone
from math import floor, log10
from xml.sax.saxutils import quoteattr

import ezdxf
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from pyproj import CRS

from .cad_preview import _korean_font
from .report import write_csv
from .tin_mesh import check


def _tables(folder, labels, logs, mesh, residuals, stats, cancel):
    def nodes():
        for i, (label, point) in enumerate(zip(labels, mesh.xyz)):
            if i % 1024 == 0:
                check(cancel)
            yield dict(id=label, e_m=point[0], n_m=point[1], z_m=point[2])

    def faces():
        for i, (a, b, c) in enumerate(mesh.triangles):
            if i % 1024 == 0:
                check(cancel)
            mask = mesh.reasons[i]
            reason = "+".join(k for flag, k in ((1, "edge"), (2, "slope"), (4, "nodata")) if mask & flag)
            yield dict(face=i+1, a=labels[a], b=labels[b], c=labels[c], status="skip" if reason else "used",
                       reason=reason, area_m2=mesh.area[i], surface_m2=mesh.inclined[i],
                       longest_m=mesh.longest[i], slope_deg=mesh.slope[i])

    def constraints():
        for edge, (line, part, start, end) in mesh.constraints.items():
            yield dict(line=line, part=part, start=labels[start], end=labels[end],
                       adjacent_faces=mesh.incidence[edge])

    def edits():
        for i, (kind, label, before, after) in enumerate(logs, 1):
            row = dict(edit=i, kind=kind, id=label)
            for prefix, point in (("before", before), ("after", after)):
                if point:
                    row.update({prefix+"_"+key+"_m": value for key, value in zip("enz", point)})
            yield row

    write_csv(folder / "nodes.csv", ("id", "e_m", "n_m", "z_m"), nodes())
    write_csv(folder / "faces.csv", ("face", "a", "b", "c", "status", "reason", "area_m2",
                                     "surface_m2", "longest_m", "slope_deg"), faces())
    write_csv(folder / "constraints.csv", ("line", "part", "start", "end", "adjacent_faces"), constraints())
    if logs:
        write_csv(folder / "edits.csv", ("edit", "kind", "id", "before_e_m", "before_n_m", "before_z_m",
                                         "after_e_m", "after_n_m", "after_z_m"), edits())
    if residuals:
        write_csv(folder / "check_residuals.csv", ("id", "e_m", "n_m", "measured_m", "tin_m",
                                                   "residual_m", "face", "status"), residuals)
    # 납품표는 자유 입력(점명·표고 기준명)과 측점별 위치·표고를 포함하지 않는다.
    safe = {k: v for k, v in stats.items() if k not in ("grid", "datum", "assessment", "preview", "work_area")}
    write_csv(folder / "tin_checks.csv", tuple(safe), [safe])


def _export(folder, mesh, cancel, epsg):
    drawing = ezdxf.new("R2010", units=ezdxf.units.M)
    drawing.layers.add("KPG_TIN", color=4)
    drawing.layers.add("KPG_BREAKLINE", color=30)
    msp = drawing.modelspace()
    now = datetime.now(timezone.utc)
    crs = CRS.from_epsg(epsg)
    faces = mesh.triangles[mesh.accepted]
    ids = np.zeros(len(mesh.xyz), dtype=int)
    used = np.unique(faces)
    ids[used] = np.arange(1, len(used)+1)
    with (folder / "tin.xml").open("x", encoding="utf-8", newline="\n") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2" '
                f'date="{now:%Y-%m-%d}" time="{now:%H:%M:%S}Z">\n'
                '<Units><Metric linearUnit="meter" areaUnit="squareMeter" volumeUnit="cubicMeter" '
                'temperatureUnit="celsius" pressureUnit="milliBars" angularUnit="decimal degrees" '
                'directionUnit="decimal degrees"/></Units>\n'
                f'<CoordinateSystem name={quoteattr(crs.name)} epsgCode="{epsg}" '
                f'ogcWktCode={quoteattr(crs.to_wkt())}/>\n'
                '<Surfaces><Surface name="KPG_TIN"><Definition surfType="TIN"><Pnts>\n')
        for i in used:
            if i % 1024 == 0:
                check(cancel)
            east, north, z = mesh.xyz[i]
            # LandXML의 수평 좌표는 북·동, DXF는 동·북 순서다.
            f.write(f'<P id="{ids[i]}">{north:.17g} {east:.17g} {z:.17g}</P>\n')
        f.write('</Pnts><Faces>\n')
        for i, tri in enumerate(faces):
            if i % 512 == 0:
                check(cancel)
            a, b, c = ids[tri]
            f.write(f"<F>{a} {b} {c}</F>\n")
            msp.add_3dface(mesh.xyz[tri].tolist(), dxfattribs={"layer": "KPG_TIN"})
        f.write('</Faces></Definition></Surface></Surfaces></LandXML>\n')
    for _, _, a, b in mesh.constraints.values():
        msp.add_line(mesh.xyz[a], mesh.xyz[b], dxfattribs={"layer": "KPG_BREAKLINE"})
    check(cancel)
    drawing.saveas(folder / "tin.dxf")


def _preview(path, mesh, stats, residuals, cancel):
    face = _korean_font()
    ko = bool(face)
    ink, muted, accent = "#143649", "#4e6876", "#047865"
    hi = "#ffca52"
    image = Image.new("RGB", (1600, 1120), "#f4f7f8")
    d = ImageDraw.Draw(image)
    fonts = {size: ImageFont.truetype(face[0], size, index=face[1]) if face else ImageFont.load_default(size=size)
             for size in (18, 20, 22, 24, 30, 36, 38)}

    def text(x, y, value, size=22, color=ink, anchor="lm"):
        d.text((x, y), value, fill=color, font=fonts[size], anchor=anchor)

    d.rectangle((0, 0, 1600, 118), fill=ink)
    text(45, 56, "KPG", 36, "#7cead5")
    text(155, 55, "제약 삼각망" if ko else "Constrained TIN", 38, "white")
    text(1550, 56, stats["crs"]+"    /    m", 24, "#d0e0ea", "rm")
    # 평면에서 실제 종횡비를 유지한다. 원본 점명과 개별 검증 좌표는 그리지 않는다.
    w, h = 1080, 810
    canvas = Image.new("RGB", (2*w, 2*h), "#e7edef")
    draw = ImageDraw.Draw(canvas)
    xy = mesh.xyz[:, :2]
    span = np.ptp(xy, axis=0)
    center = (xy.min(axis=0)+xy.max(axis=0))/2
    scale = min((w-144)/span[0], (h-130)/span[1])
    screen = np.rint((xy-center)*[2*scale, -2*scale]+[w, h]).astype(int)
    lo, top = stats["min_z_m"], stats["max_z_m"]
    palette = np.array(((38, 92, 132), (45, 138, 154), (86, 174, 147), (163, 198, 132),
                        (230, 203, 132), (215, 150, 95), (159, 94, 65)))
    lut = np.column_stack([np.interp(np.linspace(0, 1, 256), np.linspace(0, 1, len(c)), c)
                           for c in palette.T]).astype(np.uint8)
    mean_z = mesh.xyz[mesh.triangles, 2].mean(axis=1)
    levels = np.rint(255*np.clip((mean_z-lo)/(top-lo), 0, 1)).astype(int) if top > lo else np.full(len(mean_z), 110)
    for i, tri in enumerate(mesh.triangles):
        if i % 1024 == 0:
            check(cancel)
        fill = tuple(lut[levels[i]]) if mesh.accepted[i] else "#f3d6d0"
        outline = ("#345e67" if mesh.accepted[i] else "#d9a79c") if len(levels) <= 10000 else None
        draw.polygon([tuple(p) for p in screen[tri]], fill=fill, outline=outline, width=2)
    if len(xy) <= 600:
        for x, y in screen:
            draw.ellipse((x-5, y-5, x+5, y+5), fill="#132f42", outline="white", width=2)
    for a, b in mesh.constraints:
        line = [tuple(screen[a]), tuple(screen[b])]
        draw.line(line, ink, 12)
        draw.line(line, hi, 7)
    valid = [r for r in residuals if r["status"] == "used"]
    for row in valid:
        x, y = (np.array((row["e_m"], row["n_m"]))-center)*[2*scale, -2*scale]+[w, h]
        draw.ellipse((x-10, y-10, x+10, y+10), fill="white", outline=ink, width=5)
    image.paste(canvas.resize((w, h), Image.Resampling.LANCZOS), (38, 150))
    text(85, 188, "N", 20, ink, "mm")
    d.polygon(((85, 207), (73, 245), (85, 238), (97, 245)), fill=ink)
    raw = 174/scale
    length = max(c * 10**floor(log10(raw)) for c in (1, 2, 5) if c*10**floor(log10(raw)) <= raw)
    end = 68+length*scale
    d.line((68, 928, end, 928), ink, 4)
    for x in (68, end):
        d.line((x, 918, x, 932), ink, 3)
    text(66, 898, f"{length:g} m", 18)
    d.rectangle((1140, 150, 1560, 960), fill="white")
    text(1170, 190, "면적과 연결" if ko else "Geometry", 24, accent)

    def entry(y, label, value):
        text(1170, y, label, 20, muted)
        text(1530, y, value, 22, ink, "rm")

    entry(248, "수평 면적" if ko else "Plan area", f"{stats['area_m2']:,.2f} m²")
    entry(300, "표면적" if ko else "Surface", f"{stats['surface_m2']:,.2f} m²")
    entry(352, "사용 절점" if ko else "Used nodes", f"{stats['used_nodes']:,} / {stats['nodes']:,}")
    entry(404, "유효 삼각형" if ko else "Valid faces", f"{stats['faces']:,}")
    entry(456, "제약 변" if ko else "Locked edges", f"{stats['constraints']:,}")
    entry(508, "제외 삼각형" if ko else "Rejected faces", f"{stats['rejected_faces']:,}")
    d.line((1170, 552, 1530, 552), "#dce6eb", 2)
    text(1170, 600, "높이 검토" if ko else "Elevation", 24, accent)
    entry(658, "최대 경사" if ko else "Max slope", f"{stats['steepest_deg']:.2f}°")
    entry(710, "최대 수평 변" if ko else "Max edge", f"{stats['longest_m']:.3f} m")
    entry(762, "검증점" if ko else "Check points", f"{len(valid):,} / {len(residuals):,}")
    entry(814, "RMSE", f"{stats['rmse_m']:.4f} m" if valid else "-")
    entry(866, "평균 편차" if ko else "Mean offset", f"{stats['bias_m']:+.4f} m" if valid else "-")
    text(1170, 921, "편차 = TIN - 검증점" if ko else "Offset = TIN - check", 18, muted)
    text(40, 1010, "표고 (m)" if ko else "Height (m)", 20)
    image.paste(Image.fromarray(lut[None, :, :]).resize((440, 18)), (177, 1000))
    text(177, 1045, f"{lo:.3f}", 20)
    text(617, 1045, f"{top:.3f}", 20, ink, "rm")
    d.line((737, 1025, 799, 1025), ink, 8)
    d.line((737, 1025, 799, 1025), hi, 4)
    text(820, 1025, "브레이크라인" if ko else "Breakline")
    d.rectangle((1050, 1012, 1078, 1038), "#f3d6d0", outline="#d9a79c")
    text(1095, 1025, "제외 영역" if ko else "Rejected")
    d.ellipse((1320, 1014, 1342, 1036), fill="white", outline=ink, width=3)
    text(1360, 1025, "검증점" if ko else "Check points")
    image.save(path)


def write(folder, labels, logs, mesh, residuals, stats, cancel):
    check(cancel)
    _tables(folder, labels, logs, mesh, residuals, stats, cancel)
    check(cancel)
    _preview(folder / "tin.png", mesh, stats, residuals, cancel)
    check(cancel)
    _export(folder, mesh, cancel, int(stats["crs"].split(":")[1]))
