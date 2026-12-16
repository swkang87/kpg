"""횡단계획 토공계산 화면. 계산 폭과 입력 지반의 연장부, 파일·계산을 구분한다."""
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from .design_views import _Plot, _bounds, _path, _points, _text
from .mass_review_page import legend

CYAN = "#5de1ed"
COLORS = ("#ff716a", "#71df9e", "#ffc960", "#ef98cc", "#c6afff")


class SectionChart(QWidget):
    lines = ()
    row = None
    compare = False
    pending = False

    def set_section(self, row, previous=None):
        self.row = row
        self.lines = legend(row, previous) if row else ()
        self.update()

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor("#101c26"))
            if not self.row:
                return
            p.setRenderHint(QPainter.Antialiasing)
            r = self.row
            value_width = 209 if self.compare else 0
            w, h = self.width()-value_width, self.height()
            rect = QRectF(62, 44, w-80, h-76)
            lines = self.lines
            extra = r.get("full_ground", [])
            full = r.get("full_design", [])
            points = _points([pt for _, pts, *_ in lines for pt in pts] + list(extra) + list(full))
            plot = _Plot.fit(rect, _bounds(points), equal=True)
            plot.axes(p)
            names = {"토공선": 0, "원지반": 1, "입력 지반": 1, "철거 후": 2, "리핑암": 3, "발파암": 4}
            if extra:
                plot.line(p, _path(extra), "#529b73", 1.4, True)
                plot.line(p, _path(full), "#8f5e5e", 1.3, True)
            for name, pts, _, dash in reversed(lines):
                color = COLORS[names[name]] if name in names else "#bacbd8"
                plot.line(p, _path(pts), color, 2.2, dash)
            pos = 10
            for name, _, _, _ in lines:
                color = COLORS[names[name]] if name in names else "#bacbd8"
                _text(p, pos, 13, name, color, 12, bold=True)
                pos += p.fontMetrics().horizontalAdvance(name) + 13
            left, right = r["design"][0], r["design"][-1]
            for key, end, title in (("left", left, "좌"), ("right", right, "우")):
                pt = plot.point(*end)
                p.setPen(QPen(QColor(CYAN), 1.5, Qt.DashLine))
                p.drawLine(QPointF(pt.x(), 43), QPointF(pt.x(), rect.bottom()))
                p.setBrush(QColor(CYAN))
                p.drawEllipse(pt, 3, 3)
                kind = "지정" if key in r.get("earthwork_limit", {}) else "계산 끝"
                x = min(w/2-65, pt.x()) if key == "left" else max(w/2+65, pt.x())
                _text(p, max(70, min(w-70, x)), 33, f"{title} {kind}  {abs(end[0]):.3f} m",
                      CYAN, 12, center=True, bold=True)
            if self.compare:
                self._values(p, w)

    def _values(self, p, x):
        p.fillRect(QRectF(x, 0, 209, self.height()), QColor("#08131b"))
        for i, (name, key) in enumerate((("항목", None), ("토사", "soil"), ("리핑", "ripping"),
                                         ("발파", "blasting"), ("노상", "subgrade"), ("노체", "embankment"))):
            row = self.row
            y = 16 + i*24
            color = "#f3fbff" if not i else "#70e7dc" if i == 1 else "#c9d9e5"
            _text(p, x+9, y, name, color, 13, bold=i <= 1)
            for dx, field, title in ((131, "area_m2", "예정" if self.pending else "파일"), (201, "auto_m2", "계산")):
                text = title if not key else f"{row[field][key]:.2f}"
                changed = key and row["area_m2"][key] != row["auto_m2"][key]
                _text(p, x+dx, y, text, "#ffce6f" if changed else color, 14, right=True, bold=i <= 1)
        note = "저장 전 채택 예정값" if self.pending else "파일은 채택값"
        _text(p, x+9, 158, "단위 ㎡    ·    "+note, "#a9c4d2", 12)
