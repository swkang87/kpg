"""도로 편집기의 측점별 종횡단 정보와 읽기 전용 미리보기."""
from math import atan2, degrees
from functools import lru_cache

from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QTableView, QVBoxLayout, QWidget)

from designcore.road import build_profile
from .design_section import edited_spec
from .road_plot import caption
from .road_workspace import PAPER

HEADINGS = ("측점", "누가거리", "지반고", "계획고", "종단구배", "절성고", "사면끝(좌)", "사면끝(우)",
            "용지끝(좌)", "용지끝(우)", "편경사(좌)\n차로", "편경사(우)\n차로", "편경사(좌)\n노견",
            "편경사(우)\n노견", "좌표(X)", "좌표(Y)", "방위각")
UNKNOWN = "미확인"


def azimuth(row):
    angle = degrees(atan2(row["tangent_e"], row["tangent_n"])) % 360
    minutes, seconds = divmod(round(angle * 360000) % 129600000, 6000)
    d, m = divmod(minutes, 60)
    return f"{d}-{m}-{seconds/100:.2f}"


def station_values(project, profile, row):
    spec = project["templates"][row["template"]]
    if "section_edit" in row:
        entry = dict(template=row["template"], values=row["section_edit"], planning=row.get("planning", {}))
        spec = edited_spec(project, entry, row["template"])

    def end(side, i):
        if (spec.get("edges", {}).get(side, {}).get("slope") and row["design"] and row["stripped"]
                and tuple(row["design"][i]) == tuple(row["stripped"][i])):
            return abs(row["design"][i][0])
        return None

    s, gh, fh = row["station_m"], row["ground_z_m"], row["design_z_m"]
    rates = (row["cross_detail"]["rates"] if "cross_detail" in row else
             (float(spec["left"]["slope_pct"]), float(spec["right"]["slope_pct"]), None, None))
    values = (s, gh, fh, profile.grade_pct(s), None if gh is None else fh-gh,
              end("left", 0), end("right", -1), None, None, *rates)
    return (caption(row), *(UNKNOWN if x is None else f"{x:.6f}" for x in values),
            f'{row["n_m"]:.5f}', f'{row["e_m"]:.5f}', azimuth(row))


class StationRows(QAbstractTableModel):
    def __init__(self, parent, project, rows):
        super().__init__(parent)
        self.rows = rows
        profile = build_profile(project["profile"])
        self.values = lru_cache(128)(lambda i: station_values(project, profile, rows[i]))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(HEADINGS)

    def headerData(self, section, orientation, role):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return HEADINGS[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.DisplayRole:
            return self.values(index.row())[index.column()]
        if role == Qt.TextAlignmentRole:
            return Qt.AlignRight | Qt.AlignVCenter
        if role == Qt.BackgroundRole and not index.column():
            return QColor("#fff7d6")


class Preview(QWidget):
    row = None

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#070e17"))
        if not self.row:
            return
        r = self.row
        ground = r.get("entered_ground") or r.get("full_ground") or r["ground"]
        lines = [(ground, "#60ef91"), (r["design"], "#ff6259")]
        if r["surface"] != r["design"]:
            lines.append((r["surface"], "#ffe075"))
        lines.extend((line, "#61e1f9") for line in r.get("cross_detail", {}).get("gutters", ()))
        points = [pt for line, _ in lines for pt in line]
        if not points:
            return
        half = max(abs(x) for x, _ in points)
        lo, hi = min(z for _, z in points), max(z for _, z in points)
        scale = min((self.width()-50)/max(2*half, .01), (self.height()-66)/max(hi-lo, .01))
        def pos(x, z):
            return QPointF(self.width()/2+x*scale, self.height()/2+((lo+hi)/2-z)*scale)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor("#55cde5"), 1, Qt.DashLine))
        p.drawLine(self.width()//2, 26, self.width()//2, self.height()-10)
        for line, color in lines:
            p.setPen(QPen(QColor(color), 2))
            p.drawPolyline(QPolygonF([pos(x, z) for x, z in line]))
        p.setPen(QColor("#ecf5ff"))
        p.drawText(14, 21, caption(r) + "    " + (r.get("issue") or ""))


class StationInfo(QDialog):
    def __init__(self, parent, project, rows, index):
        super().__init__(parent)
        self.setWindowTitle("측점 정보 다이얼로그")
        self.resize(1170, 685)
        self.setStyleSheet(PAPER + """
            QDialog {background:#f3f6f9;}
            QLabel {color:#153047; font-size:14px;}
            QPushButton {background:white; color:#143653; padding:7px; border:1px solid #92aabe;}
            QPushButton:default {background:#075c9e; color:white;}
        """)
        layout = QVBoxLayout(self)
        self.grid = grid = QTableView()
        grid.setModel(StationRows(grid, project, rows))
        grid.setAlternatingRowColors(True)
        grid.setSelectionMode(QAbstractItemView.SingleSelection)
        grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
        grid.verticalHeader().hide()
        grid.horizontalHeader().setDefaultSectionSize(108)
        grid.setColumnWidth(0, 155)
        for col in (14, 15):
            grid.setColumnWidth(col, 150)
        layout.addWidget(grid, 3)
        lower = QHBoxLayout()
        layout.addLayout(lower, 2)
        self.preview = Preview()
        self.preview.setMinimumSize(340, 175)
        lower.addWidget(self.preview, 1)
        side = QVBoxLayout()
        lower.addLayout(side)
        side.addWidget(QLabel("거리·표고  m    구배  %\nX 북  /  Y 동\n\n지반선  초록    토공선  빨강\n포장 상면  노랑 (다를 때)"))
        side.addWidget(QLabel("확인하면 선택한 횡단으로\n이동합니다.  Esc 취소"))
        side.addStretch()
        ok = QPushButton("확 인(&O)")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        side.addWidget(ok)
        grid.selectionModel().currentRowChanged.connect(self.show_row)
        grid.doubleClicked.connect(self.accept)
        grid.setCurrentIndex(grid.model().index(index, 0))
        grid.setFocus()

    def show_row(self, current):
        self.preview.row = self.grid.model().rows[current.row()]
        self.preview.update()
