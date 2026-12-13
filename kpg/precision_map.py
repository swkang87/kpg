"""좌표 중심과 축척을 공유하는 지형 두 판 및 부호 있는 높이차 지도."""
from collections import defaultdict

import numpy as np
from PySide6.QtCore import QPointF, QRect, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QVBoxLayout, QWidget

from .desktop_widgets import button, label
from .precision_grid import Grid, colors, common_extent, difference


def layer_key(item):
    return item["run"], item["method"], item["cell_m"]


def layer_title(item):
    return f"{item['run']}   ·   {item['method']}   {item['cell_m']:g} m"


def _reading(value):
    return f"{value:.3f}" if value is not None and np.isfinite(value) else "결측"


class Maps(QWidget):
    location = Signal(str)
    selected = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setMinimumHeight(212)
        self.setCursor(Qt.OpenHandCursor)
        self.grids = ()
        self.extent = self.anchor = self.cache = self.cursor_en = None
        self.focus = None
        self.station_points = []
        self.scale = 1.
        self.center = (0., 0.)

    def panels(self):
        w = (self.width()-16)//3
        return [QRect(i*(w+8), 32, w, self.height()-64) for i in range(3)]

    def display(self, folder, first, second):
        self.grids = Grid(folder, first), Grid(folder, second)
        self.extent = common_extent(first, second)
        self.cache = self.cursor_en = None
        self.fit()

    def fit(self, points=None):
        if self.extent:
            w, s, e, n = self.extent
            if points:
                x = [p["e_m"] for p in points]
                y = [p["n_m"] for p in points]
                pad = max(.1*(max(x)-min(x)+max(y)-min(y)), min(g.layer["cell_m"] for g in self.grids))
                w, s, e, n = min(x)-pad, min(y)-pad, max(x)+pad, max(y)+pad
            rect = self.panels()[0]
            self.center = (w+e)/2, (s+n)/2
            self.scale = max((e-w)/rect.width(), (n-s)/rect.height())*1.06
        self.cursor_en = None
        self.update()

    def world(self, pos, rect):
        middle = rect.toRectF().center()
        return (self.center[0]+(pos.x()-middle.x())*self.scale,
                self.center[1]-(pos.y()-middle.y())*self.scale)

    def screen(self, x, y, rect):
        middle = rect.toRectF().center()
        return middle+QPointF((x-self.center[0])/self.scale, (self.center[1]-y)/self.scale)

    def zoom(self, factor, pos, rect):
        anchor = self.world(pos, rect)
        low = min(g.layer["cell_m"] for g in self.grids)/160
        w, s, e, n = self.extent
        self.scale = max(low, min(max(e-w, n-s), self.scale*factor))
        after = self.world(pos, rect)
        self.center = tuple(v+a-b for v, a, b in zip(self.center, anchor, after))
        self.update()

    def wheelEvent(self, event):
        rect = self.panel_at(event.position())
        if rect is not None:
            self.zoom(1.22**(-event.angleDelta().y()/120), event.position(), rect)
            event.accept()

    def panel_at(self, pos):
        if self.extent:
            return next((p for p in self.panels() if p.contains(pos.toPoint())), None)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.panel_at(event.position()) is not None:
            self.anchor = event.position(), self.center
            self.setCursor(Qt.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        if self.anchor is not None:
            pos, _ = self.anchor
            self.anchor = None
            self.setCursor(Qt.OpenHandCursor)
            rect = self.panel_at(pos)
            if rect is not None and (event.position()-pos).manhattanLength() < 4 and self.station_points:
                def distance(p):
                    return (self.screen(p["e_m"], p["n_m"], rect)-pos).manhattanLength()
                item = min(self.station_points, key=distance)
                if distance(item) < 16:
                    self.selected.emit(item["point"])

    def mouseMoveEvent(self, event):
        pos = event.position()
        if self.anchor is not None:
            start, (x, y) = self.anchor
            d = pos-start
            self.center = x-d.x()*self.scale, y+d.y()*self.scale
            self.cursor_en = None
        else:
            rect = self.panel_at(pos)
            self.cursor_en = self.world(pos, rect) if rect is not None else None
            if self.cursor_en and self.cache:
                i = int(pos.y()-rect.y())
                j = int(pos.x()-rect.x())
                if 0 <= i < self.arrays[0].shape[0] and 0 <= j < self.arrays[0].shape[1]:
                    a, b, diff = [_reading(v[i, j]) for v in self.arrays]
                    e, n = self.world(QPointF(rect.x()+j+.5, rect.y()+i+.5), rect)
                    self.location.emit(f"동 {e:.3f}   북 {n:.3f}     |     첫 판 {a}    둘째 판 {b}    차이 {diff} m")
        self.update()

    def leaveEvent(self, event):
        self.cursor_en = None
        self.update()

    def resizeEvent(self, event):
        if self.extent and not self.isVisible():
            self.fit()
        super().resizeEvent(event)

    def _images(self, rect):
        w, h = rect.width(), rect.height()
        key = self.center, self.scale, w, h
        if self.cache == key:
            return
        x = self.center[0]+(np.arange(w)+.5-w/2)*self.scale
        y = self.center[1]-(np.arange(h)+.5-h/2)*self.scale
        a, b = (grid.read(x, y) for grid in self.grids)
        diff = difference(a, b)
        self.arrays = a, b, diff
        valid = diff[np.isfinite(diff)]
        self.limit = float(np.abs(valid).max()) if valid.size else None
        if self.limit is not None:
            # 화면의 1 mm 표기보다 작은 반올림 잡음에 최대 색을 부여하지 않는다.
            self.limit = 0. if self.limit < 1e-9 else max(.001, self.limit)
        self.low = min((g.layer["min_m"] for g in self.grids if g.layer["min_m"] is not None), default=0.)
        self.high = max((g.layer["max_m"] for g in self.grids if g.layer["max_m"] is not None), default=0.)
        self.images = []
        for i, data in enumerate(self.arrays):
            if i == 2:
                span = self.limit or 0.
                rgb = colors(data, -span, span, delta=True)
            else:
                rgb = colors(data, self.low, self.high)
            self.images.append(QImage(rgb.data, w, h, w*3, QImage.Format_RGB888).copy())
        self.cache = key

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            p.fillRect(self.rect(), QColor("#101c25"))
            p.setPen(QColor("#dbe9f1"))
            if not self.extent:
                p.drawText(self.rect(), Qt.AlignCenter, "두 지형의 위치와 공통 범위를 확인하세요")
                return
            rects = self.panels()
            self._images(rects[0])
            p.setRenderHint(QPainter.Antialiasing)
            for i, (rect, title) in enumerate(zip(rects, ("첫 판", "둘째 판", "높이차     둘째 - 첫째"))):
                p.setPen(QColor("#dae9ee"))
                p.drawText(rect.left()+12, 21, title)
                p.drawImage(rect, self.images[i])
                legend = f"{self.low:.2f} ~ {self.high:.2f} m"
                if i == 2:
                    legend = ("공통 유효점 없음" if self.limit is None else
                              f"파랑 -{self.limit:.3f}   /   주황 +{self.limit:.3f} m" if self.limit else "높이차 0 m")
                p.drawText(QRect(rect.left(), rect.bottom()+1, rect.width(), 31), Qt.AlignCenter, legend)
                p.save()
                p.setClipRect(rect)
                self._markers(p, rect)
                p.restore()
        except (OSError, ValueError, RuntimeError) as exc:
            p.drawText(self.rect(), Qt.AlignCenter, "지형 파일 확인 필요  "+str(exc))
        finally:
            p.end()

    def _markers(self, p, rect):
        prev = None
        focus = None
        for item in self.station_points:
            pos = self.screen(item["e_m"], item["n_m"], rect)
            p.setPen(QPen(QColor("#152738"), 1.5))
            if prev is not None:
                p.drawLine(prev, pos)
            prev = pos
            if len(self.station_points) < 200:
                p.setBrush(QColor("#fa5c82" if item["reason"] else "#effffa"))
                p.drawEllipse(pos, 3, 3)
            if item["point"] == self.focus:
                focus = pos
        if focus is not None:
            p.setPen(QPen(QColor("#152738"), 2))
            p.setBrush(QColor("#ffe362"))
            p.drawEllipse(focus, 6, 6)
        if self.cursor_en:
            pos = self.screen(*self.cursor_en, rect)
            p.setPen(QPen(QColor("#061825"), 1, Qt.DashLine))
            p.drawLine(QPointF(rect.left(), pos.y()), QPointF(rect.right(), pos.y()))
            p.drawLine(QPointF(pos.x(), rect.top()), QPointF(pos.x(), rect.bottom()))


class MapView(QWidget):
    def __init__(self):
        super().__init__()
        body = QVBoxLayout(self)
        body.setContentsMargins(0, 4, 0, 0)
        row = QHBoxLayout()
        self.first, self.second = QComboBox(), QComboBox()
        self.maps = Maps()
        self.position = label("", "value")
        self.position.setWordWrap(True)
        self.point = label("", "accent")
        self.point.setWordWrap(True)
        self.maps.location.connect(self.position.setText)
        self.maps.selected.connect(self.highlight)
        for text, box in (("첫 판", self.first), ("둘째 판", self.second)):
            row.addWidget(label(text, "muted"))
            box.setMinimumWidth(90)
            box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            row.addWidget(box, 1)
            box.currentIndexChanged.connect(self.change)
        row.addWidget(button("전체", "fit-to-screen-outline", lambda: self.maps.fit()))
        self.fit_station = button("측선 확대", "magnify-plus-outline", lambda: self.maps.fit(self.maps.station_points))
        row.addWidget(self.fit_station)
        body.addLayout(row)
        body.addWidget(self.maps, 1)
        body.addWidget(self.point)
        body.addWidget(self.position)
        self.reset()

    def reset(self):
        self.layers = []
        self.maps.grids = ()
        self.maps.station_points = []
        self.maps.images = self.maps.arrays = []
        self.maps.extent = self.maps.cache = self.maps.focus = None
        self.maps.cursor_en = self.maps.anchor = None
        self.position.clear()
        self.point.clear()
        self.maps.update()
        self.by_point = defaultdict(dict)
        self.first.clear()
        self.second.clear()

    def load(self, folder, record):
        self.reset()
        if len(record["layers"]) < 2:
            return
        self.folder = folder
        for p in record["profiles"]:
            self.by_point[layer_key(p)][p["point"]] = p
        for layer in record["layers"]:
            self.first.addItem(layer_title(layer))
            self.second.addItem(layer_title(layer))
        self.layers = record["layers"]
        self.fit_station.setVisible(bool(record["profiles"]))
        self.pick(0)

    def pick(self, index):
        if not self.layers:
            return
        selected = self.layers[index]
        candidates = [(abs(layer["cell_m"]-selected["cell_m"]), j)
                      for j, layer in enumerate(self.layers) if layer["run"] != selected["run"]]
        other = min(candidates)[1] if candidates else (index+1) % len(self.layers)
        # 측점 표에서 판을 바꿔도 같은 두 지형의 차이 부호를 유지한다.
        index, other = sorted((index, other))
        for box, idx in ((self.first, index), (self.second, other)):
            box.blockSignals(True)
            box.setCurrentIndex(idx)
            box.blockSignals(False)
        self.change()

    def change(self):
        if not self.layers:
            return
        first, second = self.first.currentIndex(), self.second.currentIndex()
        if first == second:
            self.maps.extent = self.maps.cache = None
            self.maps.update()
            self.position.setText("서로 다른 두 지형을 선택하세요.")
            self.point.clear()
            return
        self.maps.display(self.folder, self.layers[first], self.layers[second])
        self.highlight(self.maps.focus)
        self.position.setText("휠로 확대 · 끌어서 이동 · 측선의 점을 눌러 실측값 확인 · 회색은 자료 없음")

    def highlight(self, name):
        self.maps.focus = name
        self.maps.update()
        if not self.maps.extent:
            self.point.clear()
            return
        if not name or not self.layers:
            self.point.setText("각 지형은 같은 표고 색 범위를 사용합니다. 차이 색은 현재 화면의 최대 절댓값 기준입니다.")
            return
        lines = []
        for box in (self.first, self.second):
            item = self.by_point[layer_key(self.layers[box.currentIndex()])][name]
            lines.append(f"{_reading(item['terrain_m'])} (차 {_reading(item['dz_m'])})")
        self.point.setText(f"{item['station']}   {name}   {item['surface']}    실측 {item['survey_m']:.3f} m     |     "
                           f"첫 판 {lines[0]}    둘째 판 {lines[1]} m")

    def set_station(self, points, focus):
        self.maps.station_points = points
        self.highlight(focus)

    def showEvent(self, event):
        super().showEvent(event)
        self.maps.fit()
