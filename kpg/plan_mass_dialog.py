"""현황도에서 저장한 종횡단을 공종별 토적표로 넘기기 전 미리 본다."""
from math import atan2, degrees

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLineEdit, QTableWidgetItem,
                               QVBoxLayout)

from .desktop_widgets import button, label
from .mass_adjust import FACE
from .mass_review_page import legend
from .plan_dialog import _table
from .road_mass_review import _Chart


class PlanMassDialog(QDialog):
    def __init__(self, parent, transfer, previous=None):
        super().__init__(parent)
        self.transfer = transfer
        self.saved = None
        self.setWindowTitle("현황도 위 도로 계획  |  공종별 토적표 연결")
        self.resize(1060, 720)
        layout = QVBoxLayout(self)
        layout.setSpacing(9)
        layout.addWidget(label("계획 횡단과 공종별 수량 대조", "hero"))
        totals, = transfer.result["summaries"]
        layout.addWidget(label(
            f'{len(transfer.checks)}단면 일치     절토 {totals["cut_m3"]:,.3f} ㎥     성토 {totals["fill_m3"]:,.3f} ㎥'
            f'     기존 포장 폐기물 {totals["waste_m3"]:,.3f} ㎥     /     판정 기준 미검토', "reading"))
        self.chart = _Chart()
        self.chart.setMinimumHeight(175)
        layout.addWidget(self.chart, 5)
        self.position = label("", "reading")
        self.detail = label("", "muted")
        self.detail.setWordWrap(True)
        layout.addWidget(self.position)
        layout.addWidget(self.detail)
        self.table = _table(["측점 m", "구분", "좌폭 m", "우폭 m", "계획 절토 ㎡", "공종 절토 ㎡",
                             "계획 성토 ㎡", "공종 성토 ㎡", "앞 구간 철거 ㎥"])
        layout.addWidget(self.table, 4)
        self.table.setRowCount(len(transfer.checks))
        for i, row in enumerate(transfer.checks):
            values = [f'{row["station_m"]:g}', FACE[row["face"]], f'{row["left_m"]:g}', f'{row["right_m"]:g}']
            values.extend(f"{row[k]:.6f}" for k in ("plan_cut_m2", "mass_cut_m2", "plan_fill_m2",
                                                      "mass_fill_m2", "waste_m3"))
            for j, value in enumerate(values):
                cell = QTableWidgetItem(value)
                cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, cell)
        self.table.currentCellChanged.connect(self.select)
        self.table.selectRow(0)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.template = QComboBox()
        self.entries = {}
        for key, spec in transfer.project["templates"].items():
            self.template.addItem(f'{key} · 포장 합계 {spec["pavement"]["total_m"]:g} m', key)
            self.entries[key] = []
        row.addWidget(self.template)
        for key, edits in self.entries.items():
            for name in ("아스콘", "기층", "보조기층"):
                field = QLineEdit()
                field.setStyleSheet("QLineEdit { background:#19232b; color:#ebf6fa; border:1px solid #466174;"
                                    " padding:6px; border-radius:4px; } QLineEdit:focus { border-color:#58dfc8; }")
                field.setPlaceholderText(name+" (m)")
                field.setAccessibleName(name+" (m)")
                edits.append(field)
                row.addWidget(field)
                field.setVisible(key == self.template.currentData())
        self.template.currentIndexChanged.connect(self.show_fields)
        self.info = label("층별 구성이 미정이면 세 칸을 비워 합계로 시산합니다. 노상은 0 m로 시작하며 단면 편집에서 수정합니다.", "muted")
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.history = QComboBox()
        if previous:
            self.history.addItem("직전 도서와 비교 · 수동 면적 제외", previous)
        self.history.addItem("새 판으로 시작", None)
        actions.addWidget(self.history)
        actions.addStretch()
        actions.addWidget(button("계획으로 돌아가기", "", self.reject))
        self.proceed = button("사본 저장 후 토적표 열기", "play", self.save, "primary")
        actions.addWidget(self.proceed)
        for action in self.findChildren(type(self.proceed)):
            action.setAutoDefault(False)

    def show_fields(self):
        for key, edits in self.entries.items():
            for field in edits:
                field.setVisible(key == self.template.currentData())

    def select(self, i, *_):
        if i < 0:
            return
        r = self.transfer.result["sections"][i]
        s = self.transfer.project["stations"][i]
        self.chart.lines = legend(r, self.transfer.original["sections"][i])
        self.chart.lines[0] = ("계획 저면", *self.chart.lines[0][1:])
        self.chart.update()
        angle = degrees(atan2(-r["right_n"], r["right_e"])) % 360
        self.position.setText(f'{r["station_label"]} {FACE[r["face"]]}    진행 방위각 {angle:.3f}°'
                              f'     지반 {r["ground_z_m"]:.3f} m    계획 {r["design_z_m"]:.3f} m'
                              f'     토공선 양 끝 {r["design"][0][0]:+.4f} / {r["design"][-1][0]:+.4f} m')
        edges = self.transfer.project["templates"][r["template"]]["plan_edges"]
        def slope(side):
            p = edges.get(side, {}).get("slope")
            return (f'절 {p["cut_hv"]:g} · 성 {p["fill_hv"]:g} · 최대 {p["max_width_m"]:g} m'
                    if p else "고정 단부")
        demo = " / ".join(f'{b["start_m"]:g} ~ {b["end_m"]:g} m · 두께 {b["depth_m"]:g} m'
                          for b in s.get("removal", [])) or "없음"
        self.detail.setText(f'철거 {demo}     사면 H/V    좌 {slope("left")}    우 {slope("right")}')

    def save(self):
        try:
            layers = {}
            for name, edits in self.entries.items():
                values = [field.text().strip() for field in edits]
                if any(values):
                    try:
                        layers[name] = [float(x) for x in values]
                    except ValueError as exc:
                        raise ValueError(f"{name} · 세 층 모두 숫자를 입력하세요. 없는 층은 0입니다.") from exc
            self.saved = self.transfer.save(self.transfer.source.parent.parent, layers)
        except (OSError, ValueError, OverflowError) as exc:
            self.info.setText("연결 보류    "+str(exc))
            return
        self.accept()
