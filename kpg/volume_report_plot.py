"""세 방법의 공통 범위와 격자 중심의 높이 차이를 휴대폰용 두 장으로 그린다."""
from math import floor, log10

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import shapely

from .cad_preview import _korean_font
from .config import InputError
from .field_tasks import _check

INK, MUTED, TEAL = "#143346", "#506879", "#017568"
CUT, FILL = "#b84d26", "#176398"
BG, LINE = "#f2f6f8", "#d4e0e5"


def _number(value, places=3, signed=False):
    if value is None:
        return "미산정"
    if value == 0:
        return f"{0.:.{places}f}"
    if signed and abs(value) < .5 * 10**(-places):
        return f"약 {0.:.{places}f}"
    sign = "+" if signed and value > 0 else ""
    if abs(value) < .5 * 10**(-places) or abs(value) >= 1e10:
        return sign + f"{value:.3g}"
    return sign + f"{value:,.{places}f}"


class Page:
    def __init__(self, face, page, title, subtitle):
        self.face = face
        self.fonts = {}
        self.image = Image.new("RGB", (1400, 1100), BG)
        self.draw = ImageDraw.Draw(self.image)
        self.draw.rectangle((0, 0, 1399, 10), fill=TEAL)
        self.text(52, 53, "KPG   /   토공량 비교", 23, TEAL)
        self.text(1348, 53, f"0{page}    /    02", 22, MUTED, "rm")
        self.text(50, 109, title, 41)
        self.text(52, 165, subtitle, 24, MUTED)

    def text(self, x, y, message, size=24, color=INK, anchor="lm", width=None):
        while True:
            if size not in self.fonts:
                self.fonts[size] = ImageFont.truetype(self.face[0], size, index=self.face[1])
            font = self.fonts[size]
            if not width or font.getlength(message) <= width or size <= 14:
                break
            size -= 1
        self.draw.text((x, y), message, font=font, fill=color, anchor=anchor)

    def footer(self, first, second):
        self.draw.line((52, 966, 1348, 966), LINE, 2)
        self.text(52, 1006, first, 22, INK, width=1296)
        self.text(52, 1052, second, 22, MUTED, width=1296)


def _comparison(path, face, stats, methods):
    page = Page(face, 1, "방법별 절토량과 성토량",
                f"공통 평면 면적 {_number(stats['common_area'], 2)} ㎡     ·     격자 {stats['cell']:g} m"
                f"     ·     단면 간격 {stats['spacing']:g} m     ·     전체 {stats['intervals']:,}구간")
    text, d = page.text, page.draw
    d.rectangle((50, 210, 1350, 648), fill="white")
    d.rectangle((50, 210, 1350, 280), fill=INK)
    text(74, 245, "산출 방법", 23, "white")
    text(442, 245, "적용 면적 (㎡)", 23, "white", "rm")
    text(636, 245, "성토량 (㎥)", 23, "#addfff", "mm")
    text(963, 245, "절토량 (㎥)", 23, "#ffc39e", "mm")
    text(1322, 245, "순량 (㎥)", 23, "white", "rm")
    pivot = 800
    peak = max(r[k] or 0. for r in methods for k in ("cut_m3", "fill_m3")) or 1.
    for i, row in enumerate(methods):
        y = 342 + i*122
        if i:
            d.line((68, y-61, 1332, y-61), LINE, 2)
        text(74, y-18, row["label"], 28)
        text(74, y+23, f'산출 {row["valid_intervals"]:,}구간', 20, MUTED)
        text(442, y-18, _number(row["area_m2"], 2), 26, INK, "rm", 222)
        text(442, y+23, f'적용률 {row["coverage"]:.2%}', 20, TEAL, "rm")
        d.line((pivot, y-39, pivot, y+39), "#9eb2be", 2)
        for sign, key, color in ((-1, "fill_m3", FILL), (1, "cut_m3", CUT)):
            value = row[key]
            text(pivot+sign*161, y-19, _number(value), 27, color if value is not None else MUTED, "mm", 292)
            if value is not None:
                for amount, shade in ((1., "#eaf0f3"), (value/peak, color)):
                    if amount > 0:
                        a = pivot + sign*5
                        b = a + sign*max(1, round(amount*294))
                        d.rectangle((min(a, b), y+12, max(a, b), y+30), fill=shade)
        text(1322, y, _number(row["net_m3"], signed=True), 26, INK, "rm", 198)
    text(52, 702, "같은 영역에서 삼각망법과 대조", 29)
    text(1347, 702, "차이 = 해당 방법 - 같은 영역의 삼각망법     /     단위 ㎥", 22, MUTED, "rm")
    d.rectangle((50, 744, 1350, 934), "white")
    d.rectangle((50, 744, 1350, 805), "#dcebe9")
    columns = (("label", "산출 방법", 74), ("tin_cut_m3", "삼각망 절토", 422), ("tin_fill_m3", "삼각망 성토", 646),
               ("delta_cut_m3", "절토 차이", 872), ("delta_fill_m3", "성토 차이", 1097), ("delta_net_m3", "순량 차이", 1322))
    for key, name, x in columns:
        anchor = "lm" if key == "label" else "rm"
        text(x, 775, name, 22, TEAL, anchor)
        for i, row in enumerate(methods[1:]):
            value = row[key] if key == "label" else _number(row[key], signed=key.startswith("delta_"))
            text(x, 837+i*64, value, 24, INK, anchor, 204)
    d.line((69, 869, 1330, 869), LINE, 2)
    page.footer("순량은 절토에서 성토를 뺀 값입니다. 위 막대는 세 방법에 같은 축척을 적용했습니다.",
                "방법에 따라 적용 영역이 달라집니다. 미산정은 비교할 면적이 없는 경우이며, 수량 0과 구분합니다.")
    page.image.save(path)


def _colors(values):
    # 절토와 성토에 같은 선형 눈금을 적용한다.
    return np.stack([np.interp(values, (-1., 0., 1.), c) for c in
                     ((23, 224, 184), (99, 230, 77), (152, 232, 38))], axis=-1).astype(np.uint8)


def _sample(grid, span_x, span_y, cell, width, height):
    """서·남쪽부터 칸을 쌓은 격자에서 동·북쪽의 짧은 마지막 칸도 실제 폭으로 표시한다."""
    col = np.floor((np.arange(width)+.5)/width * span_x/cell).astype(int)
    row = np.floor((np.arange(height)+.5)/height * span_y/cell).astype(int)
    return grid[::-1][np.minimum(row[::-1], grid.shape[0]-1)[:, None], np.minimum(col, grid.shape[1]-1)]


def _guide(page, stations, axis, x, y, width, height, distance):
    """화면에서 가까운 측점은 생략한다. 대조용 누가거리는 CSV와 같은 값이다."""
    horizontal = axis == "x"
    length = width if horizontal else height
    last = 0
    for row in stations[1:-1]:
        value = row["distance_m"]
        at = round(value/distance*length)
        gap = 116 if horizontal else 55
        if at-last < gap or length-at < gap:
            continue
        last = at
        for k in range(0, height if horizontal else width, 12):
            if horizontal:
                line = (x+at, y+k, x+at, y+min(k+6, height))
            else:
                line = (x+k, y+height-at, x+min(k+6, width), y+height-at)
            page.draw.line(line, "#3b535f", 1)
        if horizontal:
            page.text(x+at, y+height+23, f"{value:g}", 18, MUTED, "mm", 108)
        else:
            page.text(x-7, y+height-at, f"{value:g}", 18, MUTED, "rm", 76)


def _outline(page, domain, axis, x, y, width, height, cancel):
    """외곽과 내부 구멍을 구분해 그린다. Y축 진행이면 적분 좌표의 두 축을 되돌린다."""
    rings = shapely.get_rings(shapely.get_parts(domain))
    coords, groups = shapely.get_coordinates(rings, return_index=True)
    if axis == "y":
        coords = coords[:, ::-1]
    local = (coords - coords.min(axis=0)) / np.ptp(coords, axis=0)
    points = np.rint(local * (width, -height) + (x, y+height)).astype(np.int32)
    stops = np.r_[0, np.flatnonzero(np.diff(groups)) + 1, len(points)]
    for i, (first, end) in enumerate(zip(stops[:-1], stops[1:])):
        if i % 256 == 0:
            _check(cancel)
        page.draw.line(points[first:end].ravel().tolist(), TEAL, 3)


def _map(path, face, s, stations, grid, domain, cancel):
    direction = "서쪽에서 동쪽" if s["axis"] == "x" else "남쪽에서 북쪽"
    page = Page(face, 2, "격자 중심의 높이 차이와 단면 위치",
                f"기존 표고 - 계획 또는 이후 표고     ·     북쪽이 위     ·     {direction}으로 진행")
    text, d = page.text, page.draw
    span_x, span_y = s["east"]-s["west"], s["north"]-s["south"]
    scale = min(806/span_x, 514/span_y)
    width, height = max(1, round(span_x*scale)), max(1, round(span_y*scale))
    left, top = 135+(806-width)//2, 289+(514-height)//2
    d.rectangle((50, 210, 964, 932), fill="white")
    text(80, 250, "외접 범위     " + f"{_number(span_x, 2)} × {_number(span_y, 2)} m", 22, MUTED)
    text(928, 250, "N ↑", 24, TEAL, "rm")
    finite = grid[np.isfinite(grid)]
    maximum = float(np.max(np.abs(finite))) if len(finite) else 0.
    sample = _sample(grid, span_x, span_y, s["cell"], width, height)
    missing = ~np.isfinite(sample)
    pixels = _colors(np.where(missing, 0., sample)/(maximum or 1.))
    pixels[missing] = [247, 248, 249]
    yy, xx = np.nonzero(missing)
    pixels[yy, xx] -= ((xx+yy)%12 < 2)[:, None].astype(np.uint8)*36
    page.image.paste(Image.fromarray(pixels), (left, top))
    d.rectangle((left-1, top-1, left+width, top+height), outline="#8298a4", width=1)
    _guide(page, stations, s["axis"], left, top, width, height, span_x if s["axis"]=="x" else span_y)
    if domain is not None:
        _outline(page, domain, s["axis"], left, top, width, height, cancel)
        d.line((614, 250, 664, 250), TEAL, 4)
        text(680, 250, "TIN 공통 경계", 21, TEAL)
    unit = 10**floor(log10(200/scale))
    step = max(k*unit for k in (1, 2, 5) if k*unit <= 200/scale)
    right = 85 + round(step*scale)
    d.line((85, 874, 85, 887, right, 887, right, 874), INK, 3)
    text(right+12, 881, f"{step:g} m", 21)
    text(932, 884, "점선   /   주요 단면의 누가거리 (m)", 21, MUTED, "rm")
    d.rectangle((988, 210, 1350, 932), "white")
    text(1015, 255, "중심 높이차 (m)", 25, TEAL)
    if maximum:
        page.image.paste(Image.fromarray(_colors(np.linspace(-1, 1, 306)[None, :])).resize((306, 24)), (1016, 298))
        text(1016, 351, _number(-maximum), 20, FILL, width=135)
        text(1169, 351, "0", 20, MUTED, "mm")
        text(1322, 351, _number(maximum, signed=True), 20, CUT, "rm", 135)
    else:
        text(1016, 326, "모든 유효 칸 0 m" if len(finite) else "유효한 격자 없음", 23, MUTED)
    for i, (label, shade) in enumerate((("성토", FILL), ("절토", CUT), ("0 m", "#e0e6e8"), ("미적용", None))):
        x, y = 1016+(i%2)*170, 403+(i//2)*49
        d.rectangle((x, y-12, x+24, y+12), fill=shade or "#f7f8f9", outline=shade or "#9caeb9")
        if not shade:
            d.line((x, y+12, x+24, y-12), "#9caeb9", 2)
        text(x+37, y, label, 22)
    d.line((1016, 498, 1322, 498), LINE, 2)
    for i, (label, value) in enumerate((
            ("격자 한 변", f"{s['cell']:g} m"), ("유효 칸", f"{len(finite):,} / {grid.size:,}"),
            ("격자 면적", _number(s["grid_area"], 2)+" ㎡"), ("단면 간격", f"{s['spacing']:g} m"),
            ("측점", f"{len(stations):,}개"), ("단면법 면적", _number(s["section_area"], 2)+" ㎡"))):
        y = 543 + i*65
        text(1016, y, label, 21, MUTED)
        text(1322, y, value, 22, INK, "rm", 177)
    page.footer("빗금은 격자법 미적용 영역입니다. 공통 영역에 온전히 들어오는 칸만 사용하고 동·북쪽 끝 칸은 실제 폭을 씁니다.",
                "지도는 표시 해상도에 맞춰 일부 칸과 측점 표시를 생략할 수 있습니다. 전체 단면과 구간 수량은 volumes.xlsx에서 확인하세요.")
    page.image.save(path)


def render(folder, stats, methods, stations, grid, cancel, domain=None):
    face = _korean_font()
    if not face:
        raise InputError("토공량 계산서에는 맑은 고딕 또는 Noto Sans CJK KR 글꼴이 필요합니다")
    _comparison(folder/"methods.png", face, stats, methods)
    _check(cancel)
    _map(folder/"volume_map.png", face, stats, stations, grid, domain, cancel)
    _check(cancel)
