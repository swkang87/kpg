"""선택한 DXF 단면 하나의 실제 형상, 세 면적과 표기 대입 시산을 보여 준다."""
from functools import lru_cache
import math
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

from .cad_preview import _korean_font
from .config import InputError


_NAVY, _INK, _GRAY = "#0B2844", "#102E49", "#48627A"
_AQUA, _ICE, _AMBER = "#61E5DB", "#BDD9EB", "#FFCB78"


def _number(value, *, signed=False, digits=None):
    if value is None:
        return "-"
    if digits is None:
        text = f"{value:,.6f}".rstrip("0").rstrip(".")
        if (value and text in ("0", "-0")) or len(text) > 15:
            text = f"{value:.6g}"
    else:
        text = f"{value:,.{digits}f}"
    return ("+" if signed and value > 0 else "") + text


def _plot(rings, sx, sy):
    """도면의 비등방 축척을 먼저 풀고 같은 배율로 그린다. 해치 구멍과 섬은 홀짝 규칙을 쓴다."""
    w, h = 1092, 408
    if not rings or any(len(r) < 3 for r in rings):
        raise InputError("검수 그림을 그릴 단면 경계가 없습니다.")
    left = min(x for r in rings for x, _ in r)
    top = max(y for r in rings for _, y in r)
    width = (max(x for r in rings for x, _ in r) - left) * sx
    height = (top - min(y for r in rings for _, y in r)) * sy
    if not (0 < width < math.inf and 0 < height < math.inf):
        raise InputError("검수 그림의 단면 폭과 높이를 확인하세요.")
    scale = min((w - 84) / width, (h - 70) / height)
    x0, y0 = w - width * scale, h - height * scale
    image = Image.new("RGB", (2*w, 2*h), "#102F4D")
    pen = ImageDraw.Draw(image)
    for x in range(w % 88, 2*w, 88):
        pen.line((x, 0, x, 2*h), "#214565", 2)
    for y in range(h % 88, 2*h, 88):
        pen.line((0, y, 2*w, y), "#214565", 2)
    mask = Image.new("1", image.size)
    edges = Image.new("1", image.size)
    for ring in rings:
        points = [(x0 + (x-left)*sx*scale*2, y0 + (top-y)*sy*scale*2) for x, y in ring]
        interior = Image.new("1", image.size)
        ImageDraw.Draw(interior).polygon(points, 1)
        mask = ImageChops.logical_xor(mask, interior)
        ImageDraw.Draw(edges).line(points + [points[0]], 1, width=8, joint="curve")
    image.paste("#137482", mask=mask)
    image.paste(_AQUA, mask=edges)
    return image.resize((w, h), Image.Resampling.LANCZOS), width, height


def render(path: Path, cad: dict) -> None:
    """입력값을 다시 계산하거나 보류를 해제하지 않는다. 없는 수치는 대시로 구분한다."""
    face = _korean_font()

    def tr(ko, en):
        return ko if face else en

    @lru_cache(maxsize=24)
    def font(size):
        if face:
            return ImageFont.truetype(face[0], size, index=face[1])
        return ImageFont.load_default(size=size)

    issues = cad.get("issues") or []
    impacts = cad.get("impacts") or []
    rows = impacts[:2]
    bottom = 1342 + 62*max(1, len(rows))
    image = Image.new("RGB", (1200, bottom+234), "#EDF3F8")
    draw = ImageDraw.Draw(image)

    def text(x, y, value, size=32, color=_INK, anchor="lm", width=1090, bold=False):
        value = " ".join(str(value).split())[:256]
        if not face:
            value = value.encode("ascii", "replace").decode()
        f = font(size)
        if f.getlength(value) > width:
            f = font(max(25, int(size*width/f.getlength(value))))
            if f.getlength(value) > width:
                while value and f.getlength(value+"...") > width:
                    value = value[:-1]
                value += "..."
        draw.text((x, y), value, font=f, fill=color, anchor=anchor, stroke_width=int(bold))

    draw.rectangle((0, 0, 1200, 727), _NAVY)
    text(54, 55, tr("KPG    /    납품 전 토적표·횡단 검수", "KPG    /    QUANTITY REVIEW"), 30, _AQUA, bold=True)
    status = (tr(f"보류 {len(issues)}건", f"{len(issues)} flags") if issues else
              tr("담당자 확인 필요", "Manual review"))
    text(1146, 55, status, 30, _AMBER, "rm", 410, True)
    work = cad.get("work_item") or "-"
    material = cad.get("material_class") or "-"
    kind = cad.get("face")
    if face:
        work = {"cut": "흙깎기", "fill": "흙쌓기"}.get(work, work)
        material = {"ripping": "리핑암"}.get(material, material)
        kind = {"single": "일반", "before": "직전", "after": "직후"}.get(kind, kind)
    station = _number(cad.get("station_m"))
    text(54, 139, tr(f"측점 {station} m   {kind or '-'}", f"Station {station} m   {kind or '-'}"),
         49, "white", width=650, bold=True)
    text(1146, 139, f"{work}  /  {material}", 36, "white", "rm", 421)
    sx, sy = cad.get("scale_x"), cad.get("scale_y")
    metric = sx is not None and sy is not None
    graph, w, h = _plot(cad["outlines"], sx if metric else 1, sy if metric else 1)
    image.paste(graph, (54, 204))
    tag = cad.get("boundary_handle") or "-"
    text(54, 668, tr(f"DXF 경계   {tag}", f"DXF boundary   {tag}"), 29, _ICE, width=410)
    extent = (tr(f"가로 {_number(w)} m   /   세로 {_number(h)} m", f"W {_number(w)} m   /   H {_number(h)} m")
              if metric else tr("축척 미확인 · 도면 좌표 표시", "Scale unknown / drawing units"))
    text(1146, 668, extent, 29, _ICE, "rm", 648)

    draw.rounded_rectangle((34, 758, 1166, 1054), 22, "white")
    text(70, 813, tr("단면적 대조  (m²)", "Section area  (m2)"), 37, bold=True)
    cell = cad.get("area_cell") or "-"
    text(1130, 813, tr(f"원표 위치   {cell}", f"Cell   {cell}"), 30, _GRAY, "rm", 590)
    draw.line((70, 859, 1130, 859), "#D7E3ED", 2)
    for x, title, key in [(236, tr("도형 계산", "Geometry"), "area_m2"),
                          (600, tr("도면 표기", "Drawing label"), "label_m2"),
                          (964, tr("토적표 기입", "Ledger"), "ledger_m2")]:
        text(x, 912, title, 32, _GRAY, "mm")
        value = cad.get(key)
        digits = cad.get("label_digits") if key == "label_m2" else None
        # 원문보다 정밀도를 줄여서 차이를 숨기지 않는다.
        if not (type(digits) is int and 0 <= digits <= 10 and value is not None and round(value, digits) == value):
            digits = None
        text(x, 987, _number(value, digits=digits), 46, "#006D74" if key == "area_m2" else _INK, "mm", 332, True)

    draw.rounded_rectangle((34, 1083, 1166, bottom), 22, "white")
    text(70, 1141, tr("도면 표기 대입 시산  (m³)", "Label substitution  (m3)"), 37, width=660, bold=True)
    delta = _number(cad.get("delta_m3"), signed=True)
    text(1130, 1141, tr("증감  ", "Delta  ")+delta, 39, "#AC4513", "rm", 393, True)
    text(70, 1204, tr("토적표 한 단면의 면적만 도면 표기로 바꿨을 때의 구간량입니다.",
                       "Only this section's ledger area is replaced with its drawing label."), 29, _GRAY)
    for x, title in zip((70, 612, 874, 1130), tr(("구간 (m)", "대입 전", "대입 후", "증감"),
                                                  ("Span (m)", "Before", "After", "Delta"))):
        text(x, 1270, title, 30, _GRAY, "lm" if x == 70 else "rm")
    draw.line((70, 1306, 1130, 1306), "#D7E3ED", 2)
    for i, row in enumerate(rows):
        y = 1353 + i*62
        span = _number(row.get("start_m"))+" ~ "+_number(row.get("end_m"))
        text(70, y, span, 32, width=309)
        for x, key in ((612, "before"), (874, "after"), (1130, "delta")):
            text(x, y, _number(row.get(key), signed=key == "delta"), 33, _INK, "rm", 221)
    if not rows:
        text(70, 1353, tr("표시할 구간 없음", "No interval details"), 30, _GRAY)
    note = (str(issues[0]) if issues else "표시된 범위만 검토했습니다. 담당자의 확인이 필요합니다.")
    text(54, bottom+55, tr(note, "Check all flags and details in the report. Manual review required."),
         33, "#994018" if issues else _INK, bold=True)
    text(54, bottom+121, tr("'-'는 미확인 또는 미산정 값입니다. 원표 공란은 설정에 따라 시산에서만 0으로 처리합니다.",
                            "Dash = unavailable. Blank ledger cells may count as zero in the estimate only."), 28, _GRAY)
    text(54, bottom+178, tr("첫 비교 도형   /   전체 구간과 검수 사유는 report.xlsx에서 확인하세요.",
                            "First boundary   /   Full details and all intervals in report.xlsx"), 28, _GRAY)
    with path.open("xb") as stream:
        image.save(stream, "PNG")
