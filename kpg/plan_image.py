"""현황 중첩과 간섭 후보를 현장에서 읽기 위한 PNG. 인쇄 축척에는 사용하지 않는다."""
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont
from shapely import box

from .cad_preview import _korean_font


def bounds(data):
    pts = [p for seg in data.plan["segments"] for path in seg.values() for p in path]
    for st in data.plan["stations"]:
        pts.extend((st["left_edge"], st["right_edge"]))
    x, y = zip(*pts)
    return min(x), min(y), max(x), max(y)


def render(path, base, spec, review, layers):
    ink, muted, teal, edge, axis, warn = "#182e42", "#52687a", "#057970", "#007c78", "#2759ce", "#bd391d"
    src = _korean_font()

    @lru_cache(maxsize=12)
    def face(size):
        return ImageFont.truetype(src[0], size, index=src[1]) if src else ImageFont.load_default(size)

    img = Image.new("RGB", (1960, 1250), "#f1f5f7")
    d = ImageDraw.Draw(img)

    def text(x, y, value, size=26, color=ink, anchor="lm", bold=False):
        d.text((x,y), value, font=face(size), fill=color, anchor=anchor, stroke_width=int(bold))

    data = review.layout
    objects = {h["handle"] for h in review.conflicts}
    d.rectangle((0,0,1960,162), ink)
    text(56, 42, "KPG    /    현황도 위 도로 계획     ·     검토용" if src else "KPG   /   PLAN REVIEW", 25, "#68e1cc", bold=True)
    text(56, 107, spec["name"][:26] if src else "Road plan", 44, "white", bold=True)
    text(1900, 57, f'간섭 후보   {len(objects)}개 객체    /    {len(review.conflicts)}건' if src
         else f'{len(objects)} objects   /   {len(review.conflicts)} checks', 34, "#ffbc91", "rm", True)
    text(1900, 112, f'측점 {len(data.rows)}개    ·    별도 확인 {len(review.issues)}건    ·    단위 m' if src
         else f'{len(data.rows)} stations   /   {len(review.issues)} notes   /   m', 26, "#dce9f3", "rm")
    xmin, ymin, xmax, ymax = bounds(data)
    scale = min(1550/max(.001, xmax-xmin), 596/max(.001, ymax-ymin))
    x0, y0 = (xmin+xmax)/2, (ymin+ymax)/2
    canvas = Image.new("RGB", (1840, 800), "#ffffff")
    pen = ImageDraw.Draw(canvas)
    clip = box(x0-920/scale, y0-400/scale, x0+920/scale, y0+400/scale)

    def xy(p):
        return round(920+(p[0]-x0)*scale), round(400-(p[1]-y0)*scale)

    for f in base.features:
        if not clip.intersects(f.shape):
            continue
        coords = [xy(p) for p in f.shape.coords]
        role = spec["roles"].get(f.layer)
        if f.label and src:
            pen.text(coords[0], f.label[:22], anchor="ls", font=face(19), fill=muted)
        elif len(coords) > 1:
            if f.closed and role == "building":
                pen.polygon(coords, fill="#ffe9db" if f.handle in objects else "#e0e7ed")
            shade = {"building": "#8395a6", "parcel": "#ad8b56", "wall": "#586474"}.get(role, "#cdd6dc")
            pen.line(coords, fill=shade, width=3 if role else 2)
        else:
            pen.point(coords[0], fill=ink)
    for seg in data.plan["segments"]:
        if not seg["axis"]:
            continue
        if seg["left_edge"] and seg["right_edge"]:
            pen.polygon([xy(p) for p in [*seg["left_edge"], *reversed(seg["right_edge"])]], fill="#ccf1ed")
    for st in data.plan["stations"]:
        pen.line([xy(st[side+"_toe"] or st[side+"_edge"]) for side in ("left", "right")], "#81a3b4", 2)
    for seg in data.plan["segments"]:
        for key, pts in seg.items():
            if pts:
                pen.line([xy(p) for p in pts], axis if key == "axis" else edge if key.endswith("edge") else "#943dbb",
                         3 if key == "axis" else 5)
    for f in base.features:
        if f.handle in objects:
            pts = list(map(xy, f.shape.coords))
            if len(pts) > 1:
                pen.line(pts, warn, width=5)
    from .terrain_span import outlines
    gaps = list(outlines(data.rows))
    for boundary in gaps:
        pen.line(list(map(xy, boundary)), "#bd1646", width=5)
    if gaps:
        x, y = xy(gaps[0][0])
        sx = min(max(175, x+115), 1650)
        sy = max(76, y-115)
        if y < 150:
            sy = y+115
        pen.line([(x,y),(sx,sy)], "#bd1646", width=3)
        pen.rounded_rectangle((sx-149,sy-31,sx+149,sy+31),radius=10,fill="#a10f3c")
        total = sum(r.get("terrain_span", {}).get("missing_m2") or 0. for r in data.rows)
        pen.text((sx,sy), f"지형 결측   {total:,.3f} ㎡" if src else f"Gap   {total:,.3f} m2",
                 font=face(23), fill="white", anchor="mm")
    last = None
    for row, st in zip(data.rows, data.plan["stations"], strict=True):
        x, y = xy(st["center"])
        pen.ellipse((x-5,y-5,x+5,y+5), axis)
        if last is None or (last[0]-x)**2+(last[1]-y)**2 > 88**2:
            pen.text((x,y-18), f'{row["station_m"]:.3f}'.rstrip("0").rstrip("."), font=face(21), fill=axis,
                     anchor="mm", stroke_width=2, stroke_fill="white")
            last = x, y
    for item in review.conflicts:
        x, y = xy((item["e_m"], item["n_m"]))
        pen.ellipse((x-10,y-10,x+10,y+10), "#ffffff", warn, width=5)
    pen.polygon([(1785,24), (1772,65), (1785,56), (1798,65)], fill=ink)
    pen.text((1785,85), "N", font=face(21), fill=ink, anchor="mm")
    img.paste(canvas, (60,200))
    for i, (color, label, eng) in enumerate(((axis, "중심선", "Axis"), (edge, "포장 끝", "Pavement"),
            ("#943dbb", "사면 끝", "Slope"), (warn, "간섭 후보", "Check"), ("#ad8b56", "지적경계", "Parcel"))):
        x = 68+i*303
        d.line((x,1058,x+61,1058), fill=color, width=6)
        text(x+80,1056,label if src else eng,26)
    text(1890,1056,"도북 기준   ·   축척 없음" if src else "NTS",24,muted,"rm")
    d.line((60,1110,1900,1110),fill="#c6d2d8",width=2)
    text(65, 1150, f'간섭 후보는 선택한 레이어의 평면 교차 검토 결과입니다. 위치는 conflicts.csv와 합성 도면의 {layers["CHECK"]} 레이어에서 확인하세요.'
         if src else "XY checks on selected layers only. See conflicts.csv and combined.dxf.", 25, muted)
    note = f'기존 도로 설계판 {data.revision[:24]}' if "road" in spec else (
        f'진행 방향 기준   좌측 {data.rows[0]["left_width_m"]:g} m   /   우측 {data.rows[0]["right_width_m"]:g} m')
    if data.cut_m3 is not None and data.fill_m3 is not None:
        note += f'       절토 {data.cut_m3:,.3f} ㎥    ·    성토 {data.fill_m3:,.3f} ㎥'
    else:
        note += "       토량 미산정"
    text(65, 1201, note if src else "Pavement in teal. Slopes require a road profile and terrain.", 25, teal)
    img.save(path)
