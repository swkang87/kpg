"""Matic·RP 실기 기록과 같은 측선에서의 지형 대조."""
from collections import defaultdict
from concurrent.futures import CancelledError
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QVBoxLayout, QWidget)

from .desktop_widgets import button, label, panel, rule
from .office_kit import run, summary


MODES = (
    ("inventory", "Matic·RP 작업 대응표", "제품 폴더를 고르면 파일 이름과 크기를 정리합니다. 비워 두면 관찰 양식만 만듭니다."),
    ("benchmark", "점군·삼각망 처리 성능", "합성 점군으로 이 PC를 측정합니다. 5만 점을 넘는 시험은 계산기에서만 실행됩니다."),
    ("demo", "합성 횡단 비교 연습", "경계석과 측구가 있는 같은 횡단에서 지면 격자 간격을 바꿔 보세요. 입력 예제도 함께 저장합니다."),
    ("compare", "실제 자료 정밀도 비교", "공통 검사점과 실측 횡단을 처리판별로 비교합니다. 연습 폴더의 inputs 안에 입력 양식이 있습니다."),
)


class Profile(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.setMinimumHeight(185)

    def paintEvent(self, event):
        painter = QPainter(self)
        try:
            self.draw(painter)
        finally:
            painter.end()

    def draw(self, p):
        p.fillRect(self.rect(), QColor("#111d27"))
        if not self.rows:
            return
        p.setRenderHint(QPainter.Antialiasing)
        left, right = self.rows[0]["offset_m"], self.rows[-1]["offset_m"]
        lines = (("design_m", "토공선", "#a5b4cc"), ("survey_m", "실측", "#60e3c8"), ("terrain_m", "처리판", "#ffb06a"))
        values = [r[key] for r in self.rows for key, _, _ in lines if r[key] is not None]
        lo, hi = min(values), max(values)
        margin = max(.05, (hi-lo)*.1)
        lo, hi = lo-margin, hi+margin

        def at(x, z):
            return QPointF(84+(x-left)/(right-left)*(self.width()-132),
                           40+(hi-z)/(hi-lo)*(self.height()-78))

        p.setPen(QColor("#b8c9d6"))
        p.drawText(12, 21, "표고 (m)")
        for i in range(5):
            z = lo+(hi-lo)*i/4
            p.setPen(QColor("#30404e"))
            p.drawLine(at(left, z), at(right, z))
            p.setPen(QColor("#b8c9d6"))
            p.drawText(QPointF(10, at(left, z).y()+4), f"{z:.3f}")
        for x in (left, right):
            p.drawText(QPointF(at(x, lo).x()-19, self.height()-13), f"{x:.3f}")
        p.drawText(self.width()//2-32, self.height()-13, "횡거리 (m)")
        if left < 0 < right:
            p.setPen(QColor("#425868"))
            p.drawLine(at(0, lo), at(0, hi))
        for j, (key, text, color) in enumerate(lines):
            pen = QPen(QColor(color), 1.7 if j != 1 else 3)
            if j == 2:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            x = self.width()-310+j*100
            p.drawLine(x, 17, x+21, 17)
            p.drawText(x+29, 21, text)
            last = None
            for r in self.rows:
                if r[key] is None:
                    last = None
                    continue
                point = at(r["offset_m"], r[key])
                if last is not None:
                    p.drawLine(last, point)
                if j == 2 and len(self.rows) < 100:
                    p.drawEllipse(point, 2, 2)
                last = point


class OfficeDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = None
        self.setWindowTitle("KPG · Matic·RP 작업과 정밀도 비교")
        self.resize(850, 550)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(21, 17, 21, 17)
        layout.setSpacing(10)
        self.inputs, form = panel("office", margin=0)
        top = QHBoxLayout()
        top.addWidget(label("작업과 정밀도 비교", "brand"))
        self.mode = QComboBox()
        for key, title, _ in MODES:
            self.mode.addItem(title, key)
        top.addStretch()
        top.addWidget(self.mode)
        form.addLayout(top)
        self.guide = label("", "muted")
        self.guide.setWordWrap(True)
        form.addWidget(self.guide)
        self.fields, self.groups = {}, {}
        for key, title in (("matic", "Matic 폴더"), ("rp", "RP 폴더"), ("config", "설정 JSON"), ("output", "결과 위치")):
            group, row = panel("officeLine", True, margin=0)
            name = label(title, "value")
            name.setFixedWidth(88)
            row.addWidget(name)
            field = QLineEdit()
            field.setObjectName("fieldValue")
            field.setPlaceholderText("선택 사항" if key in ("matic", "rp") else
                                     "compare.json" if key == "config" else "실행할 때마다 새 폴더를 만듭니다")
            row.addWidget(field)
            row.addWidget(button("찾기", "folder-open-outline", lambda _, k=key: self.browse(k)))
            form.addWidget(group)
            self.fields[key], self.groups[key] = field, group
            field.textChanged.connect(self.clear)
        self.scale = QComboBox()
        self.scale.addItem("전체 시험    5만 · 10만 · 20만 · 50만 점")
        self.scale.addItem("빠른 확인    2천 점", [2000])
        self.scale.currentIndexChanged.connect(self.clear)
        form.addWidget(self.scale)
        layout.addWidget(self.inputs)
        controls = QHBoxLayout()
        self.start = button("실행", "play", self.submit, "primary")
        self.stop = button("중단", "stop", self.cancel)
        self.stop.setEnabled(False)
        self.xlsx = button("엑셀 열기", "file-table-outline", lambda: self.open_result(True))
        self.open = button("결과 폴더", "folder-outline", lambda: self.open_result(False))
        controls.addWidget(self.start)
        controls.addWidget(self.stop)
        controls.addStretch()
        controls.addWidget(self.xlsx)
        controls.addWidget(self.open)
        layout.addLayout(controls)
        layout.addWidget(rule())
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMinimumHeight(80)
        layout.addWidget(self.log, 1)
        self.preview, body = panel("preview", margin=0)
        row = QHBoxLayout()
        self.run_box, self.station = QComboBox(), QComboBox()
        row.addWidget(self.run_box, 2)
        row.addWidget(self.station, 1)
        self.run_box.currentIndexChanged.connect(self.plot)
        self.station.currentIndexChanged.connect(self.plot)
        body.addLayout(row)
        self.totals = label("", "value")
        self.totals.setWordWrap(True)
        body.addWidget(self.totals)
        self.chart = Profile()
        body.addWidget(self.chart, 1)
        layout.addWidget(self.preview, 3)
        self.mode.currentIndexChanged.connect(self.change)
        self.change()

    def change(self):
        key, _, hint = MODES[self.mode.currentIndex()]
        self.guide.setText(hint)
        for item in ("matic", "rp", "config"):
            self.groups[item].setVisible(key == ("compare" if item == "config" else "inventory"))
        self.scale.setVisible(key == "benchmark")
        self.clear()

    def clear(self):
        self.folder = None
        self.groups_by_run = {}
        self.chart.rows = []
        self.preview.hide()
        self.open.setEnabled(False)
        self.xlsx.setEnabled(False)
        self.log.setPlainText("결과는 선택한 위치에만 저장됩니다. 실제 자료의 목록과 대조표는 사내에 보관하세요.")

    def browse(self, key):
        path = (QFileDialog.getOpenFileName(self, "대조 설정", "", "JSON (*.json)")[0] if key == "config"
                else QFileDialog.getExistingDirectory(self, "폴더 선택"))
        if path:
            self.fields[key].setText(path)

    def submit(self):
        from .desktop import Job
        if self.job:
            return
        values = {k: Path(f.text().strip()) if f.text().strip() else None for k, f in self.fields.items()}
        mode = self.mode.currentData()
        if not values["output"] or (mode == "compare" and not values["config"]):
            self.log.setPlainText("결과 위치와 필요한 입력을 선택하세요.")
            return
        values["sizes"] = self.scale.currentData()
        self.clear()
        self.inputs.setEnabled(False)
        self.start.setEnabled(False)
        self.stop.setEnabled(True)
        self.log.setPlainText("실행 중")
        self.job = Job(lambda j: run(mode, **values, cancel=j.cancel, progress=j.line.emit), self)
        self.job.line.connect(self.log.appendPlainText)
        self.job.finished.connect(self.finish)
        self.job.start()

    def cancel(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self.log.appendPlainText("중단 중입니다.")

    def reject(self):
        if self.job:
            self.cancel()
        else:
            super().reject()

    def finish(self):
        job, self.job = self.job, None
        self.inputs.setEnabled(True)
        self.start.setEnabled(True)
        self.stop.setEnabled(False)
        job.deleteLater()
        if job.error is not None:
            self.log.setPlainText("중단했습니다." if isinstance(job.error, CancelledError) else f"확인 필요  {job.error}")
            return
        self.folder, record = job.result
        self.open.setEnabled(True)
        self.xlsx.setEnabled(True)
        self.log.setPlainText(summary(record))
        if not record.get("profiles"):
            return
        self.station.clear()
        self.run_box.clear()
        self.groups_by_run = defaultdict(list)
        stations = {}
        for r in record["profiles"]:
            if r["cell_m"] is not None:
                station = (r["station"], r["face"])
                stations[station] = None
                self.groups_by_run[r["run"], r["method"], r["cell_m"], *station].append(r)
        for row in record["terrain"][1:]:
            self.run_box.addItem(f"{row['run']}   ·   {row['method']}   {row['cell_m']:g} m", row)
        for station, face in stations:
            suffix = {"before": " 직전", "after": " 직후", "single": ""}[face]
            self.station.addItem(f"측점   {station}{suffix}", [station, face])
        if self.mode.currentData() == "demo":
            self.run_box.setCurrentIndex(2)
        self.preview.show()
        self.plot()

    def plot(self):
        r, station = self.run_box.currentData(), self.station.currentData()
        if not r or not station:
            return
        self.chart.rows = self.groups_by_run[r["run"], r["method"], r["cell_m"], *station]
        self.chart.update()
        amounts = ("결측으로 총량 보류" if r["cut_m3"] is None else
                   f"절토 {r['cut_m3']:.3f} ㎥   성토 {r['fill_m3']:.3f} ㎥")
        peak = r["max_abs_m"]
        text = f"{peak:.3f} m" if peak is not None else "미산정"
        self.totals.setText(f"전체 구간    {amounts}     |    최대 높이차 {text}    |    유효점 {r['valid']}/{r['points']}")

    def open_result(self, excel):
        if self.folder:
            path = next(self.folder.glob("*.xlsx"), self.folder) if excel else self.folder
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self.log.appendPlainText(f"직접 열어 주세요. {path}")
