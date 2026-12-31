"""계산된 도로 단면을 1:1 DXF와 휴대폰용 검토 그림으로 출력한다."""
from functools import lru_cache
from math import ceil, floor, sqrt
from pathlib import Path

import ezdxf
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from .cad_preview import _korean_font
from . import ground_quality
from .config import InputError


_FACE = {"single": "", "before": "직전", "after": "직후"}
_LINES = {
    "ground": ("현황 지반", "횡단_지반", 3, "#247755"),
    "stripped": ("제거 후 지반", "횡단_기존철거", 30, "#A35C1B"),
    "surface": ("계획 포장", "횡단_포장", 1, "#BB3448"),
    "design": ("토공선", "횡단_토공", 5, "#205DB3"),
}
_GUTTER = ("L형 측구", "횡단_측구", 3, "#0F8292")
_EXTRA = {
    "formation": ("노상 상단", "횡단_노상상단", 4, "#0F8292"),
    "bottom": ("노상 하단", "횡단_노상하단", 6, "#75489A"),
    "ripping": ("리핑암", "횡단_리핑암", 34, "#A35C1B"),
    "blasting": ("발파암", "횡단_발파암", 8, "#647585"),
    "step_path": ("층따기", "횡단_층따기", 200, "#B53282"),
}
_CHECK = "#D92B2B"
_INK, _MUTED, _GRID = "#12334A", "#516A7A", "#D8E2E9"


def _profile(sections, key):
    """결측 양쪽의 표고를 이어서 없는 구간을 만들지 않는다."""
    run = []
    for row in sections:
        z = row[key]
        if z is None:
            if run:
                yield run
                run = []
        else:
            point = row["station_m"], z
            if not run or run[-1] != point:
                run.append(point)
    if run:
        yield run


def _missing(row):
    return bool(row["issue"]) or row["cut_m2"] is None or row["fill_m2"] is None


def _label(row):
    text = f'{row["station_label"]} {_FACE[row["face"]]}'.strip()
    if row.get("warnings"):
        return text + "  (검토 필요)"
    if row.get("ground_note"):
        return text + "  (지반 확인)"
    return text + "  (지반 보완)" if row.get("feature_ids") else text


def _levels(row):
    ground = row["ground_z_m"]
    return ("지반 " + ("결측" if ground is None else f"{ground:.3f} m")
            + f'    계획 {row["design_z_m"]:.3f} m')


def _quantities(row):
    if _missing(row):
        return "미산정  " + row["issue"]
    return f'절토 {row["cut_m2"]:,.3f} ㎡    성토 {row["fill_m2"]:,.3f} ㎡'


def _bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _paths(row):
    for k in _LINES:
        yield k, row[k]
    for k in ("formation", "bottom", "step_path"):
        if row.get(k) and row[k] != row["design"]:
            yield k, row[k]
    yield from zip(("ripping", "blasting"), row.get("rock_lines", ()))
    for pair in row.get("cross_detail", {}).get("gutters", ()):
        yield "gutter", pair


def _cross_bounds(row):
    return _bounds(p for _, path in _paths(row) for p in path)


def _drawing(sections, warning=""):
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.styles.add("KPG_KR", font="malgun.ttf")
    for layer, color in (("종단_계획", 1), ("종단_지반", 3), ("기준선", 8), ("주기", 7), ("미산정", 30), ("지반_확인", 1)):
        doc.layers.add(layer, color=color)
    styles = _LINES | _EXTRA if "raw_m2" in sections[0] else _LINES
    if "cross_detail" in sections[0]:
        styles = dict(styles, gutter=_GUTTER)
    for _, layer, color, _ in styles.values():
        doc.layers.add(layer, color=color, lineweight=30)
    model = doc.modelspace()

    def line(layer, points):
        if len(points) == 1:
            model.add_point(points[0], dxfattribs={"layer": layer})
        elif points:
            model.add_lwpolyline(points, dxfattribs={"layer": layer})

    def note(x, y, text, size, layer="주기", limit=None):
        width = min(1., limit / (len(text)*size*1.35)) if limit else 1.
        model.add_text(" ".join(text.splitlines()), height=size,
                       dxfattribs={"layer": layer, "style": "KPG_KR", "insert": (x, y),
                                   "width": width})

    def axis(a, b):
        model.add_line(a, b, dxfattribs={"layer": "기준선"})

    # 종단 좌표는 실제 누가거리와 표고를 그대로 사용한다.
    x0, low, x1, high = _bounds((s["station_m"], s[key]) for s in sections
                                for key in ("design_z_m", "ground_z_m") if s[key] is not None)
    h = max(.2, (x1-x0)/190)
    for key, layer in (("ground_z_m", "종단_지반"), ("design_z_m", "종단_계획")):
        for path in _profile(sections, key):
            line(layer, path)
    if warning:
        note(x0, high+9*h, warning, h)
    note(x0, high+6*h, "KPG   |   종단면   ·   누가거리 / 표고 (m)   ·   높이 배율 1", h*1.4)
    note(x0, high+3*h, "입력 단면 중심을 직선으로 연결   /   지반 결측은 연결하지 않음", h)
    base = floor(low) - 3*h
    axis((x0, base), (x1 if x1>x0 else x0+h, base))
    note(x0, base-5*h, f"기준고 {base:.3f} m", h)
    last = None
    for s in sections:
        x = s["station_m"]
        if last is None or x-last >= 14*h:
            axis((x, base), (x, base-h))
            note(x, base-2.5*h, f"{x:.3f}", h)
            last = x
        if s["ground_z_m"] is None:
            model.add_circle((x, s["design_z_m"]), h/2, dxfattribs={"layer": "미산정"})

    # 횡단은 평행이동만 한다. 각 도곽의 가운데 세로선은 횡거리 0, 하단선은 표시 기준고다.
    bounds = [_cross_bounds(s) for s in sections]
    half = max(6., max(max(abs(b[0]), abs(b[2])) for b in bounds))
    t = half/32
    step = 2*half + 15*t
    columns = min(len(sections), max(1, ceil(sqrt(len(sections)*.55)), ceil((x1-x0)/step)))
    ceiling = base - 11*h
    for i, (s, (_, bottom, _, top)) in enumerate(zip(sections, bounds)):
        if i % columns == 0:
            if i:
                ceiling = baseline - 10*t
            height = max(b[3]-floor(b[1]) for b in bounds[i:i+columns])
            baseline = ceiling-height-13*t
        left = x0 + (i % columns)*step
        center = left + half
        datum = round(floor(bottom) - 2*t, 3)
        axis((left, baseline), (left+2*half, baseline))
        axis((center, baseline), (center, ceiling-9*t))
        note(left, ceiling-2*t, f'{_label(s)}    |    누가거리 {s["station_m"]:.3f} m',
             1.3*t, limit=2*half)
        note(left, ceiling-5*t, _levels(s), t)
        flag = "    " + s["ground_note"] if s.get("ground_note") else ""
        note(left, ceiling-8*t, _quantities(s) + flag, t, "미산정" if _missing(s) else "지반_확인" if s.get("ground_note") else "주기", limit=2*half)
        note(left, baseline-3*t, f"기준고 {datum:.3f} m    |    횡거리 우측 (+)    |    높이 배율 1", t)
        note(center, baseline-1.4*t, "0", t*.8)
        for key, path in _paths(s):
            line(styles[key][1], [(center+x, baseline+z-datum) for x, z in path])
        for path in ground_quality.spans(s):
            model.add_lwpolyline([(center+x, baseline+z-datum) for x, z in path],
                                 dxfattribs={"layer": "지반_확인", "const_width": .25*t})
    width = max(step*columns, x1-x0+12*h, 60*h)
    ymin, ymax = baseline-6*t, high+10*h
    doc.set_modelspace_vport(height=max(ymax-ymin, width*.8)*1.1, center=(x0+width/2, (ymin+ymax)/2))
    return doc


def _samples(sections):
    # 장애 구간과 전후 경계를 우선하고 남은 자리는 멀리 떨어진 단면으로 채운다.
    selected = set()
    missing = next((i for i, s in enumerate(sections) if _missing(s) or s.get("warnings")), None)
    if missing is None:
        missing = max((i for i, s in enumerate(sections) if s.get("ground_note")), default=None,
                      key=lambda i: sections[i]["interpolated_m"] + sections[i]["rough_m"])
    if missing is not None:
        selected.add(missing)
    for i, s in enumerate(sections[:-1]):
        if s["face"] == "before" and sections[i+1]["face"] == "after":
            selected.update((i, i+1))
            break
    for i, s in enumerate(sections):
        if len(selected) < 4 and s.get("feature_ids"):
            selected.add(i)
            break
    while len(selected) < min(4, len(sections)):
        index = max(range(len(sections)), key=lambda i: min((abs(i-j) for j in selected), default=0))
        selected.add(index)
    return sorted(selected)


def _preview(sections):
    face = _korean_font()
    if not face:
        raise InputError("도로 검토 그림에 맑은 고딕 또는 Noto Sans CJK KR 글꼴이 필요합니다")
    samples = _samples(sections)
    height = 813 + len(samples)*396
    image = Image.new("RGB", (1200, height), "#EDF3F6")
    d = ImageDraw.Draw(image)

    @lru_cache(maxsize=32)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1])

    def label(x, y, value, size=28, color=_INK, anchor="lm", width=1080, bold=False):
        text = " ".join(value.splitlines())
        f = font(size)
        if f.getlength(text) > width:
            text = text[:int(width/size*2)]
            while text and f.getlength(text+"…") > width:
                text = text[:-1]
            text += "…"
        d.text((x, y), text, fill=color, font=f, anchor=anchor, stroke_width=int(bold))

    def chart(y, span, bounds, paths, profile=False, marks=()):
        x0, z0, x1, z1 = bounds
        if x1 == x0:
            x0, x1 = x0-1, x1+1
        pad = max(.12, (z1-z0)*.12)
        z0, z1 = z0-pad, z1+pad
        sx, sy = 970/(x1-x0), span/(z1-z0)
        def point(p):
            return 158 + (p[0]-x0)*sx, y + (z1-p[1])*sy
        for k in range(3):
            v = y+k*span/2
            d.line((158, v, 1128, v), _GRID, 2)
            label(143, v, f"{z1-(z1-z0)*k/2:.2f}", 23, _MUTED, "rm", 110)
        for k in range(5):
            x = 158+970*k/4
            d.line((x, y, x, y+span), _GRID, 1)
            val = x0+(x1-x0)*k/4
            label(x, y+span+27, f"{val:.2f}", 23, _MUTED, "mm", 145)
        if not profile and x0 < 0 < x1:
            x = point((0, 0))[0]
            d.line((x, y, x, y+span), "#8AA3B0", 2)
        for key, path in paths:
            color = _GUTTER[-1] if key == "gutter" else (_LINES if key in _LINES else _EXTRA)[key][-1]
            coords = [point(p) for p in path]
            if len(coords) >= 2:
                d.line(coords, color, 5 if key != "stripped" else 3, joint="curve")
            if len(coords) < 25:
                for x, z in coords:
                    d.ellipse((x-5, z-5, x+5, z+5), color)
        for path in marks:
            d.line([point(p) for p in path], _CHECK, 13, joint="curve")
        return sy/sx

    d.rectangle((0, 0, 1200, 152), _INK)
    label(48, 46, "KPG    /    도로 설계    ·    검토용", 28, "#A3DFDB")
    label(48, 103, "종단과 횡단", 48, "white", bold=True)
    missing = sum(_missing(s) for s in sections)
    state = f"미산정 {missing:,}단면"
    if flagged := sum(bool(s.get("ground_note")) for s in sections):
        state += f"  ·  지반 확인 {flagged:,}단면"
    if "raw_m2" in sections[0]:
        state = f"시산 · 확인 {sum(bool(r['warnings']) for r in sections)}단면"
    label(1150, 103, f"전체 {len(sections):,}단면    /    {state}", 31, "white", "rm", 650)
    for x, (text, _, _, color) in zip((53, 323, 643, 925), _LINES.values()):
        d.line((x, 202, x+48, 202), color, 6)
        label(x+64, 202, text, 28)
    d.rounded_rectangle((30, 242, 1170, 646), 19, "white")
    label(64, 290, "종단   |   중심 표고 (m)", 33, bold=True)
    profile = [(key, p) for slot, key in (("ground_z_m", "ground"), ("design_z_m", "surface"))
               for p in _profile(sections, slot)]
    scale = chart(350, 213, _bounds(p for _, path in profile for p in path), profile, True)
    label(1132, 290, f"누가거리 (m)    ·    높이 배율 {scale:.3g}배", 26, _MUTED, "rm", 625)
    label(48, 699, f"횡단 표본 {len(samples)}곳    /    횡거리와 표고 (m)    ·    우측 (+)", 29, bold=True)
    for j, index in enumerate(samples):
        row = sections[index]
        y = 744 + 396*j
        d.rounded_rectangle((30, y, 1170, y+372), 19, "white")
        label(64, y+44, _label(row), 33, bold=True, width=530)
        label(1135, y+44, _quantities(row), 27, "#A33F19" if _missing(row) or row.get("ground_note") else _INK, "rm", 505)
        if row.get("ground_note"):
            label(64, y+94, row["ground_note"], 26, _CHECK, width=794)
        else:
            label(64, y+94, f'누가 {row["station_m"]:.3f} m    /    {_levels(row)}', 26, _MUTED, width=794)
        paths = [(k, p) for k, p in _paths(row) if k != "stripped" or p != row["ground"]]
        scale = chart(y+151, 158, _cross_bounds(row), paths, marks=ground_quality.spans(row))
        label(1135, y+94, f"높이 배율 {scale:.3g}배", 25, _MUTED, "rm", 248)
    if "raw_m2" in sections[0]:
        for j, (text, _, _, color) in enumerate(_EXTRA.values()):
            x = 53 + j*228
            d.line((x, height-48, x+42, height-48), color, 5)
            label(x+54, height-48, text, 24)
        return image
    label(48, height-48, "종단은 단면 중심을 직선으로 연결합니다. 지반 결측 구간은 비워 두었습니다.", 25, _MUTED)
    return image


def draw(folder: Path, sections: list[dict], warning="") -> None:
    """기존 파일을 보존하고 두 파일이 모두 작성될 때만 결과를 남긴다."""
    if not sections:
        raise InputError("도로 도면에 표시할 단면이 없습니다")
    folder.mkdir(parents=True, exist_ok=True)
    dxf, png = folder/"road.dxf", folder/"road.png"
    created = []
    try:
        with dxf.open("x", encoding="utf-8") as stream:
            created.append(dxf)
            _drawing(sections, warning).write(stream)
        info = PngImagePlugin.PngInfo()
        info.add_itxt("Title", "도로 종단과 횡단 표본 검토")
        with png.open("xb") as stream:
            created.append(png)
            _preview(sections).save(stream, "PNG", pnginfo=info)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
