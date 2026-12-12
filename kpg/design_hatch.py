"""ZWCAD 연관 해칭 시험용 합성 단면. 설계 자료나 현장 수량을 사용하지 않는다."""
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment
from ezdxf.math import area
from ezdxf.render.hatching import hatch_entity
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from .cad_preview import _korean_font
from .config import InputError


# 횡거리와 표고(m). 지반은 좌우 101~99 m, 토공고는 전 폭 100 m.
# 닫힘은 마지막 점을 중복하지 않고 LWPOLYLINE과 해칭 경로 양쪽에 기록한다.
_LIMITS = {
    "절토": [(-2, 100), (0, 100), (-2, 101)],
    "성토": [(0, 100), (2, 99), (2, 100)],
}
_COLORS = {"절토": "#bb481d", "성토": "#1468af"}
_ANGLES = {"절토": 0, "성토": 90}  # ANSI31 자체의 45도에 더하는 회전각


def _drawing():
    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.set_modelspace_vport(height=4.4, center=(0, 100))
    model = doc.modelspace()
    for name, points in _LIMITS.items():
        color = 30 if name == "절토" else 150
        edge, fill = name + "_경계", name + "_해칭"
        doc.layers.add(edge, color=color, lineweight=50)
        doc.layers.add(fill, color=color, lineweight=18)
        boundary = model.add_lwpolyline(points, close=True, dxfattribs={"layer": edge})
        hatch = model.add_hatch(dxfattribs={"layer": fill})
        hatch.set_pattern_fill("ANSI31", color=256, angle=_ANGLES[name], scale=0.022)
        path = hatch.paths.add_polyline_path(points, is_closed=True)
        hatch.associate(path, [boundary])

    doc.layers.add("시험_안내", color=7)
    doc.styles.add("KPG_KR", font="malgun.ttf")
    for position, height, text in (
        ((0, 101.52), .15, "KPG   |   ZWCAD 연관 해칭 시험"),
        ((0, 101.22), .10, "합성 횡단면   /   현장 사용 금지"),
        ((-1.25, 99.70), .10, f"절토  {area(_LIMITS['절토']):.2f} ㎡"),
        ((1.25, 100.30), .10, f"성토  {area(_LIMITS['성토']):.2f} ㎡"),
        ((0, 98.75), .08, "폭 4 m   /   토공고 100 m   /   면적은 편집 전 값"),
        ((0, 98.52), .08, "경계 꼭짓점을 옮긴 뒤 해칭을 확인하고 저장, 재열기, 출력"),
    ):
        model.add_text(text, height=height, dxfattribs={
            "style": "KPG_KR", "layer": "시험_안내",
        }).set_placement(position, align=TextEntityAlignment.MIDDLE_CENTER)
    return doc


def _checked_pairs(doc):
    """일반 DXF 감사 외에 이 합성 원본의 경로와 양방향 참조를 검사한다."""
    audit = doc.audit()
    if audit.has_errors or audit.has_fixes:
        raise InputError("합성 DXF 재개방 감사에서 오류 또는 자동 수정이 발견되었습니다")
    model = doc.modelspace()
    edges = model.query("LWPOLYLINE")
    fills = model.query("HATCH")
    if len(edges) != 2 or len(fills) != 2:
        raise InputError("절토와 성토에 각각 닫힌 경계와 해칭이 필요합니다")
    pairs = {}
    for name, points in _LIMITS.items():
        edge = next((e for e in edges if e.dxf.layer == name + "_경계"), None)
        fill = next((h for h in fills if h.dxf.layer == name + "_해칭"), None)
        if (edge is None or fill is None or not edge.closed or not fill.dxf.associative
                or len(fill.paths) != 1 or fill.dxf.owner != edge.dxf.owner
                or fill.dxf.pattern_name != "ANSI31" or fill.dxf.solid_fill
                or fill.dxf.pattern_angle != _ANGLES[name]):
            raise InputError(f"{name} 경계 또는 연관 해칭 설정이 올바르지 않습니다")
        path = fill.paths[0]
        if (path.source_boundary_objects != [edge.dxf.handle]
                or edge.get_reactors() != [fill.dxf.handle]):
            raise InputError(f"{name} 해칭과 경계의 양방향 참조가 일치하지 않습니다")
        if (not isinstance(path, ezdxf.entities.PolylinePath) or not path.is_closed or edge.has_arc
                or path.vertices != edge.get_points("xyb") or edge.get_points("xy") != points):
            raise InputError(f"{name} 경계와 해칭 경로가 합성 원본과 일치하지 않습니다")
        pairs[name] = edge, fill
    return pairs


def _preview(pairs):
    """재개방한 DXF의 경계와 빗금을 동일 축척으로 옮긴 확인용 그림."""
    face = _korean_font()
    if not face:
        raise InputError("해칭 그림에 맑은 고딕 또는 Noto Sans CJK KR 글꼴이 필요합니다")
    image = Image.new("RGB", (1200, 1320), "#ffffff")
    d = ImageDraw.Draw(image)
    ink, muted, grid = "#12334a", "#455f72", "#d7e1e7"

    def label(x, y, value, size, color=ink, anchor="lm", weight=0):
        font = ImageFont.truetype(face[0], size, index=face[1])
        d.text((x, y), value, font=font, fill=color, anchor=anchor, stroke_width=weight)

    # 빗금과 경계는 두 배로 그려 기울어진 선의 계단 현상을 줄인다.
    def project(point):
        return (1200 + 480 * point[0], 1140 - 480 * (point[1] - 100))

    d.rectangle((0, 0, 1199, 198), ink)
    label(65, 51, "KPG    /    ZWCAD    /    DXF  R2010", 30, "#a9dfdf")
    label(1135, 51, "합성 예제   ·   현장 사용 금지", 30, "#ffffff", "rm")
    label(65, 126, "절토와 성토 경계의 연관 해칭", 58, "#ffffff", weight=1)
    label(65, 251, "횡단 폭 4 m    /    토공고 100 m", 36, weight=1)
    label(1135, 251, "가로·세로 동일 축척", 32, muted, "rm")
    for x in range(120, 1081, 120):
        d.line((x, 330, x, 810), grid, 2)
    for y in range(330, 811, 120):
        d.line((120, y, 1080, y), grid, 2)
    overlay = Image.new("RGBA", (2400, 2640))
    lines = ImageDraw.Draw(overlay)
    for name, (edge, fill) in pairs.items():
        points = edge.get_points("xy")
        polygon = [project(p) for p in points]
        color = _COLORS[name]
        lines.polygon(polygon, fill="#fff1e9" if name == "절토" else "#eaf5ff")
        for start, end in hatch_entity(fill, jiggle_origin=False):
            lines.line((project(start), project(end)), color, 6)
        lines.line(polygon + polygon[:1], color, 14)
        for x, y in polygon:
            lines.ellipse((x-20, y-20, x+20, y+20), "white", color, 10)
        x, y = (350, 686) if name == "절토" else (850, 452)
        d.rectangle((x-163, y-40, x+163, y+40), "white")
        label(x, y, f"{name}   {area(points):.2f} ㎡", 48, color, "mm", 1)
    overlay = overlay.resize(image.size, Image.Resampling.LANCZOS)
    image.paste(overlay, mask=overlay)
    d.ellipse((588, 558, 612, 582), ink)
    for x, text in ((120, "-2 m"), (600, "0 m"), (1080, "+2 m")):
        label(x, 856, text, 34, muted, "mm")
    label(600, 927, "지반은 왼쪽 101 m에서 오른쪽 99 m까지 낮아집니다.", 34, ink, "mm")
    d.rectangle((0, 993, 1199, 1319), "#eff5f7")
    label(65, 1053, "ZWCAD에서 확인할 순서", 40, ink, weight=1)
    label(65, 1127, "1   절토와 성토의 경계 꼭짓점을 각각 옮겨 보세요.", 36)
    label(65, 1190, "2   빗금이 따라오면 저장한 뒤 다시 열고 출력하세요.", 36)
    label(65, 1260, "표기 면적은 편집 전 값이며 자동으로 바뀌지 않습니다.", 32, muted)
    return image


def build_sample(folder: Path) -> None:
    """새 시험 도면과 그림을 만든다. 기존 파일에는 덮어쓰지 않는다."""
    folder.mkdir(parents=True, exist_ok=True)
    dxf, png = folder / "hatch_sample.dxf", folder / "hatch_sample.png"
    created = []
    try:
        with dxf.open("x", encoding="utf-8") as stream:
            created.append(dxf)
            _drawing().write(stream)
        pairs = _checked_pairs(ezdxf.readfile(dxf))
        image = _preview(pairs)
        info = PngImagePlugin.PngInfo()
        info.add_text("Source", dxf.name)
        info.add_itxt("Title", "연관 해칭 시험용 합성 횡단면 · 현장 사용 금지")
        with png.open("xb") as stream:
            created.append(png)
            image.save(stream, "PNG", pnginfo=info)
    except BaseException:
        for path in created:
            path.unlink(missing_ok=True)
        raise
