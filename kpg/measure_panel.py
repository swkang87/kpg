"""3D 점군에서 선택한 원본점을 측정하고 원본별 기록과 도면으로 남긴다."""
from pathlib import Path

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDoubleSpinBox,
                               QFileDialog, QFrame, QGridLayout, QHBoxLayout, QMessageBox,
                               QScrollArea, QVBoxLayout)

from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .measure_drawing import ProfileChart
from .measure_export import export_measurement
from .measure_record import FIELDS, LIMITS, MODES, Record
from .measure_source import check_index


TOOLS = {"distance": ("ruler", "D"), "area": ("vector-polygon", "A"),
         "volume": ("cube-outline", "V"), "profile": ("chart-line", "P")}
FIELDS_KO = {"base_z": "기준고 Z", "step": "계산 간격", "band": "띠 전체 폭",
             "spacing": "횡단 간격", "width": "편측 폭"}


class ProfileDialog(QDialog):
    def __init__(self, profiles, crs, ground, parent):
        super().__init__(parent)
        self.setWindowTitle("종횡단 조회  |  KPG")
        self.resize(900, 500)
        self.profiles = profiles
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        row = QHBoxLayout()
        row.addWidget(label("종횡단 조회", "title"))
        row.addSpacing(12)
        self.choice = QComboBox()
        self.choice.addItem("종단   ·   중심선")
        self.choice.addItems([f"횡단   ·   {p.station:,.3f} m" for p in profiles[1:]])
        self.prev = button("", "chevron-left", lambda: self.move_by(-1), "tool", "이전 단면")
        self.next = button("", "chevron-right", lambda: self.move_by(1), "tool", "다음 단면")
        row.addWidget(self.prev)
        row.addWidget(self.choice)
        row.addWidget(self.next)
        row.addStretch()
        source = "지면 분류 2" if ground else "전체 점"
        row.addWidget(label(f"{crs}   ·   {source}   ·   구간별 중앙값", "muted"))
        layout.addLayout(row)
        self.chart = ProfileChart()
        layout.addWidget(self.chart, 1)
        self.summary = label("", "accent")
        layout.addWidget(self.summary)
        layout.addWidget(label("단면 위에 마우스를 올려 높이와 점 수를 확인하세요. 빈 구간은 연결하지 않습니다.", "muted"))
        self.choice.currentIndexChanged.connect(self.display)
        self.display(0)

    def display(self, i):
        p = self.profiles[i]
        self.prev.setEnabled(i > 0)
        self.next.setEnabled(i + 1 < len(self.profiles))
        self.chart.set_profile(p)
        missing = np.count_nonzero(p.counts == 0)
        self.summary.setText(f"사용한 점 {p.counts.sum():,}개     ·     총 {len(p.counts):,}구간     ·     결측 {missing:,}구간")

    def move_by(self, step):
        self.choice.setCurrentIndex(self.choice.currentIndex() + step)


def results(mode, value):
    if mode == "distance":
        grade = "수직" if value.grade is None else f"{value.grade:+,.3f} %"
        azimuth = "미정" if value.azimuth is None else f"{value.azimuth:.3f}°"
        return [("수평거리", f"{value.horizontal:,.3f} m"), ("경사거리", f"{value.slope_length:,.3f} m"),
                ("고저차", f"{value.dz:+,.3f} m"), ("경사율", grade), ("방위각", azimuth)]
    if mode == "area":
        return [("수평면적", f"{value.area:,.3f} ㎡"), ("수평둘레", f"{value.perimeter:,.3f} m")]
    if mode == "volume":
        missing = max(0, value.area - value.covered_area)
        return [("절토량", f"{value.cut:,.3f} ㎥"), ("성토량", f"{value.fill:,.3f} ㎥"),
                ("절토 - 성토", f"{value.net:+,.3f} ㎥"), ("수평면적", f"{value.area:,.3f} ㎡"),
                ("유효면적", f"{value.coverage:.2%}"), ("결측 면적", f"{missing:,.3f} ㎡"),
                ("사용한 점", f"{value.points:,}개")]
    gaps = sum(np.count_nonzero(p.counts == 0) for p in value)
    return [("중심선 길이", f"{value[-1].station:,.3f} m"), ("횡단면", f"{len(value)-1:,}개"),
            ("전체 구간", f"{sum(len(p.counts) for p in value):,}개"), ("결측 구간", f"{gaps:,}개")]


class MeasurePanel(QScrollArea):
    def __init__(self, window):
        super().__init__()
        self.w = window
        self.cloud = window.cloud
        self.mode = None
        self.hits = []
        self.record = self.result = None
        self.updating = False
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setFixedWidth(260)
        body, layout = panel("right", margin=12, gap=6)
        self.setWidget(body)
        header = QHBoxLayout()
        header.addWidget(label("3D 측량", "title"), 1)
        header.addWidget(button("", "close", self.exit_tool, "tool", "측량 종료  Esc"))
        layout.addLayout(header)
        tools = QGridLayout()
        tools.setSpacing(5)
        self.tools = {}
        for n, (mode, title) in enumerate(MODES.items()):
            glyph, key = TOOLS[mode]
            btn = button(f"{title}  {key}", glyph, lambda checked, m=mode: self.start(m), "measure")
            btn.setCheckable(True)
            tools.addWidget(btn, n//2, n%2)
            self.tools[mode] = btn
        layout.addLayout(tools)
        self.guide = label("", "muted")
        self.guide.setWordWrap(True)
        layout.addWidget(self.guide)
        self.params = {}
        self.auto_base = QCheckBox("최저 경계점 높이 사용")
        self.auto_base.setChecked(True)
        layout.addWidget(self.auto_base)
        self.auto_base.toggled.connect(self._settings_changed)
        for key, name in FIELDS_KO.items():
            row = QHBoxLayout()
            editor = QDoubleSpinBox()
            editor.setAccessibleName(name)
            editor.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.PlusMinus)
            editor.setDecimals(4 if key == "base_z" else 2)
            editor.setRange(*LIMITS[key])
            editor.setSingleStep(0.1 if key in ("step", "band", "base_z") else 1)
            editor.setValue({"spacing": 5., "width": 5., "base_z": 0.}.get(key, 0.5))
            editor.setSuffix(" m")
            editor.setFixedWidth(137)
            title = label(name, "muted")
            row.addWidget(title)
            row.addWidget(editor)
            self.params[key] = (title, editor)
            editor.valueChanged.connect(self._settings_changed)
            layout.addLayout(row)
        self.source = QComboBox()
        self.source.addItem("전체 점 사용", False)
        self.source.addItem("지면만 사용  ·  분류 2", True)
        self.source.currentIndexChanged.connect(self._settings_changed)
        layout.addWidget(self.source)
        layout.addWidget(rule())
        self.count = label("", "accent")
        layout.addWidget(self.count)
        actions = QHBoxLayout()
        self.undo = button("", "undo", self.undo_last, "", "마지막 점 취소  Backspace")
        self.reset = button("", "refresh", self.new, "", "새로 측정")
        self.run = button("계산", "", self.calculate, "primary", "측정 완료  Enter")
        actions.addWidget(self.undo)
        actions.addWidget(self.reset)
        actions.addWidget(self.run, 1)
        layout.addLayout(actions)
        self.rows = []
        for i in range(7):
            row = QHBoxLayout()
            key, value = label("", "muted"), label("", "reading" if not i else "value")
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            value.setWordWrap(True)
            row.addWidget(key)
            row.addWidget(value, 1)
            layout.addLayout(row)
            self.rows.append((key, value))
        self.note = label("", "soon")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.graph = button("종횡단 그래프", "chart-line", self.show_chart, "primary")
        layout.addWidget(self.graph)
        out = QHBoxLayout()
        self.export = button("CSV · DXF 저장", "file-export-outline", self.save)
        self.copy = button("", "content-copy", self.copy_result, "", "계산 결과 복사")
        out.addWidget(self.export, 1)
        out.addWidget(self.copy)
        layout.addLayout(out)
        layout.addStretch()
        layout.addWidget(rule())
        self.crs = label("", "muted")
        self.crs.setWordWrap(True)
        layout.addWidget(self.crs)
        row = QHBoxLayout()
        self.history = QComboBox()
        self.history.setMinimumContentsLength(9)
        self.history.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history.activated.connect(self.recall)
        self.remove = button("", "trash-can-outline", self.delete_record, "tool", "선택한 기록 삭제")
        row.addWidget(self.history, 1)
        row.addWidget(self.remove)
        layout.addLayout(row)
        self.cloud.vertex_picked.connect(self.add_vertex)

    def add_menu(self, menu):
        self.actions = {}
        for mode, title in MODES.items():
            self.actions[mode] = menu.addAction(title + " 측정", QKeySequence(TOOLS[mode][1]),
                                                lambda checked=False, m=mode: self.start(m))
        menu.addSeparator()
        self.a_undo = menu.addAction("마지막 점 취소", QKeySequence("Backspace"), self.undo_last)
        self.a_finish = menu.addAction("측정 완료", QKeySequence("Return"), self.calculate)
        self.a_finish.setShortcuts([QKeySequence("Return"), QKeySequence("Enter")])
        self.a_exit = menu.addAction("측량 종료", QKeySequence("Esc"), self.exit_tool)

    @property
    def records(self):
        return self.w.session.current.measurements

    def sync(self, active, idle):
        showing = active and self.mode is not None
        self.w.right.setCurrentIndex(1 if showing else 0)
        self.w.measure_button.setVisible(active)
        self.w.measure_button.setEnabled(active and idle)
        self.w.measure_button.setChecked(showing)
        for action in self.actions.values():
            action.setEnabled(active and idle)
        self.a_undo.setEnabled(showing and idle)
        self.a_finish.setEnabled(showing and idle)
        self.a_exit.setEnabled(showing and idle)
        self.setEnabled(idle)
        self.cloud.measure_locked = not idle
        if not idle:
            self.cloud.cancel_vertices()

    def start(self, mode):
        w = self.w
        if w.job or not w.data or not w.data.cloud:
            return
        try:
            check_index(w.data.cloud.index)
        except InputError as exc:
            w.status.setText(str(exc))
            w._cloud_info()
            return
        w.pick_button.setChecked(False)
        self.mode = mode
        self.crs.setText(f"측정 기록    ·    {w.data.cloud.crs}")
        for name, btn in self.tools.items():
            btn.setChecked(name == mode)
        for key, (title, edit) in self.params.items():
            title.setVisible(key in FIELDS[mode])
            edit.setVisible(key in FIELDS[mode])
        self.auto_base.setVisible(mode == "volume")
        self.source.setVisible(mode in ("volume", "profile"))
        self.guide.setText({
            "distance": "시작점과 끝점을 클릭하세요. 고저차는 끝점에서 시작점 높이를 뺀 값입니다.",
            "profile": "중심선의 시작점과 끝점을 클릭하세요. 진행 방향의 오른쪽이 양수입니다.",
            "area": "경계를 차례로 찍고 Enter로 닫으세요. 수평면에 투영한 면적입니다.",
            "volume": "경계점을 찍고 기준고를 확인한 뒤 Enter를 누르세요. 기준고 위는 절토, 아래는 성토입니다."
        }[mode])
        self.new()
        self.verticalScrollBar().setValue(0)
        self.cloud.setFocus()
        w.status.setText(self.guide.text())

    def exit_tool(self):
        self.mode = self.record = self.result = None
        self.hits = []
        self.source.setCurrentIndex(0)
        self.auto_base.setChecked(True)
        self.params["base_z"][1].setValue(0)
        self.cloud.set_measurement(None)
        self.w._cloud_info()
        self.w.status.setText("측량을 종료했습니다")

    def new(self):
        self.cloud.cancel_vertices()
        self.hits = []
        self.auto_base.setChecked(True)
        self._invalidate()
        self.reset_history()

    def reset_history(self):
        self.history.clear()
        self.history.addItem("기록 다시 열기" if self.records else "저장된 기록 없음")
        for n, m in enumerate(self.records, 1):
            detail = ("지면" if m.ground else "전체") if m.settings else f"{len(m.ids)}점"
            self.history.addItem(f"{n:02d}   {MODES[m.mode]}    ·    {detail}")
        self.history.setEnabled(bool(self.records))
        self.history.setCurrentIndex(self.records.index(self.record) + 1 if self.record in self.records else 0)
        self.remove.setEnabled(self.history.currentIndex() > 0)

    def _settings_changed(self):
        if self.mode and not self.updating:
            self._invalidate()

    def _invalidate(self):
        self.record = self.result = None
        self.history.setCurrentIndex(0)
        self.remove.setEnabled(False)
        self._render()

    def _render(self):
        complete = self.record is not None
        if self.mode == "volume":
            base = self.params["base_z"][1]
            base.setEnabled(not self.auto_base.isChecked())
            if self.auto_base.isChecked():
                base.blockSignals(True)
                base.setValue(min((h.xyz[2] for h in self.hits), default=0.))
                base.blockSignals(False)
        self.cloud.set_measurement(self.mode, [h.xyz for h in self.hits], complete)
        suffix = f"   ·   원본 #{self.hits[-1].id + 1:,}" if self.hits else ""
        self.count.setText(f"선택 {len(self.hits)}점" + suffix)
        self.undo.setEnabled(bool(self.hits) or self.cloud.pending)
        self.reset.setEnabled(bool(self.hits))
        minimum = 2 if self.mode in ("distance", "profile") else 3
        self.run.setText("계산 완료" if complete else "계산  Enter")
        self.run.setEnabled(not complete and len(self.hits) >= minimum)
        fields = results(self.mode, self.result) if complete else []
        for i, (key, val) in enumerate(self.rows):
            key.setVisible(i < len(fields))
            val.setVisible(i < len(fields))
            if i < len(fields):
                key.setText(fields[i][0])
                val.setText(fields[i][1])
        warning = ""
        if complete and self.mode == "volume" and self.result.coverage < 1 - 1e-10:
            warning = "일부 면적만 계산했습니다. 결측 구간은 체적에서 제외했습니다."
        if complete and self.mode == "profile" and any((p.counts == 0).any() for p in self.result):
            warning = "점이 없는 구간은 지반선을 연결하지 않았습니다."
        self.warn(warning)
        self.graph.setVisible(complete and self.mode == "profile")
        self.copy.setVisible(complete)
        self.export.setVisible(complete)
        self.w._cloud_info()

    def warn(self, message):
        self.note.setText(message)
        self.note.setVisible(bool(message))
        if message:
            self.w.status.setText(message)

    def add_vertex(self, hit, finish):
        if not self.mode or self.w.job:
            return
        if self.record:
            self.hits = []
            self.auto_base.setChecked(True)
        if self.hits and hit.id == self.hits[0].id and len(self.hits) >= 3:
            self.calculate()
            return
        if any(h.id == hit.id for h in self.hits):
            self.warn("이미 선택한 점입니다. 다른 점을 선택하세요")
            return
        if self.mode in ("distance", "profile") and len(self.hits) == 2:
            self.warn("두 점을 다시 선택하려면 새로 측정을 누르세요")
            return
        self.hits.append(hit)
        self._invalidate()
        self.w.status.setText(f"원본 #{hit.id+1:,}   ·   E {hit.xyz[0]:.4f}   N {hit.xyz[1]:.4f}   Z {hit.xyz[2]:.4f} m")
        if finish or (self.mode in ("distance", "profile") and len(self.hits) == 2):
            self.cloud.cancel_vertices()
            self.calculate()

    def undo_last(self):
        if self.cloud.undo_pending():
            self.w.status.setText("검색 중인 마지막 점을 취소했습니다")
            return
        if self.hits:
            self.hits.pop()
            self._invalidate()
            self.w.status.setText("마지막 점을 취소했습니다")

    def calculate(self):
        if self.w.job or not self.mode or self.cloud.finish_pending() or self.record:
            return
        settings = {key: self.params[key][1].value() for key in FIELDS[self.mode]}
        ground = self.source.currentData() if settings else False
        auto = self.mode == "volume" and self.auto_base.isChecked()
        if auto and self.hits:
            settings["base_z"] = min(h.xyz[2] for h in self.hits)
        try:
            record = Record(self.mode, tuple(h.id for h in self.hits), ground, settings, auto)
        except InputError as exc:
            self.warn(str(exc))
            return
        self._compute(record, list(self.hits))

    def recall(self, number):
        if not number or self.w.job:
            self.reset_history()
            return
        self._compute(self.records[number-1], None)

    def _compute(self, record, selected):
        index = self.w.data.cloud.index

        def task(job):
            hits = selected if selected is not None else record.read_hits(index, job.cancel)
            return hits, record.calculate(index, hits, job.cancel)

        def done(pair):
            if selected is None:
                self.start(record.mode)
                self.updating = True
                try:
                    self.source.setCurrentIndex(int(record.ground))
                    if record.mode == "volume":
                        self.auto_base.setChecked(record.auto_base)
                    for key, value in record.settings.items():
                        self.params[key][1].setValue(value)
                finally:
                    self.updating = False
            self.record = record
            self.hits, self.result = pair
            if record not in self.records:
                self.records.append(record)
                self.w.session.changed()
            self.reset_history()
            self.w.status.setText(f"{MODES[self.mode]} 측정 완료   ·   새 점을 클릭하면 다음 측정을 시작합니다")
            self._render()

        self.w._run("측량에 사용할 원본 점을 확인하고 있습니다", task, done, measuring=True)

    def delete_record(self):
        number = self.history.currentIndex()
        if number <= 0:
            return
        reply = QMessageBox.question(self.w, "측정 기록 삭제", "선택한 측정 기록을 프로젝트에서 삭제할까요?")
        if reply == QMessageBox.StandardButton.Yes:
            del self.records[number-1]
            self.w.session.changed()
            self.new()

    def show_chart(self):
        if self._valid():
            dialog = ProfileDialog(self.result, self.w.data.cloud.crs, self.record.ground, self.w)
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.open()

    def _valid(self):
        if self.record is None:
            return False
        try:
            check_index(self.w.data.cloud.index)
        except InputError as exc:
            self._invalidate()
            self.warn(str(exc))
            return False
        return True

    def copy_result(self):
        if not self._valid():
            return
        rows = [("측정", MODES[self.mode]), ("좌표계", self.w.data.cloud.crs)]
        if self.record.settings:
            rows.append(("사용한 점군", "지면 분류 2" if self.record.ground else "전체 점"))
        rows.extend((FIELDS_KO[k], f"{v} m") for k, v in self.record.settings.items())
        rows.extend(results(self.mode, self.result))
        QApplication.clipboard().setText("\n".join(f"{k}\t{v}" for k, v in rows))
        self.w.status.setText("측정 조건과 결과를 복사했습니다")

    def save(self):
        if not self._valid():
            return
        folder = QFileDialog.getExistingDirectory(self.w, "측량 결과를 저장할 상위 폴더")
        if not folder:
            return
        index = self.w.data.cloud.index
        record, hits, result = self.record, list(self.hits), self.result

        def task(job):
            check_index(index)
            return export_measurement(Path(folder), mode=record.mode, hits=hits, result=result,
                                      crs=index.crs, ground=record.ground, settings=record.settings)

        self.w._run("측량 결과를 저장하고 있습니다", task,
                    lambda path: self.w.status.setText(f"측량 CSV 및 DXF 저장 완료   /   {path}"))
