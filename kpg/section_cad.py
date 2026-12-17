"""횡단에서 한 명령씩 실행한다. 사용자요소와 수량에 연결된 반폭 편집을 분리한다."""
from math import hypot

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPen

from .section_lines import replace_lines


def distance_to_segment(p, a, b):
    ab = b - a
    length2 = QPointF.dotProduct(ab, ab)
    t = max(0., min(1., QPointF.dotProduct(p - a, ab)/length2)) if length2 else 0.
    delta = p - (a + ab*t)
    return hypot(delta.x(), delta.y())


class SectionCad:
    def __init__(self, bar, view):
        self.bar = bar
        self.view = view
        self.ed = bar.ed
        self.command = None
        self.current = None

    def begin(self, command):
        v = self.view
        if v.focus_plot != 2 or not v._row or v._overlay or not v.isEnabled():
            self.ed._message("횡단에서 중첩을 끄고 편집할 측점을 선택하세요.", True)
            return
        if command == "width" and not v._anchors(2):
            self.bar.adjust_width()
            return
        v._cancel()
        self.command = command
        self.current = None
        self.points = []
        self.picks = set()
        self.selecting = command in ("move", "copy")
        self.lines = v._row.get("cad_lines", [])
        self.side = None
        self.width_text = ""
        v.setFocus()
        v.setCursor(Qt.CrossCursor)
        self.prompt()

    def prompt(self):
        if self.selecting:
            text = f"도형 선택   사용자요소 {len(self.picks)}개 선택   |   Enter 선택 완료"
        elif self.command == "line":
            text = "다음점   |   U 한 점 취소   C 닫기   Enter 완료" if self.points else "선   |   시작점"
        elif self.command == "width":
            text = "계획선만 수정   |   반폭 끝점 선택"
            if self.side:
                text = ("좌" if self.side == "left" else "우") + "측 이동점 또는 반폭(m) 입력 후 Enter"
                text += "   " + self.width_text
        elif self.command == "distance":
            text = "거리 계산   |   " + ("끝점" if self.points else "시작점")
        else:
            text = ("도형 이동" if self.command == "move" else "도형 복사") + ("   |   이동점" if self.points else "   |   기준점")
        self.ed._message(text + "   |   Esc 취소")

    def reset(self):
        self.command = self.current = None
        self.view.unsetCursor()
        self.view.update()
        self.bar.return_to_road()

    def cancel(self):
        self.reset()
        self.ed._message("명령 취소   |   편집 전 상태 유지")

    def finish(self):
        if self.command == "width" and self.side and self.width_text:
            if self.width_text == "." or float(self.width_text) <= 0:
                self.ed._message("반폭은 0보다 커야 합니다. Backspace 수정   |   Esc 취소", True)
                return
            self.set_width(float(self.width_text))
            return
        if self.selecting:
            if self.picks:
                self.selecting = False
                self.prompt()
            return
        if self.command == "line" and len(self.points) > 1:
            self.commit(self.lines + [[a, b] for a, b in zip(self.points, self.points[1:])])
        else:
            self.cancel()

    def commit(self, lines):
        new = replace_lines(self.ed.state, self.view._row, lines)
        self.reset()
        self.ed._change(new)

    def set_width(self, width):
        self.reset()
        self.ed._width(self.side, width)

    def key(self, key):
        if key == Qt.Key_Escape:
            self.cancel()
        elif key in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.finish()
        elif self.command == "width" and self.side:
            if key == Qt.Key_Backspace:
                self.width_text = self.width_text[:-1]
            elif key == Qt.Key_Period and "." not in self.width_text:
                self.width_text += "."
            elif Qt.Key_0 <= key <= Qt.Key_9:
                if len(self.width_text.partition(".")[2]) >= 3 or len(self.width_text) >= 12:
                    self.ed._message("반폭은 소수 세 자리까지 입력하세요. Backspace 수정   |   Esc 취소", True)
                    return
                self.width_text += str(key-Qt.Key_0)
            self.prompt()
            self.view.update()
        elif self.command == "line" and key == Qt.Key_U and self.points:
            self.points.pop()
            self.prompt()
            self.view.update()
        elif self.command == "line" and key == Qt.Key_C and len(self.points) > 2:
            if self.points[-1] != self.points[0]:
                self.points.append(self.points[0])
            self.finish()

    def coordinate(self, pos):
        v = self.view
        plot = v._plot(2)
        if not plot.rect.contains(pos):
            return None
        x = plot.x + (pos.x() - plot.rect.center().x())/plot.sx
        y = plot.y - (pos.y() - plot.rect.center().y())/plot.sy
        if self.bar.snap.isChecked():
            candidates = [p for line in self.lines for p in line] + self.points
            for name in ("ground", "surface", "design"):
                candidates.extend(v._row.get(name) or ())
            def distance(point):
                d = plot.point(*point) - pos
                return hypot(d.x(), d.y())
            if candidates:
                point = min(candidates, key=distance)
                if distance(point) <= 8:
                    x, y = point
        if self.points and self.bar.ortho.isChecked():
            x0, y0 = self.points[-1]
            if abs(x-x0)*plot.sx >= abs(y-y0)*plot.sy:
                y = y0
            else:
                x = x0
        return [round(x, 6), round(y, 6)]

    def translated(self, dest):
        x, y = self.points[0]
        return [[[round(a+dest[0]-x, 6), round(b+dest[1]-y, 6)] for a, b in line]
                if i in self.picks else line for i, line in enumerate(self.lines)]

    def click(self, pos):
        point = self.coordinate(pos)
        if point is None:
            return
        v = self.view
        if self.command == "width":
            if not self.side:
                hit = v._hit(pos)
                if hit:
                    self.side = hit[1]
            elif not self.width_text and ((self.side == "left" and point[0] < 0)
                                          or (self.side == "right" and point[0] > 0)):
                self.set_width(abs(point[0]))
                return
        elif self.selecting:
            plot = v._plot(2)
            distance, i = min(((distance_to_segment(pos, plot.point(*a), plot.point(*b)), i)
                               for i, (a, b) in enumerate(self.lines)), default=(10., -1))
            if distance < 8:
                self.picks.symmetric_difference_update({i})
        elif not self.points or self.command == "line":
            if not self.points or point != self.points[-1]:
                self.points.append(point)
        elif self.command == "distance":
            dx, dy = (b-a for a, b in zip(self.points[0], point))
            self.reset()
            self.ed._message(f"거리 {hypot(dx, dy):.3f} m   |   수평차 {dx:+.3f} m   표고차 {dy:+.3f} m")
            return
        elif point != self.points[0]:
            moved = self.translated(point)
            if self.command == "copy":
                moved = self.lines + [moved[i] for i in sorted(self.picks)]
            self.commit(moved)
            return
        self.prompt()
        v.update()

    def draw(self, painter, plot):
        def line(a, b, color, dashed=False):
            painter.setPen(QPen(QColor(color), 2, Qt.DashLine if dashed else Qt.SolidLine))
            painter.drawLine(plot.point(*a), plot.point(*b))
        if self.view._overlay:
            return
        for i, (a, b) in enumerate(self.view._row.get("cad_lines", [])):
            selected = self.command and i in self.picks
            line(a, b, "#ffdc66" if selected else "#ff6565", selected)
        if not self.command:
            return
        for a, b in zip(self.points, self.points[1:]):
            line(a, b, "#ff6565")
        dest = self.current
        if self.side and self.width_text:
            value = float(self.width_text) if self.width_text != "." else 0.
            if value:
                dest = [value if self.side == "right" else -value, self.view._row["design_z_m"]]
        if dest is None:
            return
        point = plot.point(*dest)
        painter.setPen(QPen(QColor("#afe7ff"), 1))
        for d in (QPointF(16, 0), QPointF(0, 16)):
            painter.drawLine(point-d, point+d)
        if self.points:
            line(self.points[-1], dest, "#ffdc66", True)
            if self.picks:
                moved = self.translated(dest)
                for i in self.picks:
                    line(*moved[i], "#ffdc66", True)
        if self.side:
            self.view._preview(painter, plot, (2, self.side, *dest))
        painter.setPen(QColor("#d2f1ff"))
        painter.drawText(plot.rect.topLeft()+QPointF(6, 17), f"X {dest[0]:+.3f}    Z {dest[1]:.3f} m")
