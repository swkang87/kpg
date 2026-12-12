"""지형 편집의 원본 격자 출력, 도면, 높이표 및 검토 그림."""
import ezdxf
import numpy as np
from PIL import Image, ImageDraw, ImageFont
import rasterio

from .cad_preview import _korean_font
from .earthwork_sections import check
from .report import write_csv
from .surface_model import runs


def _grid(path, source, z, datum, difference, cancel):
    with rasterio.open(path, "w", driver="GTiff", dtype="float64", count=1, nodata=np.nan,
                       crs=source.crs, transform=source.transform, width=source.width,
                       height=source.height, tiled=True, blockxsize=512, blockysize=512,
                       compress="deflate", predictor=3) as dst:
        dst.set_band_unit(1, "m")
        dst.set_band_description(1, "edited - source" if difference else "edited elevation")
        if datum:
            dst.update_tags(vertical_datum=datum)
        if difference:
            dst.update_tags(sign="edited - source")
        for _, tile in dst.block_windows(1):
            check(cancel)
            dst.write(z[tile.toslices()], 1, window=tile)


def _drawing(layers):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    for name, color in layers.items():
        doc.layers.add(name, color=color)
    return doc, doc.modelspace()


def _edits(folder, state, cancel):
    doc, msp = _drawing(dict(OFFSET=4, FLAT=3, MASK=1, BREAKLINE=2, SECTION=6))

    def rows():
        for i, edit in enumerate(state.edits, 1):
            check(cancel)
            attrs = dict(layer=edit.kind.upper())
            if edit.kind == "breakline":
                msp.add_polyline3d(edit.vertices, dxfattribs=attrs)
            else:
                if edit.kind == "flat":
                    attrs["elevation"] = edit.value
                msp.add_lwpolyline(edit.vertices, close=True, dxfattribs=attrs)
            for j, p in enumerate(edit.vertices, 1):
                yield dict(edit=i, kind=edit.kind, vertex=j, e_m=p[0], n_m=p[1],
                           z_m=p[2] if len(p) == 3 else None,
                           offset_m=edit.value if edit.kind == "offset" else None,
                           target_m=edit.value if edit.kind == "flat" else None,
                           half_width_m=edit.width if edit.kind == "breakline" else None)

    write_csv(folder / "edits.csv", ("edit", "kind", "vertex", "e_m", "n_m", "z_m",
                                      "offset_m", "target_m", "half_width_m"), rows())
    if state.section:
        msp.add_line(*state.section, dxfattribs=dict(layer="SECTION"))
    doc.saveas(folder / "edits.dxf")


def _table(folder, profile, cancel):
    columns = dict(distance_m=profile.distance, e_m=profile.east, n_m=profile.north,
                   before_m=profile.before, after_m=profile.after, design_m=profile.design,
                   after_minus_before_m=profile.after-profile.before,
                   after_minus_design_m=profile.after-profile.design,
                   before_grade_pct=profile.before_grade, after_grade_pct=profile.after_grade,
                   design_grade_pct=profile.design_grade)

    def rows():
        for i, values in enumerate(zip(*columns.values())):
            if i % 1024 == 0:
                check(cancel)
            yield {k: float(v) for k, v in zip(columns, values) if np.isfinite(v)}

    write_csv(folder / "section.csv", tuple(columns), rows())


def _canvas(width, height):
    image = Image.new("RGB", (width, height), "#f5f8fb")
    draw = ImageDraw.Draw(image)
    face = _korean_font()
    fonts = {s: ImageFont.truetype(face[0], s, index=face[1]) if face else ImageFont.load_default(size=s)
             for s in (18, 21, 30)}

    def text(x, y, label, size=21, anchor="lm", color="#203448"):
        draw.text((x, y), label, font=fonts[size], anchor=anchor, fill=color)
    return image, draw, text, bool(face)


def _section(folder, p, cancel):
    _table(folder, p, cancel)
    doc, msp = _drawing(dict(BEFORE=30, AFTER=3, DESIGN=6))
    image, draw, text, ko = _canvas(1440, 640)
    text(42, 48, "KPG   /   " + ("A - B 단면   ·   표고 (m)" if ko else "A - B   /   elevation (m)"), 30)
    all_z = np.r_[p.before, p.after, p.design]
    low, high = np.nanmin(all_z), np.nanmax(all_z)
    pad = max(.05, (high-low)*.10)
    low, high = low-pad, high+pad
    left, top, width, height = 160, 102, 1190, 413
    x = left + width*p.distance/p.distance[-1]
    for t in np.linspace(0, 1, 6):
        u, v = left+width*t, top+height*t
        draw.line((u, top, u, top+height), "#ccd8e2", 1)
        draw.line((left, v, left+width, v), "#ccd8e2", 1)
        text(u, top+height+28, f"{p.distance[-1]*t:.3f}", 18, "mm")
        text(left-12, v, f"{high-(high-low)*t:.3f}", 18, "rm")
    text(left+width/2, 595, "시점으로부터 거리 (m)" if ko else "Distance from A (m)", 21, "mm")
    series = (("after", "편집 후", "#078777", 6), ("before", "원본", "#c9641a", 3),
              ("design", "계획", "#6540a2", 2))
    for index, (attr, label, color, weight) in enumerate(series):
        z = getattr(p, attr)
        if not np.isfinite(z).any():
            continue
        loc = 810 + index*200
        draw.line((loc, 48, loc+40, 48), color, weight)
        text(loc+52, 48, label if ko else attr.capitalize())
        y = top + (high-z)*height/(high-low)
        layer = dict(layer=attr.upper())
        for i, j in runs(z, getattr(p, attr+"_grade")):
            check(cancel)
            if i+1 == j:
                msp.add_point((p.distance[i], z[i]), dxfattribs=layer)
                draw.ellipse((x[i]-4, y[i]-4, x[i]+4, y[i]+4), fill=color)
            else:
                msp.add_lwpolyline(zip(p.distance[i:j], z[i:j]), dxfattribs=layer)
                draw.line(list(zip(x[i:j], y[i:j])), color, weight)
    doc.saveas(folder / "section.dxf")
    check(cancel)
    image.save(folder / "section.png")


def _map(path, source, state, grid, difference):
    """미리보기에서 가로·세로의 실제 거리 비율을 맞춘다."""
    image, draw, text, ko = _canvas(1440, 1040)
    if difference:
        label = "편집 후 - 원본 (m)" if ko else "Edited - original (m)"
        palette = ((36, 100, 183), (241, 244, 244), (192, 52, 29))
        high = max(abs(float(np.nanmin(grid))), abs(float(np.nanmax(grid))))
        low = -high
    else:
        label = "편집 지형 표고 (m)" if ko else "Edited elevation (m)"
        palette = ((34, 85, 117), (50, 133, 138), (100, 174, 140), (189, 199, 121),
                   (231, 188, 119), (190, 120, 89), (243, 225, 205))
        low, high = np.nanmin(grid), np.nanmax(grid)
    lut = np.column_stack([np.interp(np.linspace(0, 1, 257), np.linspace(0, 1, len(c)), c)
                           for c in zip(*palette)]).astype("uint8")
    text(42, 51, "KPG   /   " + label, 30)
    legend = Image.fromarray(lut[None, :, :]).resize((430, 20))
    image.paste(legend, (824, 40))
    text(812, 50, f"{low:.3f}", 18, "rm")
    text(1268, 50, f"{high:.3f}", 18)
    scale = min(1350/(source.width*source.dx), 830/(source.height*source.dy))
    w = max(1, round(scale*source.width*source.dx))
    h = max(1, round(scale*source.height*source.dy))
    x, y = (image.width-w)//2, 515-h//2
    col = np.minimum(((np.arange(w)+.5)*source.width/w).astype(int), source.width-1)
    row = np.minimum(((np.arange(h)+.5)*source.height/h).astype(int), source.height-1)
    z = grid[row[:, None], col]
    valid = np.isfinite(z)
    rgb = np.empty((h, w, 3), dtype=np.uint8)
    rgb[:] = (32, 52, 72)
    rgb[valid] = lut[np.rint((z[valid]-low)*256/(high-low)).astype(int)] if high > low else lut[128]
    image.paste(Image.fromarray(rgb), (x, y))

    def pixel(p):
        c, r = source.pixel(p[:2])
        return x+w*c/source.width, y+h*r/source.height

    if not difference:
        for edit in state.edits:
            pts = list(map(pixel, edit.vertices))
            if edit.kind != "breakline":
                pts.append(pts[0])
            draw.line(pts, "#203448", 4)
            draw.line(pts, "#ffe48c" if edit.kind == "breakline" else "#fafafa", 2)
    if state.section:
        line = list(map(pixel, state.section))
        draw.line(line, "#1d3048", 6)
        draw.line(line, "#67fcdb", 3)
        for point, name in zip(line, "AB"):
            a, b = point
            draw.ellipse((a-13, b-13, a+13, b+13), fill="#1d3048")
            text(a, b, name, 18, "mm", "white")
    text(44, 987, "북쪽이 위입니다. 짙은 남색은 결측입니다." if ko else "North up. Dark navy indicates missing data.")
    text(1390, 987, f"{source.width} x {source.height}    /    {source.dx:g} x {source.dy:g} m", 21, "rm")
    image.save(path)


def write_outputs(folder, source, state, z, section, cancel):
    datum = state.datum or source.datum
    delta = z-source.z
    for name, grid, diff in (("edited", z, False), ("difference", delta, True)):
        check(cancel)
        _grid(folder / (name + ".tif"), source, grid, datum, diff, cancel)
        check(cancel)
        _map(folder / ("difference.png" if diff else "preview.png"), source, state, grid, diff)
    if state.edits:
        _edits(folder, state, cancel)
    if section is not None:
        _section(folder, section, cancel)
    check(cancel)
    valid = int(np.isfinite(z).sum())
    changed = int(np.count_nonzero(np.isfinite(delta) & (delta != 0)))
    removed = int(np.isfinite(source.z).sum()) - valid
    return dict(assessment=f"표고 변경 {changed:,}칸, 제외 {removed:,}칸. 기준과 단면을 검토하세요",
                preview="preview.png", crs=source.crs, width=source.width, height=source.height,
                dx=source.dx, dy=source.dy, edits=len(state.edits), datum=datum,
                valid_cells=valid, changed_cells=changed, removed_cells=removed,
                min_difference_m=float(np.nanmin(delta)), max_difference_m=float(np.nanmax(delta)),
                sign="edited - source", samples=len(section.distance) if section else 0)
