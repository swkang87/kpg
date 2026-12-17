"""독립 CAD 화면. 모델 공간에서 작도하고 화면 픽셀로 선택한다."""
from math import atan2, degrees, dist, hypot, isfinite
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget
from ezdxf.colors import aci2rgb

from .cad_drawing import Shape, arc3
from .cad_edit import OPERATIONS, closest, modified, transform
from .section_cad import distance_to_segment


def parse_point(text, origin=None):
    relative = text.startswith("@")
    if relative and origin is None:
        raise ValueError("상대좌표를 사용할 기준점이 없습니다.")
    try:
        x, y = (float(n) for n in text.removeprefix("@").split(","))
    except ValueError:
        raise ValueError("좌표를 X,Y 또는 @거리X,거리Y로 입력하세요.") from None
    if relative:
        x, y = x+origin[0], y+origin[1]
    if not isfinite(x) or not isfinite(y):
        raise ValueError("좌표를 확인하세요.")
    return x, y


def path_of(obj, project, zoom):
    path = QPainterPath()
    if obj.radius:
        r = obj.radius * zoom
        p = project(obj.points[0])
        box = QRectF(p.x()-r, p.y()-r, 2*r, 2*r)
        if obj.kind == "CIRCLE":
            path.addEllipse(box)
        else:
            path.arcMoveTo(box, obj.start)
            path.arcTo(box, obj.start, obj.sweep)
    else:
        path.moveTo(project(obj.points[0]))
        for point in obj.points[1:]:
            path.lineTo(project(point))
        if obj.closed:
            path.closeSubpath()
    return path


class CadCanvas(QWidget):
    message = Signal(str)
    coords = Signal(str)
    changed = Signal()
    typed = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMouseTracking(True)
        self.setCursor(Qt.BlankCursor)
        self.setMinimumSize(540, 310)
        self.setAccessibleName("CAD 모델 공간")
        self.model = None
        self.layer = "0"
        self.zoom = 1.
        self.cx = self.cy = 0.
        self.mouse = self.pan = None
        self.selected = set()
        self.snap = "해제"
        self.ortho = False
        self.reset()

    def load(self, drawing):
        self.model = drawing
        self.layer = "0"
        self.reset()
        self.fit()

    def reset(self, command=""):
        self.command = command
        self.pending = ""
        self.points = []
        self.corner = None
        self.method = ""
        self.diameter = False
        self.multi = False
        self.copies = []
        self.selected.clear()
        self.update()

    def start(self, command):
        if self.model.issues and command not in ("select", "distance"):
            self.message.emit("미지원 객체가 있어 읽기만 가능합니다.")
            return
        if command in OPERATIONS:
            picked = self.selected.copy()
            self.reset(command if picked and command != "erase" else "select")
            self.selected = picked
            if self.command == "select":
                self.pending = command
        else:
            self.reset(command)
        self.setFocus()
        self.prompt()

    def prompt(self):
        name = self.command
        n = len(self.points)
        if name in ("line", "pline"):
            msg = ("선" if name == "line" else "연결선") + ("   시작점" if not n else "   다음점 / 취소(U) / 닫기(C) / Enter 완료")
        elif name == "circle":
            msg = "원   중심점" if not n else ("지름" if self.diameter else "반지름 / 지름(D)")
        elif name == "arc":
            msg = "호   " + ("시작점", "두 번째 점", "끝점")[n]
        elif name == "distance":
            msg = "거리 계산   " + ("끝점" if n else "시작점")
        elif name == "copy":
            if self.multi:
                msg = "다중복사   " + (f"복사점   {len(self.copies)}개 미리보기 / Enter 완료 / Esc 취소" if n else "기준점")
            else:
                msg = "도형 복사   " + ("복사점" if n else "다중복사(M) / 기준점")
        elif name in OPERATIONS:
            msg = OPERATIONS[name] + "   " + (dict(copy="복사점", move="이동점", rotate="회전각(도)", scale="축척").get(name)
                                           if n else "기준점")
        elif self.corner is not None:
            msg = "반대쪽 모서리"
        elif self.method:
            msg = ("창(W)" if self.method == "W" else "창걸침(C)") + "   첫 번째 점"
        else:
            msg = f"도형 선택   {len(self.selected)}개   |   창(W) / 창걸침(C) / 전체(ALL)"
        if self.pending:
            msg = OPERATIONS[self.pending] + "   " + msg + "   Enter 확정"
        self.message.emit(msg)
        self.changed.emit()
        self.update()

    def project(self, point):
        return QPointF(self.width()/2+(point[0]-self.cx)*self.zoom,
                       self.height()/2-(point[1]-self.cy)*self.zoom)

    def world(self, point):
        return (self.cx+(point.x()-self.width()/2)/self.zoom,
                self.cy-(point.y()-self.height()/2)/self.zoom)

    def visible(self):
        return ((i, o) for i, o in enumerate(self.model.objects) if o.layer not in self.model.hidden)

    def fit(self):
        coords = [p for _, o in self.visible() for p in o.vertices()]
        x, y = zip(*(coords or [(0., 0.), (100., 60.)]))
        self.cx, self.cy = (min(x)+max(x))/2, (min(y)+max(y))/2
        self.zoom = min((self.width()-88)/max(max(x)-min(x), .01),
                        (self.height()-80)/max(max(y)-min(y), .01))
        self.update()

    def wheelEvent(self, event):
        a = self.world(event.position())
        self.zoom = min(1e7, max(1e-7, self.zoom*1.25**(event.angleDelta().y()/120)))
        b = self.world(event.position())
        self.cx += a[0]-b[0]
        self.cy += a[1]-b[1]
        self.mouse = event.position()
        self.update()

    def hit(self, pos):
        x, y = self.world(pos)
        best, picked = 7., None
        for i, obj in self.visible():
            if obj.radius:
                a, b = obj.points[0]
                angle = degrees(atan2(y-b, x-a))
                d = abs(hypot(x-a, y-b)-obj.radius)*self.zoom
                if (angle-obj.start) % 360 > obj.sweep:
                    d = min(dist((x, y), p)*self.zoom for p in obj.vertices()[:2])
            elif obj.kind == "TEXT":
                d = dist((x, y), obj.points[0])*self.zoom
            else:
                d = min(distance_to_segment(pos, self.project(a), self.project(b)) for a, b in obj.segments())
            if d <= best:
                picked, best = i, d
        return picked

    def window_select(self, end):
        crossing = self.method == "C" or (not self.method and end.x() < self.corner.x())
        box = QRectF(self.corner, end).normalized()
        for i, obj in self.visible():
            vertices = [self.project(p) for p in obj.vertices()]
            inside = all(box.contains(p) for p in vertices)
            if crossing and not inside:
                if obj.radius:
                    # 선의 윤곽만 교차 판정한다. 원 안 빈 곳은 선택하지 않는다.
                    from PySide6.QtGui import QPainterPathStroker
                    stroke = QPainterPathStroker()
                    stroke.setWidth(1.)
                    inside = stroke.createStroke(path_of(obj, self.project, self.zoom)).intersects(box)
                else:
                    inside = any(box.contains(p) for p in vertices) or any(
                        box.intersects(QRectF(self.project(a), self.project(b)).normalized().adjusted(-1,-1,1,1))
                        and self._intersects(box, self.project(a), self.project(b)) for a, b in obj.segments())
            if inside:
                self.selected.add(i)
        self.corner = None
        self.method = ""

    @staticmethod
    def _intersects(box, a, b):
        from PySide6.QtCore import QLineF
        corners = (box.topLeft(), box.topRight(), box.bottomRight(), box.bottomLeft(), box.topLeft())
        line = QLineF(a, b)
        return any(line.intersects(QLineF(p, q))[0] == QLineF.BoundedIntersection
                   for p, q in zip(corners, corners[1:]))

    def select_at(self, pos):
        if self.corner is not None:
            self.window_select(pos)
        else:
            hit = None if self.method else self.hit(pos)
            if hit is None:
                self.corner = pos
            else:
                self.selected.symmetric_difference_update({hit})
        self.prompt()

    def commit(self, objects):
        self.model.change(objects)
        self.reset()
        self.changed.emit()
        self.message.emit("명령 완료")

    def add(self, shapes):
        if self.layer in self.model.locked:
            raise ValueError("현재 도면층은 잠겨 있습니다.")
        self.commit(self.model.objects+tuple(shapes))

    def finish(self, close=False):
        if self.command in ("line", "pline") and len(self.points) >= 2:
            points = tuple(self.points)
            if close and len(points) < 3:
                raise ValueError("닫기에는 세 점 이상이 필요합니다.")
            if self.command == "pline":
                self.add([Shape("LWPOLYLINE", points, self.layer, closed=close)])
            else:
                if close and points[-1] != points[0]:
                    points += (points[0],)
                self.add([Shape("LINE", (p, q), self.layer) for p, q in zip(points, points[1:])])
        elif self.command == "select":
            if self.pending:
                if not self.selected or self.corner is not None:
                    raise ValueError("선택을 완료하거나 Esc로 취소하세요.")
                if self.pending == "erase":
                    self.commit(modified(self.model, self.selected, "erase"))
                else:
                    self.start(self.pending)
                return
            self.command, self.corner, self.method = "", None, ""
            self.prompt()
        elif self.multi and self.copies:
            self.commit(self.model.objects + tuple(self.copies))
        else:
            self.cancel()

    def cancel(self):
        self.reset()
        self.message.emit("명령 취소")
        self.changed.emit()

    def cursor_point(self, pos):
        p = self.world(pos)
        if self.command in ("", "select"):
            return p, False
        found = closest(self.visible(), self.snap, p, 11/self.zoom)
        if found is not None:
            return found, True
        if self.ortho and self.points and self.command not in ("arc", "rotate", "scale"):
            x, y = self.points[-1]
            p = (p[0], y) if abs(p[0]-x) >= abs(p[1]-y) else (x, p[1])
        return p, False

    def apply_edit(self, value):
        changed = modified(self.model, self.selected, self.command, self.points[0], value)
        if self.multi:
            self.copies.extend(changed[len(self.model.objects):])
            self.prompt()
        else:
            self.commit(changed)

    def accept_point(self, p):
        if self.points and self.command in ("rotate", "scale"):
            raise ValueError("명령행에 회전각 또는 축척을 입력하세요.")
        if self.points and self.points[-1] == p:
            raise ValueError("직전 점과 다른 위치를 지정하세요.")
        if self.command in ("move", "copy") and self.points:
            self.apply_edit(p)
        elif self.command == "circle" and self.points:
            self.add([Shape("CIRCLE", (self.points[0],), self.layer, radius=dist(self.points[0], p))])
        elif self.command == "arc" and len(self.points) == 2:
            self.add([arc3(*self.points, p, self.layer)])
        elif self.command == "distance" and self.points:
            value = dist(self.points[0], p)
            self.reset()
            self.message.emit(f"거리 {value:.6f}   {self.model.unit}")
        else:
            self.points.append(p)
            self.prompt()

    def submit(self, text):
        cmd = text.strip().upper()
        if not cmd:
            self.finish()
        elif self.command == "copy" and not self.points and cmd == "M":
            self.multi = True
            self.prompt()
        elif self.command in ("rotate", "scale") and self.points:
            self.apply_edit(float(cmd))
        elif self.command in ("line", "pline") and cmd in ("U", "C"):
            if cmd == "C":
                self.finish(True)
            elif self.points:
                self.points.pop()
                self.prompt()
        elif self.command == "circle" and self.points and "," not in cmd:
            if cmd == "D":
                self.diameter = True
                self.prompt()
            else:
                self.add([Shape("CIRCLE", (self.points[0],), self.layer,
                                radius=float(cmd)/(2 if self.diameter else 1))])
        elif not self.command or self.command == "select":
            if cmd == "ALL":
                self.selected = {i for i, _ in self.visible()}
            elif cmd in ("W", "C"):
                self.method = cmd
                self.corner = None
            else:
                raise ValueError("창(W), 창걸침(C), 전체(ALL) 중 하나를 선택하세요.")
            self.prompt()
        else:
            self.accept_point(parse_point(cmd, self.points[-1] if self.points else None))

    def mousePressEvent(self, e):
        self.setFocus()
        try:
            if e.button() == Qt.MiddleButton:
                self.pan = e.position()
            elif e.button() == Qt.RightButton:
                self.finish()
            elif e.button() == Qt.LeftButton:
                if self.command in ("", "select"):
                    self.select_at(e.position())
                else:
                    self.accept_point(self.cursor_point(e.position())[0])
        except (ValueError, ArithmeticError) as exc:
            self.message.emit(str(exc))

    def mouseMoveEvent(self, e):
        self.mouse = pos = e.position()
        if self.pan is not None:
            self.cx -= (pos.x()-self.pan.x())/self.zoom
            self.cy += (pos.y()-self.pan.y())/self.zoom
            self.pan = pos
        (x, y), _ = self.cursor_point(pos)
        self.coords.emit(f"X {x:.4f}     Y {y:.4f}")
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self.pan = None

    def leaveEvent(self, e):
        self.mouse = None
        self.update()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.cancel()
        elif e.key() == Qt.Key_Delete and self.command in ("", "select") and not self.pending:
            self.start("erase")
        elif e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space):
            self.typed.emit("")
        elif e.text() and e.text().isprintable():
            self.typed.emit(e.text())
        else:
            super().keyPressEvent(e)

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.fillRect(self.rect(), QColor("#080e16"))
            if not self.model:
                return
            p.setRenderHint(QPainter.Antialiasing)
            for i, obj in self.visible():
                aci = self.model.layers.get(obj.layer, 7) if obj.color in (0, 256) else obj.color
                color = QColor("#72e2ff") if i in self.selected else QColor(*aci2rgb(aci))
                p.setPen(QPen(color, 2 if i in self.selected else 1.4,
                              Qt.DashLine if i in self.selected else Qt.SolidLine))
                if obj.kind == "TEXT":
                    p.save()
                    p.translate(self.project(obj.points[0]))
                    p.rotate(-obj.start)
                    font = QFont("Malgun Gothic")
                    font.setPixelSize(max(1, min(800, int(obj.height*self.zoom))))
                    p.setFont(font)
                    p.drawText(QPointF(0, 0), obj.text)
                    p.restore()
                else:
                    p.drawPath(path_of(obj, self.project, self.zoom))
                if i in self.selected:
                    for v in obj.vertices():
                        point = self.project(v)
                        p.fillRect(QRectF(point.x()-3, point.y()-3, 6, 6), color)
            p.setPen(QPen(QColor("#ffd75c"), 1.3, Qt.DashLine))
            for obj in self.copies:
                p.drawPath(path_of(obj, self.project, self.zoom))
            if self.mouse is None:
                return
            world, snapped = self.cursor_point(self.mouse)
            m = self.project(world)
            p.setPen(QPen(QColor("#ffd75c"), 1.3, Qt.DashLine))
            if self.corner is not None:
                box = QRectF(self.corner, m).normalized()
                p.fillRect(box, QColor(26, 137, 201, 55))
                p.drawRect(box)
            elif self.points:
                if self.command in ("move", "copy"):
                    for i in self.selected:
                        obj = self.model.objects[i]
                        if obj.kind != "TEXT":
                            preview = transform(obj, self.command, self.points[0], world)
                            p.drawPath(path_of(preview, self.project, self.zoom))
                elif self.command == "circle":
                    r = dist(self.points[0], self.world(m))*self.zoom
                    p.drawEllipse(self.project(self.points[0]), r, r)
                elif self.command == "arc" and len(self.points) == 2:
                    try:
                        p.drawPath(path_of(arc3(*self.points, self.world(m)), self.project, self.zoom))
                    except (ValueError, ArithmeticError):
                        pass
                for a, b in zip(self.points, self.points[1:]):
                    p.drawLine(self.project(a), self.project(b))
                p.drawLine(self.project(self.points[-1]), m)
            if snapped:
                p.setPen(QPen(QColor("#33ff91"), 2))
                p.drawRect(QRectF(m.x()-7, m.y()-7, 14, 14))
            p.setPen(QColor("#daebfc"))
            p.drawRect(QRectF(m.x()-4, m.y()-4, 8, 8))
            for d in (QPointF(60, 0), QPointF(0, 60)):
                p.drawLine(m-d, m+d)
