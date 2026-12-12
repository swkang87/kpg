"""사무실 양식 도면: 종단면도(profile.dxf)와 횡단면도(section_sheets.dxf).

배치 수치는 실장이 준 완성 도면(2026-12)에서 읽었다. 횡단면도는 A3 1:100에 한 장 3단면(아래에서 위로), 중심 표시가
지반고(GH) 위치이고 기준선·눈금은 없다. 종단면도는 A1 1:600, 높이 2배, 아래에 측점·누가거리·지반고 표가 붙는다.
도곽과 표제는 그리지 않는다. 사무실 도곽 파일에 붙여 넣어 쓰도록 위치와 레이어(지반, 체인_text), 색만 맞춘다.
계획고·절토고·성토고 같은 설계 칸은 비워 둔다.

한글 레이어와 글자가 들어가므로 kpg.dxf(R12, ASCII 전용)가 아니라 ezdxf로 쓴다(R2007부터 DXF는 UTF-8이다).
"""
from dataclasses import dataclass
from math import ceil, floor

from .config import InputError, choice, layer_name, number, positive, string

VERSIONS = ("R2000", "R2004", "R2007", "R2010", "R2013", "R2018")
TEXT_STYLE = "KPG"
GROUND_COLOR, TEXT_COLOR, TABLE_COLOR, FRAME_COLOR, SHEET_COLOR = 8, 7, 2, 3, 9
ROWS = ("평면선형", "측점", "누가거리", "지반고", "계획고", "절토고", "성토고", "종단선형")      # 표의 아래에서 위로


@dataclass
class Style:
    version: str
    font: str
    ground_layer: str
    text_layer: str
    table_layer: str
    sheet_layer: str
    profile_scale: float
    exaggeration: float
    datum: float
    section_scale: float
    per_sheet: int


def drawing_style(cfg):
    """drawing 설정을 읽는다. 점군을 읽기 전에 불러 잘못된 값을 먼저 거른다."""
    group = cfg.section("drawing")
    per_sheet = group.get("sections_per_sheet", 3)
    if type(per_sheet) is not int or not 1 <= per_sheet <= 12:
        raise InputError(f"drawing.sections_per_sheet: 1~12의 정수가 필요합니다 (입력 {per_sheet!r})")
    datum = group.get("profile_datum_m")
    layers = [layer_name(group.get(key, default), f"drawing.{key}") for key, default in (
        ("ground_layer", "지반"), ("text_layer", "체인_text"), ("table_layer", "KPG_표"), ("sheet_layer", "KPG_도곽"))]
    if len({name.casefold() for name in layers}) != len(layers):
        raise InputError(f"drawing의 레이어 이름이 겹칩니다: {', '.join(layers)}")
    font = string(group.get("font", "gulim.ttc"), "drawing.font")
    if not font.isascii() or set('<>/\\":;?*|=`,') & set(font):
        raise InputError(f"drawing.font: 글꼴 파일 이름(예: gulim.ttc, romans.shx)이 필요합니다 (입력 {font!r})")
    return Style(choice(group.get("dxf_version", "R2010"), VERSIONS, "drawing.dxf_version"), font, *layers,
                 positive(group.get("profile_scale", 600), "drawing.profile_scale"),
                 positive(group.get("vertical_exaggeration", 2), "drawing.vertical_exaggeration"),
                 None if datum is None else float(number(datum, "drawing.profile_datum_m")),
                 positive(group.get("section_scale", 100), "drawing.section_scale"), per_sheet)


class Drawing:
    """ezdxf 도면 하나. 글자는 모두 스타일 KPG(설정한 글꼴)로 쓴다."""

    def __init__(self, style):
        try:
            import ezdxf
            from ezdxf.enums import TextEntityAlignment
        except ImportError as exc:
            raise InputError("종단면도·횡단면도 양식 DXF를 쓰려면 ezdxf가 필요합니다: pip install ezdxf") from exc
        self.align = TextEntityAlignment
        self.doc = ezdxf.new(style.version, setup=False)
        if style.version in ("R2000", "R2004"):          # R2004까지는 UTF-8이 아니라 코드페이지로 쓴다
            self.doc.encoding = "cp949"
        # 단위를 '없음'으로 둔다. m로 적어 두면 mm 단위로 설정된 사무실 도면에 붙여 넣을 때 CAD가 1000배로 늘린다.
        self.doc.header["$INSUNITS"] = 0
        self.doc.header["$MEASUREMENT"] = 1
        self.doc.styles.add(TEXT_STYLE, font=style.font)
        for name, color in ((style.ground_layer, GROUND_COLOR), (style.text_layer, TEXT_COLOR),
                            (style.table_layer, TABLE_COLOR), (style.sheet_layer, SHEET_COLOR)):
            self.doc.layers.add(name, color=color)
        self.doc.layers.get(style.sheet_layer).dxf.plot = 0        # 도곽 자리 표시는 출력하지 않는다
        self.space = self.doc.modelspace()

    def line(self, layer, color, x1, y1, x2, y2):
        self.space.add_line((x1, y1), (x2, y2), dxfattribs=dict(layer=layer, color=color))

    def polyline(self, layer, color, points, width=0.0, close=False):
        self.space.add_lwpolyline(points, close=close, dxfattribs=dict(layer=layer, color=color, const_width=width))

    def text(self, layer, x, y, height, value, align="LEFT", rotation=0, fit=None):
        """fit을 주면 글자를 x에서 x + fit까지의 폭에 맞춘다(글꼴마다 다른 글자 폭에 상관없이 칸 안에 들어간다)."""
        entity = self.space.add_text(value, height=height, rotation=rotation,
                                     dxfattribs=dict(layer=layer, color=TEXT_COLOR, style=TEXT_STYLE))
        if fit is None:
            entity.set_placement((x, y), align=self.align[align])
        else:
            entity.set_placement((x, y), (x + fit, y), align=self.align.FIT)

    def save(self, path):
        self.doc.saveas(path)


def label_step(exaggeration, f):
    """높이 눈금 글자의 간격(m). 도면에서 20 x f 이상 떨어지는 가장 작은 1·2·5 계열 값."""
    for power in range(-1, 4):
        for lead in (1, 2, 5):
            if lead * 10 ** power * exaggeration >= 20 * f - 1e-9:
                return lead * 10.0 ** power
    return 5000.0


def height_axis(low, high, exaggeration, f, datum=None):
    """종단면도 높이 축: (기준고, 맨 위 높이, 눈금 글자 간격). 높이는 m다.

    지반선 아래위로 글자 쓸 자리(도면에서 20 x f)를 두고 눈금 간격의 배수로 끊는다. 받은 도면(지반고 4.70~8.20 m,
    1:600, 높이 2배)이 기준고 -10 m, 맨 위 20 m, 눈금 10 m인 것과 같은 규칙이다. datum을 주면 기준고는 그 값이다.
    """
    step = label_step(exaggeration, f)
    room = 20 * f / exaggeration
    if datum is None:
        datum = floor((low - room) / step) * step
    return datum, datum + max(ceil((high + room - datum) / step - 1e-9), 1) * step, step


def station_cells(station, base):
    """종단면도 표의 측점 칸: 번호가 딱 떨어지면 'No 37', 아니면 나머지 거리 '+13.40'."""
    k = floor((station + 1e-6) / base)
    rest = station - k * base
    return f"No {k}" if abs(rest) < 0.0005 else f"+{rest:.2f}"


def draw_profile(path, style, start, end, base, stations, runs):
    """종단면도. 원점은 표 틀의 왼쪽 아래이고 가로 1 = 1 m, 세로는 exaggeration배다.

    stations는 횡단이 있는 측점 [(측점 거리, 지반고 또는 None)], runs는 이어 그릴 지반선 [[(측점 거리, 지반고), ...], ...]이다.
    """
    f, v = style.profile_scale / 600, style.exaggeration
    heights = [z for line in runs for _, z in line] + [z for _, z in stations if z is not None]
    datum, top, step = height_axis(min(heights), max(heights), v, f, style.datum)
    if datum >= min(heights):
        raise InputError(f"drawing.profile_datum_m {datum:g} m가 가장 낮은 지반고 {min(heights):.2f} m보다 낮지 않습니다")
    x0, row, base_y = 39 * f, 9 * f, 78 * f
    right = x0 + (end - start) + 6 * f

    def x(station):
        return x0 + station - start

    def y(z):
        return base_y + v * (z - datum)
    sheet = Drawing(style)
    ground, text, table = style.ground_layer, style.text_layer, style.table_layer
    # 표: 굵은 틀, 머리 칸막이, 행 사이 선, 측점마다 짧은 눈금
    sheet.polyline(table, FRAME_COLOR, [(0, 0), (right, 0), (right, 8 * row), (0, 8 * row)], 0.2 * f, True)
    sheet.polyline(table, FRAME_COLOR, [(30 * f, 0), (30 * f, 8 * row)], 0.2 * f)
    for k, title in enumerate(ROWS):
        if k:
            sheet.line(table, TABLE_COLOR, 0, k * row, right, k * row)
            for station, _ in stations:
                sheet.line(table, TABLE_COLOR, x(station), k * row - 0.3 * f, x(station), k * row + 0.3 * f)
        # 머리 글자는 받은 도면처럼 한 자씩 같은 폭(3.84)에 맞춰 칸 너비에 고르게 편다
        for index, letter in enumerate(title):
            sheet.text(text, (4.2 + index * 17.76 / (len(title) - 1)) * f, k * row + 2.1 * f, 4.8 * f, letter, fit=3.84 * f)
    for station, z in stations:
        cells = [(1, station_cells(station, base)), (2, f"{station:.2f}")] + ([(3, f"{z:.2f}")] if z is not None else [])
        for k, value in cells:
            sheet.text(text, x(station), k * row + 1.13 * f, 1.5 * f, value, "MIDDLE_LEFT", 90)
        if z is not None:
            sheet.line(ground, GROUND_COLOR, x(station), y(z), x(station), base_y)
    # 기준선과 높이 눈금(사다리 모양 자, 눈금 글자)
    sheet.line(table, TABLE_COLOR, x0, base_y, x(end), base_y)
    for ax in (11.313 * f, 11.913 * f):
        sheet.line(table, TABLE_COLOR, ax, base_y, ax, y(top))
    rung = step / 5
    for k in range(round((top - datum) / rung) + 1):
        level = datum + k * rung
        sheet.line(table, TABLE_COLOR, 11.313 * f, y(level), 11.913 * f, y(level))
        if k % 5 == 0:
            sheet.line(table, TABLE_COLOR, 3.313 * f, y(level), 11.313 * f, y(level))
            sheet.text(text, 10.413 * f, y(level) + 0.9 * f, 1.5 * f, f"{level:.2f}", "RIGHT")
    for line in runs:
        if len(line) >= 2:
            sheet.polyline(ground, GROUND_COLOR, [(x(s), y(z)) for s, z in line])
    sheet.save(path)
    return datum


def draw_section_sheets(path, style, sections, *, overlays=None):
    """횡단면도. 한 장(A3)에 per_sheet개를 아래에서 위로 놓고, 다 차면 오른쪽 장으로 넘긴다. 높이 과장은 없다.

    sections는 [(이름, 왼쪽 폭, 오른쪽 폭, 중심 지반고 또는 None, [지반선 (거리, 높이, ...) 목록, ...])]이다.
    중심 표시(십자)의 위치가 지반고다. 중심에 점이 없어 지반고를 못 구한 횡단은 지반선 높이의 가운데에 십자를 두고
    'GH' 대신 'EL'로 그 높이를 적는다. 양식 한 칸을 넘치는 횡단의 [(이름, 사유)]를 돌려준다.
    """
    f = style.section_scale / 100
    pitch_x, width, height = 42.05 * f, 42.0 * f, 29.7 * f
    pitch_y = 24.0 * f / style.per_sheet
    center_x = 20.967 * f
    sheet = Drawing(style)
    if overlays:
        for layer, color in (("KPG_MEASURED", 6), ("KPG_NO_DH", 8), ("KPG_OVER", 1)):
            if layer in sheet.doc.layers:
                raise InputError(f"도면 양식과 실측 대조 레이어 이름이 겹칩니다. {layer}")
            sheet.doc.layers.add(layer, color=color)
    overflow = []
    for index, (name, left, right, center, lines) in enumerate(sections):
        page, slot = divmod(index, style.per_sheet)
        if slot == 0:
            sheet.polyline(style.sheet_layer, SHEET_COLOR, [(page * pitch_x, 0), (page * pitch_x + width, 0),
                                                            (page * pitch_x + width, height), (page * pitch_x, height)], close=True)
        zs = [point[1] for line in lines for point in line]
        reference = center if center is not None else round((min(zs) + max(zs)) / 2, 2)
        cx, cy = page * pitch_x + center_x, (slot + 0.75) * pitch_y
        for line in lines:
            if len(line) >= 2:
                sheet.polyline(style.ground_layer, GROUND_COLOR, [(cx + point[0], cy + point[1] - reference) for point in line])
        if overlays and name in overlays:
            # 도면 슬롯의 원점과 표고 기준을 지반선과 공유한다. 측점 밖 실측점은 그리지 않는다.
            observed = []
            for offset, height_m, layer in sorted(overlays[name]):
                point = (cx + offset, cy + height_m - reference)
                observed.append(point)
                zs.append(height_m)
                sheet.space.add_circle(point, radius=0.055 * f, dxfattribs=dict(layer=layer))
            if len(observed) >= 2:
                sheet.polyline("KPG_MEASURED", 6, observed)
        sheet.line(style.text_layer, TEXT_COLOR, cx - 0.2 * f, cy, cx + 0.2 * f, cy)
        sheet.line(style.text_layer, TEXT_COLOR, cx, cy - 0.2 * f, cx, cy + 0.2 * f)
        sheet.text(style.text_layer, cx, cy - 0.781 * f, 0.25 * f, name, "CENTER")
        sheet.text(style.text_layer, cx, cy - 1.115 * f, 0.25 * f, f"{'GH' if center is not None else 'EL'}: {reference:.2f}", "CENTER")
        reasons = []
        if max(zs) - min(zs) > pitch_y - 1.5 * f:
            reasons.append(f"높이 차 {max(zs) - min(zs):.1f} m가 한 칸 {pitch_y:g} m에 들어가지 않습니다")
        if left > center_x or right > width - center_x:
            reasons.append(f"폭(왼쪽 {left:g} m, 오른쪽 {right:g} m)이 한 장 {width:g} m에 들어가지 않습니다")
        if reasons:
            overflow.append((name, ", ".join(reasons)))
    sheet.save(path)
    return overflow
