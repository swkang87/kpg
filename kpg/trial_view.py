"""보관자 전용 횡단과 공종별 비교 화면. 개봉된 값만 표시한다."""
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QAbstractItemView, QHeaderView, QTableView,
                               QVBoxLayout, QWidget)

from .desktop_widgets import label
from .design_tools_dialog import _Results
from .trial_limits import ITEMS


class Profile(QWidget):
    layers = (("ground", "지반", "#62d4bc"), ("design", "계획", "#ffb76a"),
              ("stripped", "철거 저면", "#baabff"))

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(165)
        self.section = {}
        self.shared_points = []

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#11222d"))
        painter.setRenderHint(QPainter.Antialiasing)
        lines = [(source, role, color, self.section.get(source, {}).get(role, []))
                 for source in ("computed", "reference") for role, _, color in self.layers]
        points = [p for _, _, _, line in lines for p in line]
        if not points:
            painter.setPen(QColor("#d1e3ed"))
            painter.drawText(self.rect(), Qt.AlignCenter, "대조할 단면이 없습니다")
            return
        x, z = zip(*(self.shared_points or points))
        left, right, low, high = min(x), max(x), min(z), max(z)
        padding = max(.1, (high-low)*.15)
        low -= padding
        high += padding

        def at(e, h):
            return QPointF(74+(e-left)*(self.width()-110)/max(right-left, .001),
                           38+(high-h)*(self.height()-70)/(high-low))

        for j in range(4):
            v = low+(high-low)*j/3
            painter.setPen(QColor("#28424f"))
            painter.drawLine(at(left, v), at(right, v))
            painter.setPen(QColor("#b4cdda"))
            painter.drawText(QPointF(9, at(left, v).y()+4), f"{v:.3f}")
        for s in (left, right, 0 if left < 0 < right else None):
            if s is not None:
                painter.drawText(QPointF(at(s, low).x()-20, self.height()-10), f"{s:g} m")
        for i, (_, title, color) in enumerate(self.layers):
            painter.setPen(QColor(color))
            painter.drawText(16+i*89, 22, "━  "+title)
        painter.setPen(QColor("#c4d9e6"))
        key = "설계 실선 / 기준 점선" if self.section.get("reference") else "표고 m"
        scale = "   ·   양쪽 동일 범위" if self.shared_points else "   ·   가로·세로 별도 축척"
        painter.drawText(295, 22, key+scale)
        for source, role, color, line in lines:
            if not line:
                continue
            ref = source == "reference"
            ink = QColor(color).lighter(150) if ref else QColor(color)
            painter.setPen(QPen(ink, 2 if ref else 3, Qt.DashLine if ref else Qt.SolidLine))
            painter.drawPolyline(QPolygonF([at(*p) for p in line]))


def _table(owner, rows):
    view = QTableView(owner)
    view.setModel(_Results(view))
    view.verticalHeader().hide()
    view.verticalHeader().setDefaultSectionSize(29)
    view.setAlternatingRowColors(True)
    view.setSelectionBehavior(QAbstractItemView.SelectRows)
    view.setSelectionMode(QAbstractItemView.SingleSelection)
    view.horizontalHeader().setMinimumSectionSize(65)
    view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    view.horizontalHeader().setStretchLastSection(True)
    view.setMinimumHeight(40+rows*29)
    return view


def _percent(value):
    return "" if value is None else f"{value*100:.2f}%"


class Review(QWidget):
    def __init__(self):
        super().__init__()
        layout = QVBoxLayout(self)
        self.title = label("", "hero")
        layout.addWidget(self.title)
        self.message = label()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        self.summary = _table(self, 3)
        self.details = _table(self, 3)
        self.summary.selectionModel().currentRowChanged.connect(self._show_group)
        self.details.selectionModel().currentRowChanged.connect(self._show_profile)
        layout.addWidget(self.summary, 2)
        self.caption = label()
        layout.addWidget(self.caption)
        layout.addWidget(self.details, 2)
        self.note = label()
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.graph = Profile()
        layout.addWidget(self.graph, 3)

    def load(self, result):
        if result.get("format") != "KPG-trial/1":
            raise ValueError("개봉한 trial.json을 선택하세요")
        self.result = result
        self.sections = {(r["line"], r["station_m"], r["face"]): r for r in result["sections"]}
        self.title.setText(f'{result["classification"]}   /   {result["edition"]}     ·     공종별 수량 대조')
        counts = "    ·    ".join(f'{r["surface"]}   {r["independent_outside"]}점   {r["review"]}'
                                  for r in result.get("samples", []))
        self.message.setText("현장 승인 전    /    " + ("   /   ".join(result["holds"]) or
                             f'수량 대조 완료    ·    횡단 {len(self.sections)}개') + "    " + counts)
        columns = dict(line="노선 / 블록", name="공종", status="판정", extent="범위", volume="수량",
                       skipped="미비교", reference_m3="원표 ㎥", kpg_m3="설계 ㎥", delta_m3="차이 ㎥",
                       judged_delta_m3="총량 판정차 ㎥", rate="차율", absolute_m3="절대차 합 ㎥", reasons="확인 사항",
                       recorded_delta_m3="기입차 ㎥", allowance_m3="여유 ㎥", direction="증감 건수")
        rows = [dict({"allowance_m3": None, "recorded_delta_m3": None, "direction": "", **r}, name=ITEMS[r["item"]], volume=_percent(r["volume_rate"]), extent=_percent(r["extent_rate"]),
                     skipped=f'{r["target"]-r["compared"]:g} {r["unit"]}', rate=_percent(r.get("delta_rate")),
                     issue=r["reasons"]) for r in result["summaries"]]
        self.summary.model().reset(columns, rows)
        self.summary.selectRow(0)

    def _show_group(self, index):
        if not index.isValid():
            return
        group = self.summary.model().rows[index.row()]
        rows = [dict(r, rate=_percent(r.get("delta_rate")), issue=r["reason"] or r.get("check"))
                for r in self.result["intervals"] if (r["line"], r["item"]) == (group["line"], group["item"])]
        peak = group["peak"] if group["max_m3"] else None
        if peak:
            peak = peak.replace("before", "직전").replace("after", "직후").replace("single", "일반")
        self.caption.setText(f'{group["line"]}   ·   {group["name"]}     /     {group.get("direction", "")}'
                             f'      최대차 위치   {(peak or "없음")[:80]}')
        self.details.model().reset(dict(start_m="시작 m", station_m="끝 m", face="단면", source_cell="원표 근거",
            reference_m3="원표 ㎥", kpg_m3="설계 ㎥", delta_m3="차이 ㎥", rate="차율", issue="미산정·검토"), rows)
        self.details.selectRow(next((i for i, r in enumerate(rows) if r["issue"]), 0))

    def _show_profile(self, index):
        if not index.isValid():
            return
        row = self.details.model().rows[index.row()]
        s = self.sections.get((row["line"], row["station_m"], row["face"]), {})
        self.graph.section = s
        self.graph.update()
        self.note.setText(f'{row["station_m"]:g} m   ·   {row.get("source_cell", "")}    ' +
                          " / ".join(s.get("holds", []) + [row.get("note", "")]).strip(" /"))
