"""발행 도면과 검산 DXF의 횡거리를 일치시켜 단면을 그린다."""
from dataclasses import dataclass
from math import ceil, floor, log10

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPen, QPolygonF


@dataclass(frozen=True)
class Frame:
    box: QRectF
    left: float
    bottom: float
    sx: float
    sy: float

    def point(self, x, z):
        return QPointF(self.box.left()+(x-self.left)*self.sx, self.box.bottom()-(z-self.bottom)*self.sy)

    def offset(self, x):
        return self.left+(x-self.box.left())/self.sx


def frame(rect, traces, trace, detail):
    # 두 판을 항상 함께 맞춘다. 숨긴 쪽을 다시 표시해도 좌표축이 움직이지 않는다.
    if detail and trace.changed:
        points = trace.window()
    else:
        context = [t for t in traces if t is trace or t.role in ("design", "stripped", "ground")]
        points = [pt for t in context for pt in t.original+t.edited]
    xs, zs = zip(*points)
    w, h = max(max(xs)-min(xs), .05)*1.12, max(max(zs)-min(zs), .01)*1.38
    box = rect.adjusted(77, 30, -23, -35)
    return Frame(box, (min(xs)+max(xs)-w)/2, (min(zs)+max(zs)-h)/2, box.width()/w, box.height()/h)


def _ticks(low, span, count):
    raw = span / max(2, count)
    power = 10**floor(log10(raw))
    step = next(k*power for k in (1, 2, 5, 10) if k*power >= raw)
    decimals = max(0, -floor(log10(step)))
    for i in range(ceil(low/step), floor((low+span)/step)+1):
        yield i*step, f"{i*step:.{decimals}f}"


def draw_plot(p, rect, traces, trace, detail, original=True, edited=True, *, reading=None, paper=False):
    """각 축의 실제 좌표를 사용한다. 화면 배율은 출력 축척과 구분한다."""
    p.save()
    bg, ink, grid = ("#F4F8FA", "#305264", "#D0DFE7") if paper else ("#101B24", "#B4C9D8", "#253643")
    blue, orange = ("#1362A2", "#BC4713") if paper else ("#6CBAFF", "#FF9659")
    p.fillRect(rect, QColor(bg))
    f = frame(rect, traces, trace, detail)
    box = f.box
    font = p.font()
    font.setPixelSize(12)
    p.setFont(font)
    p.setPen(QColor(ink))
    p.drawText(rect.adjusted(13, 2, -12, 0), Qt.AlignLeft | Qt.AlignTop, "표고 (m)")
    scales = f"가로 {f.sx:.1f} px/m    세로 {f.sy:.1f} px/m    ·    세로 {f.sy/f.sx:.2f}배"
    if paper:
        scales = f"가로 대비 세로 {f.sy/f.sx:.2f}배    ·    검토용"
    p.drawText(rect.adjusted(0, 3, -14, 0), Qt.AlignRight | Qt.AlignTop, scales)
    p.drawText(rect.adjusted(0, 0, -10, -5), Qt.AlignRight | Qt.AlignBottom, "횡거리 (m)")
    for z, text in _ticks(f.bottom, box.height()/f.sy, int(box.height()/32)):
        y = f.point(f.left, z).y()
        p.setPen(QColor(grid))
        p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        p.setPen(QColor(ink))
        p.drawText(QRectF(rect.left(), y-10, 69, 20), Qt.AlignRight | Qt.AlignVCenter, text)
    for x, text in _ticks(f.left, box.width()/f.sx, int(box.width()/88)):
        u = f.point(x, f.bottom).x()
        p.setPen(QColor(ink if x == 0 else grid))
        p.drawLine(QPointF(u, box.top()), QPointF(u, box.bottom()))
        p.setPen(QColor(ink))
        p.drawText(QRectF(u-40, box.bottom()+1, 80, 18), Qt.AlignCenter, text)

    p.setClipRect(box)
    p.setRenderHint(p.RenderHint.Antialiasing)
    def line(points, color, width, dashed=False):
        pen = QPen(QColor(color), width)
        if dashed:
            pen.setDashPattern([5, 3])
        p.setPen(pen)
        p.drawPolyline(QPolygonF([f.point(*xy) for xy in points]))

    if not detail and trace.changed:
        left, right = min(x for x, _ in trace.window()), max(x for x, _ in trace.window())
        p.fillRect(QRectF(f.point(left, 0).x(), box.top(), max(2., (right-left)*f.sx), box.height()),
                   QColor(232, 160, 70, 32))
    ground = "stripped" if any(t.role == "stripped" for t in traces) else "ground"
    for t in traces:
        if t is not trace and t.role in ("design", ground):
            line(t.original, "#829DA8", 1.2)
    if edited:
        line(trace.edited, orange, 2.7)
    if original:
        line(trace.original, blue, 2.1, True)
    if reading:
        u = f.point(reading.offset, f.bottom).x()
        if box.left() <= u <= box.right():
            p.setPen(QPen(QColor(ink), 1., Qt.DotLine))
            p.drawLine(QPointF(u, box.top()), QPointF(u, box.bottom()))
            for visible, levels, color, radius in ((original, reading.original, blue, 5),
                                                   (edited, reading.edited, orange, 3)):
                if visible:
                    p.setPen(QPen(QColor(bg), 1.))
                    p.setBrush(QColor(color))
                    for z in levels:
                        p.drawEllipse(f.point(reading.offset, z), radius, radius)
    p.restore()
    return f
