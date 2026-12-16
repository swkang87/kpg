"""도로 설계의 평면선형 계획. 적용 전에는 호출한 설계와 지형을 바꾸지 않는다."""
from PySide6.QtCore import Qt, QPointF
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget, QSizePolicy

from designcore.alignment import build_alignment
from .design_alignment import _stations
from .design_forms import PlanIPs, _Field, _action, _hint
from .desktop_widgets import label


def trace(line):
    marks = [line.start_sta_m]
    for curve in line.curves:
        marks.append(curve.bc_m)
        marks.extend(curve.bc_m+(curve.ec_m-curve.bc_m)*i/32 for i in range(1, 32))
        marks.append(curve.ec_m)
    marks.append(line.end_sta_m)
    return [(p.e_m, p.n_m) for p in map(line.at, marks)]


class Sketch(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(300, 220)
        self.ips = self.path = []

    def paintEvent(self, event):
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(self.rect(), QColor("#11222f"))
            p.setPen(QColor("#99baca"))
            p.drawText(14, 23, "N ↑      E →")
            if not self.path:
                p.drawText(self.rect(), Qt.AlignCenter, "시점과 종점 좌표를 입력하세요.")
                return
            a, b = zip(*self.ips)
            x, y = (max(a)+min(a))/2, (max(b)+min(b))/2
            scale = min((self.width()-110)/max(.01, max(a)-min(a)),
                        (self.height()-110)/max(.01, max(b)-min(b)))

            def point(xx, yy):
                return QPointF(self.width()/2+(xx-x)*scale, self.height()/2-(yy-y)*scale)

            p.setPen(QPen(QColor("#91adbf"), 1.3, Qt.DashLine))
            p.drawPolyline(QPolygonF([point(*r) for r in self.ips]))
            p.setPen(QPen(QColor("#51e0c3"), 3))
            p.drawPolyline(QPolygonF([point(*r) for r in self.path]))
            p.setPen(QColor("#ffda87"))
            for i, pos in enumerate(self.ips):
                v = point(*pos)
                p.drawEllipse(v, 4, 4)
                p.drawText(v+QPointF(5, -8), "BP" if not i else "EP" if i == len(self.ips)-1 else f"IP{i}")


class PlanDialog(QDialog):
    def __init__(self, parent, plan, interval):
        super().__init__(parent)
        self.setWindowTitle("평면선형 계획")
        self.setStyleSheet("""
            QTableWidget {background:#17252f; color:#f1f6fa; gridline-color:#394e5c;
                          selection-background-color:#206962; selection-color:white;}
            QHeaderView, QTableCornerButton::section {background:#20313d; border:0;}
            QHeaderView::section {background:#2c414f; color:#d9edf8; padding:6px; border:0;}
            QTableWidget QLineEdit {background:#10202d; color:white; padding:0; border:1px solid #57decd;}
            QTableWidget::item {padding-left:5px;}
        """)
        self.resize(880, 480)
        self.plan = None
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        layout.addLayout(header)
        header.addWidget(label("평면선형 계획", "title"))
        header.addStretch()
        self.start = _Field("시점 누가거리", plan.get("start_sta_m", 0))
        self.interval = _Field("측점 간격", interval)
        for title, field in (("시점 (m)", self.start), ("정체인 간격 (m)", self.interval)):
            header.addWidget(label(title))
            field.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            field.setFixedWidth(105)
            header.addWidget(field)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        self.ips = PlanIPs()
        from .road_workspace import PAPER
        self.ips.table.setStyleSheet(PAPER)
        self.ips.table.verticalHeader().setMinimumWidth(60)
        self.ips.table.verticalHeader().setDefaultSectionSize(36)
        self.ips.shortcuts()
        self.ips.load(plan.get("ips") or [{}, {}])
        body.addWidget(self.ips, 5)
        self.sketch = Sketch()
        body.addWidget(self.sketch, 4)
        layout.addWidget(_hint("X는 북쪽, Y는 동쪽입니다. 꺾이는 교점에 R을 넣으세요. IP 삽입 Ctrl+N, 삭제 Ctrl+Y"))
        self.info = _hint("")
        self.info.setMinimumHeight(48)
        layout.addWidget(self.info)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.reverse = _action("진행 방향 반전", self.flip)
        bottom.addWidget(self.reverse)
        bottom.addStretch()
        bottom.addWidget(_action("취소", self.reject))
        self.apply = _action("적용", self.accept)
        self.apply.setObjectName("primary")
        bottom.addWidget(self.apply)
        self.start.textChanged.connect(self.refresh)
        self.interval.textChanged.connect(self.refresh)
        self.ips.edited.connect(self.refresh)
        self.refresh()

    def refresh(self):
        self.plan = None
        self.sketch.path = []
        try:
            ips = self.ips.values()
            step = self.interval.value()
            start = self.start.value()
            if step <= 0 or start < 0:
                raise ValueError("시점은 0 이상, 정체인 간격은 0보다 커야 합니다.")
            line = build_alignment(ips, start)
            count = len(_stations(line, step))
            self.sketch.ips = [(r["e_m"], r["n_m"]) for r in ips]
            self.sketch.path = trace(line)
            self.plan = dict(ips=ips, start_sta_m=start, station_interval_m=step)
            extra = ""
            if line.curves:
                c = line.curves[0]
                extra = f"   /   첫 곡선 BC {c.bc_m:.3f}   EC {c.ec_m:.3f} m"
            self.info.setText(f"연장 {line.end_sta_m-start:,.3f} m   /   종점 {line.end_sta_m:,.3f} m"
                              f"   /   측점 {count}개   /   원곡선 {len(line.curves)}개"+extra)
        except (ValueError, ArithmeticError) as exc:
            self.info.setText(str(exc))
        self.apply.setEnabled(self.plan is not None)
        self.reverse.setEnabled(self.plan is not None)
        self.sketch.update()

    def flip(self):
        self.ips.load(self.ips.values()[::-1])
        self.refresh()
        if self.plan:
            self.info.setText(self.info.text()+"\n새 진행 방향을 기준으로 시종점 계획고와 좌우 반폭을 확인하세요.")

    def accept(self):
        self.refresh()
        if self.plan is not None:
            super().accept()
