"""별도 프로세스에서 같은 mm 단위의 선·문자를 벡터 PDF와 문자 검토용 PNG에 그린다."""
from dataclasses import dataclass
import json
from math import isfinite
from pathlib import Path
import sys

from shapely import LineString, STRtree, box

from .civil_render import CHECK, MAX_PAGES, PAPER, PDF, SECTION_PDF, _sheet
from .civil_sheets_layout import LAYERS
from .config import InputError
from .quality_pdf import _korean_family
from .report import write_csv

try:
    from PySide6.QtCore import QMarginsF, QPointF, QRectF, QSizeF, Qt
    from PySide6.QtGui import (QColor, QFont, QFontMetricsF, QGuiApplication, QImage,
                               QPageSize, QPainter, QPainterPath, QPdfWriter, QPen, QPolygonF)
except ImportError:
    if __name__ == "__main__":
        sys.exit("인쇄용 도면을 만들려면 requirements-desktop.txt의 PySide6가 필요합니다")
    raise


# ACI의 흰 바탕 인쇄용 색. DXF와 동일한 선 굵기를 1/100 mm에서 mm로 바꾼다.
INK = {1: "#c03929", 3: "#08774c", 4: "#006c88", 5: "#174678", 6: "#922477",
       7: "#17232c", 9: "#96a7b1"}
# 횡단면도의 ACI는 CAD 편집용이다. 인쇄본은 흰 바탕에서 공종을 구분하는 고정 팔레트를 쓴다.
_SECTION_INK = {
    "frame": "#12324a", "text": "#142f42", "axis": "#657985", "grid": "#b1c2cc",
    "ground": "#107969", "stripped": "#986611", "surface": "#c23444", "design": "#1959b5",
    "review_left": "#d96109", "review_right": "#d96109",
    "ripping": "#ab5a22", "blasting": "#813478", "formation": "#17818b",
    "bottom": "#57639c", "step_path": "#a3324d",
    "cut": "#c07039", "fill": "#4d89b6", "warning": "#b74818",
}
_TINT = {"cut": "#fae3ce", "fill": "#dbeefa"}
_BOLD = {"TITLE", "frame", "warning"}
DPI = 1016  # 1 mm = 40 픽셀. PDF 내용은 벡터로 유지한다.
CHECK_FIELDS = ("page", "paper", "width_mm", "height_mm", "png_width_px", "png_height_px", "font",
                "status", "issue", "layer", "x_mm", "y_mm", "text", "other", "check_image")


@dataclass
class _Text:
    layer: str
    x: float
    y: float
    height: float
    text: str
    scale: float
    ratio: float
    baseline: QPointF
    bounds: tuple


def _font(family, bold):
    font = QFont(family)
    font.setPixelSize(256)
    font.setBold(bold)
    # 같은 문자를 PNG·PDF 모두 같은 좌표에 놓고 숫자와 한글의 검색 가능성을 보존한다.
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferNoShaping)
    return font


def _measure(fonts, layer, x, y, height, text, ratio=.85, align=.5, *, styles=LAYERS):
    if (layer not in styles or not 0 < ratio <= 100 or align not in (0, .5, 1)
            or not isinstance(text, str) or not text.strip() or not text.isprintable()
            or len(text) > 1024 or not 0 < height <= 100 or not all(map(isfinite, (x, y)))):
        raise InputError("도면 문자의 레이어, 내용, 위치와 높이를 확인하세요")
    font = fonts[layer in _BOLD]
    metric = QFontMetricsF(font)
    for char in set(text):
        if not metric.inFontUcs4(ord(char)):
            raise InputError(f"인쇄용 글꼴에 문자 U+{ord(char):04X}가 없습니다. 한글 글꼴을 확인하세요")
    # 실제 잉크 경계를 중심에 둔다. 부호만 있을 때도 숫자보다 확대되지 않도록 제한한다.
    path = QPainterPath()
    path.addText(QPointF(), font, text)
    ink = path.boundingRect()
    if ink.isEmpty():
        raise InputError("인쇄할 수 없는 문자가 있습니다. 글꼴을 확인하세요")
    scale = height / max(ink.height(), metric.capHeight())
    width, dy = ink.width()*ratio*scale, .5*ink.height()*scale
    left = x - align * width
    baseline = -QPointF(ink.left() + align * ink.width(), ink.center().y())
    return _Text(layer, x, y, height, text, scale, ratio, baseline, (left, y-dy, left+width, y+dy))


def _cell(value):
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def _inspect(sheet, texts):
    """장별로 첫 번째 겹침 상대를 기록한다. 검토 경고 때문에 원래 선이나 문자를 옮기지 않는다."""
    width, height = sheet["width"], sheet["height"]
    notes = []
    edge = min(width, height)
    paths, layers = [], []
    for layer, points in sheet["lines"]:
        if layer not in sheet["styles"] or len(points) < 2:
            raise InputError("선의 레이어와 두 개 이상의 꼭짓점을 확인하세요")
        half = sheet["styles"][layer][1] / 200.
        for x, y in points:
            if not (half <= x <= width-half and half <= y <= height-half):
                raise InputError(f"{sheet['name']}의 {layer} 선이 용지 밖으로 나갑니다")
            edge = min(edge, x-half, width-x-half, y-half, height-y-half)
        # 긴 종단의 전체 외곽 사각형을 문자마다 다시 검사하지 않도록 구간별로 색인한다.
        for start in range(0, len(points)-1, 128):
            paths.append(LineString(points[start:start+129]))
            layers.append(layer)
    boundaries = [box(*item.bounds) for item in texts]
    labels, lines = STRtree(boundaries), STRtree(paths)
    for i, item in enumerate(texts):
        left, bottom, right, top = item.bounds
        margin = min(left, bottom, width-right, height-top)
        if margin < 0:
            raise InputError(f"{sheet['name']}의 {item.layer} 문자가 용지 밖으로 나갑니다. "
                             f"문자 중심 ({item.x:.1f}, {item.y:.1f}) mm")
        edge = min(edge, margin)
        detail = dict(layer=item.layer, x_mm=round(item.x, 3), y_mm=round(item.y, 3),
                      text=_cell(item.text), bounds=item.bounds)
        if item.height < 1.8:
            notes.append(dict(detail, issue="작은 문자", other=f"{item.height:g} mm"))
        neighbors = labels.query(boundaries[i])
        if neighbors.min() < i:
            other = texts[neighbors.min()]
            notes.append(dict(detail, issue="문자 겹침", other=f"{other.layer} / {other.text}"))
        # 외곽 안쪽 80%를 통과하는 선만 검사한다. 선을 가리거나 흰 마스크를 덧칠하지 않는다.
        dx, dy = .1*(right-left), .1*(top-bottom)
        hits = lines.query(box(left+dx, bottom+dy, right-dx, top-dy), predicate="intersects")
        if len(hits):
            notes.append(dict(detail, issue="문자와 선 겹침", other=layers[hits.min()]))
    if edge < 3:
        notes.append(dict(issue="최소 여백 3 mm 미만", other=f"{edge:.2f} mm"))
    return notes


def _draw(painter, sheet, fonts, texts, scale, width_px, height_px):
    height = sheet["height"]
    painter.save()
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        # PDF 종이 폭을 정수 포인트로 반올림한 차이는 양쪽 여백에 분배한다. 축척은 바꾸지 않는다.
        painter.translate((width_px - scale*sheet["width"])/2., (height_px - scale*height)/2.)
        painter.scale(scale, scale)
        pens = {}
        for layer, (color, weight) in sheet["styles"].items():
            pen = QPen(QColor(color))
            pen.setWidthF(weight / 100.)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pens[layer] = pen
        for layer, points in sheet["lines"]:
            painter.setPen(pens[layer])
            polygon = QPolygonF([QPointF(x, height-y) for x, y in points])
            if layer in _TINT and len(points) > 3 and points[0] == points[-1]:
                painter.setBrush(QColor(_TINT[layer]))
                painter.drawPolygon(polygon)
                painter.setBrush(Qt.BrushStyle.NoBrush)
            else:
                painter.drawPolyline(polygon)
        for item in texts:
            painter.save()
            painter.setPen(pens[item.layer].color())
            painter.setFont(fonts[item.layer in _BOLD])
            painter.translate(item.x, height-item.y)
            painter.scale(item.scale*item.ratio, item.scale)
            painter.drawText(item.baseline, item.text)
            painter.restore()
    finally:
        painter.restore()


def _highlight(image, sheet, fonts, scale, notes):
    """휴대폰에서도 확인할 수 있도록 주의 위치를 표시한다. 기본 미리보기는 이미 저장된 상태다."""
    painter = QPainter()
    if not painter.begin(image):
        raise InputError("도면의 주의 위치를 표시할 수 없습니다")
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(scale, scale)
        height, width = sheet["height"], sheet["width"]
        pen = QPen(QColor("#e65a10"))
        pen.setWidthF(.55)
        painter.setPen(pen)
        painter.setBrush(QColor(253, 163, 48, 42))
        for bounds in {r["bounds"] for r in notes if "bounds" in r}:
            x, y, right, top = bounds
            rect = QRectF(x-1.5, height-top-1.5, right-x+3, top-y+3)
            painter.drawRoundedRect(rect, 1., 1.)
        if any("bounds" not in r for r in notes):
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(QRectF(.5, .5, width-1, height-1))
        painter.fillRect(QRectF(width/2-56, 1, 112, 8), QColor("#fff2dc"))
        painter.setPen(QColor("#a33209"))
        title = _measure(fonts, "NOTE", width/2, 5., 3.5, f"인쇄 전 확인용   ·   주황색 표시   {len(notes):,}건")
        painter.setFont(fonts[0])
        painter.translate(title.x, title.y)
        painter.scale(title.scale, title.scale)
        painter.drawText(title.baseline, title.text)
    finally:
        painter.end()


def _png(folder, sheet, fonts, texts, notes):
    scale = min(8., 4800/sheet["width"])
    w, h = round(sheet["width"]*scale), round(sheet["height"]*scale)
    image = QImage(w, h, QImage.Format.Format_RGB32)
    painter = QPainter()
    if image.isNull():
        raise InputError("도면 미리보기 메모리를 확보하지 못했습니다")
    image.setDotsPerMeterX(round(1000*scale))
    image.setDotsPerMeterY(round(1000*scale))
    image.fill(Qt.GlobalColor.white)
    if not painter.begin(image):
        raise InputError("도면 미리보기를 그릴 수 없습니다")
    try:
        _draw(painter, sheet, fonts, texts, scale, w, h)
    finally:
        painter.end()
    if not image.save(str(folder / (sheet["name"]+".png")), "PNG"):
        raise InputError("도면 미리보기를 저장할 수 없습니다")
    if notes:
        _highlight(image, sheet, fonts, scale, notes)
        if not image.save(str(folder / ("check_"+sheet["name"]+".png")), "PNG"):
            raise InputError("도면 주의 위치 미리보기를 저장할 수 없습니다")
    return w, h


def _pages(folder, stream, family, fonts, writer, weights):
    if weights is None:
        styles = {k: (INK[color], weight) for k, (color, weight) in LAYERS.items()}
    else:
        styles = {k: (_SECTION_INK[k], weight) for k, weight in weights.items()}
    painter = QPainter()
    try:
        for number, message in enumerate(stream, 1):
            if number > MAX_PAGES:
                raise InputError("인쇄할 도면이 너무 많습니다")
            sheet = _sheet(**json.loads(message), section=weights is not None)
            sheet["styles"] = styles
            name, w, h = sheet["name"], sheet["width"], sheet["height"]
            texts = [_measure(fonts, *row, styles=styles) for row in sheet["texts"]]
            notes = _inspect(sheet, texts)
            size = QPageSize(QSizeF(w, h), QPageSize.Unit.Millimeter, PAPER[w, h],
                             QPageSize.SizeMatchPolicy.ExactMatch)
            if not writer.setPageSize(size) or not writer.setPageMargins(QMarginsF()):
                raise InputError(f"{name} 인쇄 용지를 지정할 수 없습니다")
            if not (writer.newPage() if painter.isActive() else painter.begin(writer)):
                raise InputError(f"{name} 인쇄 페이지를 작성할 수 없습니다")
            if max(abs(writer.width()*25.4/DPI-w), abs(writer.height()*25.4/DPI-h)) > .3:
                raise InputError(f"{name}의 PDF 용지 크기가 요청과 다릅니다")
            _draw(painter, sheet, fonts, texts, DPI/25.4, writer.width(), writer.height())
            px, py = _png(folder, sheet, fonts, texts, notes)
            common = dict(page=name, paper=PAPER[w, h], width_mm=w, height_mm=h, font=_cell(family),
                          png_width_px=px, png_height_px=py)
            if not notes:
                yield dict(common, status="자동 점검 이상 없음")
            for note in notes:
                yield dict(common, status="확인 필요", check_image=f"check_{name}.png", **note)
    finally:
        if painter.isActive() and not painter.end():
            raise InputError("인쇄용 PDF를 닫을 수 없습니다")


def _paint(folder, stream):
    family = _korean_family()
    fonts = (_font(family, False), _font(family, True))
    weights = json.loads(stream.readline())
    writer = QPdfWriter(str(folder / (PDF if weights is None else SECTION_PDF)))
    writer.setCreator("KPG")
    writer.setTitle("평면도 · 종단면도 · 횡단면도" if weights is None else "횡단면도")
    writer.setResolution(DPI)
    count = 0

    def records():
        nonlocal count
        for row in _pages(folder, stream, family, fonts, writer, weights):
            count += bool(row.get("issue"))
            yield row

    write_csv(folder / CHECK, CHECK_FIELDS, records())
    return count


if __name__ == "__main__":
    application = QGuiApplication(["KPG"])
    try:
        print(_paint(Path(sys.argv[1]), sys.stdin.buffer))
    except (InputError, OSError) as exc:
        sys.exit(str(exc))
