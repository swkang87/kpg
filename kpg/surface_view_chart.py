"""단면의 거리와 표고. 미관측 구간은 선으로 잇지 않는다."""
import numpy as np
from PySide6.QtCore import Qt, Signal, QPointF, QRectF
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

from .surface_model import runs

SERIES = (("after", "보정", "#59efd4"), ("before", "원본", "#ffc680"), ("design", "계획", "#cfafff"))


def number(value, unit=""):
    return f"{value:.3f}{unit}" if np.isfinite(value) else "결측"


class ProfileChart(QWidget):
    location = Signal(object)

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(182)
        self.profile = None
        self.index = None
        self._paths = None

    def display(self, profile, design=False):
        self.profile = profile
        self.series = SERIES if design else SERIES[:2]
        self.index = None
        self._paths = None
        if profile is not None:
            arrays = [getattr(profile, attr) for attr, _, _ in self.series]
            finite = np.concatenate([arr[np.isfinite(arr)] for arr in arrays])
            pad = max(.1, np.ptp(finite)*.13)
            self.low, self.high = finite.min() - pad, finite.max() + pad
            self.index = len(profile.distance)//2
        self.update()

    def resizeEvent(self, event):
        self._paths = None

    def _plot(self):
        return QRectF(78, 37, self.width()-116, self.height()-99)

    def _lines(self):
        area = self._plot()
        dist = self.profile.distance
        x = area.left() + dist/dist[-1]*area.width()
        result = []
        for attr, _, color in self.series:
            z = getattr(self.profile, attr)
            y = area.bottom() - (z-self.low)/(self.high-self.low)*area.height()
            path = QPainterPath()
            # 1픽셀에 여러 표본이 들어가면 첫·끝·최솟값·최댓값을 보존한다.
            boundaries = runs(z, getattr(self.profile, attr + "_grade"))
            for start, end in boundaries:
                path.moveTo(x[start], y[start])
                if end == start+1:
                    path.lineTo(x[start]+.25, y[start])
                elif end-start > self.width()*4:
                    cuts = np.r_[start, start+1+np.flatnonzero(np.diff(x[start:end].astype(int))), end]
                    for i, j in zip(cuts, cuts[1:]):
                        v = y[i:j]
                        for k in sorted({i, j-1, i+v.argmin(), i+v.argmax()}):
                            path.lineTo(x[k], y[k])
                else:
                    for k in range(start+1, end):
                        path.lineTo(x[k], y[k])
            result.append((path, color, attr, x, y))
        return result

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#19252d"))
            p.setPen(QColor("#dce7ed"))
            p.drawText(16, 22, "A - B   단면   ·   표고 (m)")
            if self.profile is None:
                p.setPen(QColor("#aebdc4"))
                p.drawText(self.rect(), Qt.AlignCenter, "단면 도구로 시작점과 끝점을 지정하세요.")
                return
            area = self._plot()
            for i in range(5):
                y = area.top() + i*area.height()/4
                x = area.left() + i*area.width()/4
                p.setPen(QPen(QColor("#33444e")))
                p.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
                p.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
                p.setPen(QColor("#acbdc7"))
                z = self.high - i*(self.high-self.low)/4
                p.drawText(QRectF(2, y-9, 68, 18), Qt.AlignVCenter | Qt.AlignRight, f"{z:.2f}")
                p.drawText(QRectF(x-44, area.bottom()+3, 88, 18), Qt.AlignCenter,
                           f"{self.profile.distance[-1]*i/4:.2f} m")
            if self._paths is None:
                self._paths = self._lines()
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            k = self.index
            for i, (path, color, attr, x, y) in enumerate(self._paths):
                name = self.series[i][1]
                pen = QPen(QColor(color), (3.3, 1.5, 2.1)[i], (Qt.SolidLine, Qt.DashLine, Qt.DotLine)[i])
                pen.setCapStyle(Qt.RoundCap)
                p.setPen(pen)
                p.drawPath(path)
                left = self.width() - 24 - (len(self._paths) - i)*139
                p.drawLine(left, 17, left+20, 17)
                p.setPen(QColor(color))
                p.drawText(left+26, 22, f"{name}  {number(getattr(self.profile, attr)[k])}")
                if np.isfinite(y[k]):
                    p.setBrush(QColor(color))
                    p.drawEllipse(QPointF(x[k], y[k]), 3, 3)
                    p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor("#d5e5ed"), 1., Qt.DashLine))
            p.drawLine(QPointF(x[k], area.top()), QPointF(x[k], area.bottom()))
            f = self.profile
            text = (f"거리 {f.distance[k]:.2f} m     국부 경사 {number(f.after_grade[k], ' %')}     "
                    f"보정 - 원본 {number(f.after[k]-f.before[k], ' m')}")
            if len(self.series) == 3:
                text += f"     보정 - 계획 {number(f.after[k]-f.design[k], ' m')}"
            p.drawText(QRectF(5, self.height()-32, self.width()-10, 26), Qt.AlignCenter, text)
        finally:
            p.end()

    def mouseMoveEvent(self, event):
        if self.profile is None:
            return
        area = self._plot()
        t = np.clip((event.position().x()-area.left())/area.width(), 0., 1.)
        dist = self.profile.distance
        self.index = int(abs(dist-dist[-1]*t).argmin())
        self.location.emit(float(dist[self.index]/dist[-1]))
        self.update()

    def leaveEvent(self, event):
        self.location.emit(None)
