"""평면 측선과 최대변별 필요 폭의 실제 결측을 한 장으로 대조한다."""
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont
from .cad_preview import _korean_font


def render(path, project, result):
    face = _korean_font()
    def tr(ko, en):
        return ko if face else en

    @lru_cache(maxsize=24)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1]) if face else ImageFont.load_default(size=size)

    ink, hint, teal, red, amber = "#12314B", "#4B657B", "#008876", "#D14335", "#AA5900"
    items = list(dict.fromkeys(r["work_item"] for r in result["summary"]))
    stations, edges = project["stations"][:24], project["max_edges_m"][:4]
    width = max(1420, 310+len(items)*235)
    cell = (width-300)//len(items)
    block = 215+60*len(stations)
    image = Image.new("RGB", (width, 735+len(edges)*block), "#EBF1F6")
    d = ImageDraw.Draw(image)

    def text(x, y, value, size=31, color=ink, align="lm", limit=1150, bold=False):
        value = str(value)
        if not face and not value.isascii():
            value = value.encode("ascii", "replace").decode()
        if font(size).getlength(value) > limit:
            size = max(20, int(size*limit/font(size).getlength(value)))
        if font(size).getlength(value) > limit:
            while value and font(size).getlength(value+"...") > limit:
                value = value[:-1]
            value += "..."
        d.text((x, y), value, font=font(size), fill=color, anchor=align, stroke_width=int(bold))

    d.rectangle((0, 0, width, 486), ink)
    text(50, 48, tr("KPG    /    측선별 지형 피복", "KPG   /   SECTION COVERAGE"), 32, "#74E0D0", bold=True)
    text(width-50, 48, tr(project["alignment_id"], "Survey line"), 33, "white", "rm", width-670)
    text(50, 109, tr("필요 폭과 지형 결측", "Required widths and gaps"), 46, "white", bold=True)
    text(width-50, 109, tr(f"지형 {result['point_count']:,}점    /    최대 경사 {project['max_slope_deg']}도",
                           f"{result['point_count']:,} points / {project['max_slope_deg']} deg"), 30, "#D1E0EF", "rm", width-765)
    lookup = {(r["max_edge_m"], r["station_id"], r["work_item"]): r for r in result["rows"]}

    def xy(s, offset):
        return s["e_m"]+offset*s["right_e"], s["n_m"]+offset*s["right_n"]

    lines, coords = [], []
    for s in stations:
        coords.append(xy(s, 0))
        local = [lookup[edges[0], s["station_id"], item] for item in items if (edges[0], s["station_id"], item) in lookup]
        longest = max(local, key=lambda r: r["required_m"] or 0)
        lines.append(longest)
        if longest["required_m"]:
            coords.extend(xy(s, longest[k]) for k in ("left_m", "right_m"))
    ex, ny = zip(*coords)
    scale = min((width-240)/max(.001, max(ex)-min(ex)), 222/max(.001, max(ny)-min(ny)))

    def pt(s, x):
        a, b = xy(s, x)
        return width/2+(a-(min(ex)+max(ex))/2)*scale, 286-(b-(min(ny)+max(ny))/2)*scale

    if len(stations) > 1:
        d.line([pt(s, 0) for s in stations], "#89B4CC", 3)
    for i, (s, r) in enumerate(zip(stations, lines)):
        x, y = pt(s, 0)
        if r["required_m"]:
            d.line([pt(s, r["left_m"]), pt(s, r["right_m"])], "#59D7BC", 6)
            for a, b in r["gaps"]:
                d.line([pt(s, a), pt(s, b)], "#FF765C", 8)
        d.ellipse((x-6, y-6, x+6, y+6), "white" if r["center_z_m"] is not None else "#FF765C")
        if i in (0, len(stations)-1):
            text(x, y-28, f"{s['station_m']:g} m", 26, "white", "mm", 183)
    text(48, 447, tr(f"평면   /   북쪽 위   ·   최대변 {edges[0]} m에서 측점별 가장 넓은 요청 폭",
                     f"North up / widest requested section per station, edge {edges[0]} m"), 27, "#CCE8F3", limit=width-365)
    text(width-46, 447, tr("붉은 선은 결측", "Red = gap"), 27, "#FFAD99", "rm")
    text(48, 533, tr("막대   유효 폭 / 결측 폭", "Bar: covered / gap"), 30, ink, bold=True)
    for i, (label, color) in enumerate(zip(tr(("피복", "확인", "보류", "비대상"), ("OK", "Review", "Hold", "N/A")),
                                              (teal, amber, red, hint))):
        x = width-742+i*182
        d.rounded_rectangle((x, 522, x+22, 544), 4, color)
        text(x+33, 533, label, 28, color)
    for j, edge in enumerate(edges):
        y = 578+block*j
        d.rounded_rectangle((28, y, width-28, y+block-22), 18, "white")
        text(53, y+49, tr(f"최대변 {edge:g} m", f"Edge {edge:g} m"), 35, ink, limit=420, bold=True)
        text(width-52, y+49, tr("피복 수 / 대상 수     ·     숫자는 피복률(%)     ·     막대는 각 필요 폭 기준",
                               "Covered / applicable     ·     Percent of required width"), 27, hint, "rm", width-545)
        text(54, y+121, tr("측점 (m)", "Station (m)"), 29, hint)
        for col, r in enumerate(v for v in result["summary"] if v["max_edge_m"] == edge):
            x = 265+cell*(col+.5)
            text(x, y+107, tr(r["work_item"], "Center" if not col else f"Width {col}"), 29, ink, "mm", cell-25, True)
            text(x, y+148, f"{r['covered']} / {r['total']}", 32, teal, "mm", cell-25, True)
        for i, s in enumerate(stations):
            middle = y+210+60*i
            d.line((50, middle-31, width-50, middle-31), "#D7E2E9", 2)
            text(57, middle, f"{s['station_m']:g}", 30, ink, limit=184)
            for col, item in enumerate(items):
                row = lookup.get((edge, s["station_id"], item))
                x = 265+cell*col
                if not row or row["required_m"] is None:
                    text(x+cell/2, middle, tr("비대상", "N/A") if not row else tr("폭 미확인", "No width"),
                         26, hint if not row else red, "mm")
                    continue
                w = cell-126
                d.rectangle((x+8, middle-10, x+8+w, middle+10), teal)
                for a, b in row["gaps"]:
                    k = w/row["required_m"] if row["required_m"] else 0
                    lo = x+8+(a-row["left_m"])*k
                    hi = x+8+(b-row["left_m"])*k if k else x+8+w
                    d.rectangle((lo, middle-10, max(lo+2, hi), middle+10), red)
                status = {"covered": teal, "review": amber, "hold": red}[row["status"]]
                rate = row["rate_pct"]
                value = "100" if row["covered"] else "<100" if rate >= 99.95 else f"{rate:.1f}"
                text(x+cell-16, middle, value, 28, status, "rm", 96, True)
    y = image.height-100
    text(48, y, tr("숫자 색은 검토 상태입니다. 100%라도 표고 기준, 독립점과 단차를 확인하세요.",
                   "Text color shows review status. Full coverage does not certify accuracy."), 29, ink, limit=width-96)
    text(48, y+55, tr(f"표시 {len(stations)}/{len(project['stations'])}측점, {len(edges)}/{len(project['max_edges_m'])}조건. 전체 결측 범위는 survey.csv에서 확인하세요.",
                      "See survey.csv for all stations and missing offsets."), 26, hint, limit=width-96)
    image.save(path)
