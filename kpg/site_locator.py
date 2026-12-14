"""검토 화면과 출력물이 공유하는 위치도와 블록 종단."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget


def caption(hit):
    if not hit:
        return "도심 종단이 이 측선을 지나지 않습니다"
    prefix = f'종단 교점   {hit["offset_m"]:+.3f} m'
    h = hit["cut_height_m"]
    if h is None:
        return prefix+"   /   지반 미확보"
    return (prefix+f'   /   지반 {hit["ground_m"]:.3f}   계획 {hit["design_m"]:.3f} m'
            +f'   /   {"절토" if h >= 0 else "성토"}고 {abs(h):.3f} m')


def draw(p, rect, row, data):
    block, rows, old, hit = data
    p.save()
    p.setRenderHint(QPainter.Antialiasing)
    scale = rect.width()/1080
    height = max(226., rect.height()/scale)
    scale = min(scale, rect.height()/height)
    p.fillRect(rect, QColor("#edf4f6"))
    p.translate(rect.left()+(rect.width()-1080*scale)/2, rect.top())
    p.scale(scale, scale)
    ink, teal, gold, blue = "#20364c", "#057465", "#a5490a", "#4967a7"

    def label(x, y, text, color=ink):
        font = p.font()
        font.setPixelSize(19)
        font.setBold(False)
        p.setFont(font)
        p.setPen(QColor(color))
        p.drawText(QPointF(x, y), text)

    def stroke(points, color, dash=False):
        p.setPen(QPen(QColor(color), 2.6, Qt.DashLine if dash else Qt.SolidLine))
        p.drawPolyline(QPolygonF(points))

    boundary = block["boundary"]
    east, north = zip(*boundary)
    scale = min(248/(max(east)-min(east)), (height-99)/(max(north)-min(north)))

    def point(e, n):
        return QPointF(144+scale*(e-(max(east)+min(east))/2), height/2-scale*(n-(max(north)+min(north))/2))

    label(15, 26, "위치도    N ↑")
    stroke([point(e, n) for e, n in [*boundary, boundary[0]]], ink)
    stroke([point(r["e_m"], r["n_m"]) for r in (rows[0], rows[-1])], teal, True)
    stroke([point(row["e_m"]+x*row["right_e"], row["n_m"]+x*row["right_n"])
            for x in (row["left_m"], row["right_m"])], gold)
    if hit:
        p.setBrush(QColor(gold))
        p.drawEllipse(point(hit["e_m"], hit["n_m"]), 5., 5.)
    label(15, height-17, f'측선   {row["station_m"]:g} m', gold)

    label(313, 26, "도심 종단   (m)")
    label(552, 26, "지반" if rows[0]["ground_m"] is not None else "지반 결측", teal)
    label(678, 26, "현재 계획", gold)
    label(826, 26, "점선   편집 전 계획" if old else "원판 비교 제외", blue)
    lo, hi = rows[0]["station_m"], rows[-1]["station_m"]
    z = [r["design_m"] for r in rows+old]+[r["ground_m"] for r in rows if r["ground_m"] is not None]
    low, high = min(z)-.05, max(z)+.05

    def xy(s, h):
        return QPointF(412+610*(s-lo)/(hi-lo), height-52-(height-109)*(h-low)/(high-low))

    for h in (high, low):
        stroke([xy(lo, h), xy(hi, h)], "#c4d5da")
        label(308, xy(lo, h).y()+5, f"{h:.3f}")
    for s in (lo, hi):
        label(xy(s, low).x()-30, height-17, f"{s:g}")
    for line, key, color in ((rows, "ground_m", teal), (rows, "design_m", gold), (old, "design_m", blue)):
        if line and line[0][key] is not None:
            stroke([xy(r["station_m"], r[key]) for r in line], color, line is old)
    if hit:
        s = hit["station_m"]
        stroke([xy(s, low), xy(s, high)], ink, True)
        for key in ("design_m", "ground_m"):
            if hit[key] is not None:
                p.drawEllipse(xy(s, hit[key]), 4., 4.)
    p.restore()


class Locator(QWidget):
    data = None

    def paintEvent(self, event):
        if self.data:
            with QPainter(self) as painter:
                draw(painter, QRectF(self.rect()), self.row, self.data)
