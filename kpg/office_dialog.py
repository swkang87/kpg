"""Matic·RP 실기 기록과 같은 측선에서의 지형 대조."""
from collections import defaultdict
from concurrent.futures import CancelledError
from pathlib import Path

from PySide6.QtCore import QPointF, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget)

from .desktop_widgets import button, label, panel, rule
from .office_kit import run, summary
from .precision_list import station_table, station_title
from .precision_map import MapView, layer_key, layer_title


MODES = (
    ("files", "파일로 두 지형 비교", "점군이나 지면 모델 두 개를 고르세요. 횡단을 함께 선택하면 오차와 절토·성토 차이도 확인합니다."),
    ("inventory", "Matic·RP 작업 대응표", "제품 폴더를 고르면 파일 이름과 크기를 정리합니다. 비워 두면 관찰 양식만 만듭니다."),
    ("benchmark", "점군·삼각망 처리 성능", "합성 점군으로 이 PC를 측정합니다. 5만 점을 넘는 시험은 계산기에서만 실행됩니다."),
    ("demo", "합성 횡단 비교 연습", "경계석과 측구가 있는 같은 횡단에서 지면 격자 간격을 바꿔 보세요. 입력 예제도 함께 저장합니다."),
    ("compare", "실제 자료 정밀도 비교", "공통 검사점과 실측 횡단을 처리판별로 비교합니다. 연습 폴더의 inputs 안에 입력 양식이 있습니다."),
)


class Profile(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        self.focus = None
        self.setMinimumHeight(155)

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
        for r in self.rows:
            if r["terrain_m"] is None or self.focus == r["point"]:
                pos = at(r["offset_m"], r["survey_m"])
                p.setPen(QPen(QColor("#11212a"), 1.6))
                p.setBrush(QColor("#f95c87" if r["terrain_m"] is None else "#fee464"))
                p.drawEllipse(pos, 5, 5)


class OfficeDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = self.selection = None
        self.setWindowTitle("KPG · Matic·RP 작업과 정밀도 비교")
        self.resize(1050, 660)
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
        self.picker_row, file_row = panel("officeLine", True, margin=0)
        self.selected = label("KPG와 Matic 등 두 처리판을 지정하세요.", "value")
        self.selected.setWordWrap(True)
        file_row.addWidget(self.selected, 1)
        file_row.addWidget(button("비교 자료 선택", "folder-open-outline", self.select_files))
        form.insertWidget(form.count()-1, self.picker_row)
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
        self.preview = QTabWidget()
        self.preview.setStyleSheet("""
            QTabWidget::pane {border:0; padding-top:4px;}
            QTabBar::tab {padding:7px 20px; background:#2c3845; color:#c8d6de;}
            QTabBar::tab:selected {background:#17574f; color:#80f4d2;}
        """)
        self.cross, body = panel("preview", margin=0, gap=5)
        self.maps = MapView()
        self.preview.addTab(self.cross, "횡단과 측점 오차")
        self.preview.addTab(self.maps, "지형차 지도")
        row = QHBoxLayout()
        self.run_box, self.station = QComboBox(), QComboBox()
        row.addWidget(self.run_box, 2)
        row.addWidget(self.station, 1)
        self.run_box.currentIndexChanged.connect(self.select_run)
        self.station.currentIndexChanged.connect(self.plot)
        body.addLayout(row)
        self.totals = label("", "value")
        self.totals.setWordWrap(True)
        body.addWidget(self.totals)
        self.review = station_table(self)
        self.review.selectionModel().currentRowChanged.connect(self.select_row)
        body.addWidget(self.review)
        detail = QHBoxLayout()
        self.detail = label("", "accent")
        self.detail.setWordWrap(True)
        detail.addWidget(self.detail, 1)
        self.jump = button("지도에서 보기", "map-marker-outline", self.show_station)
        detail.addWidget(self.jump)
        body.addLayout(detail)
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
        self.picker_row.setVisible(key == "files")
        self.scale.setVisible(key == "benchmark")
        self.clear()

    def clear(self):
        self.folder = None
        self.groups_by_run = {}
        self.sorted_rows = defaultdict(list)
        self.chart.rows = []
        self.maps.reset()
        self.review.model().set_rows([])
        self.log.setMaximumHeight(16777215)
        self.preview.hide()
        self.open.setEnabled(False)
        self.xlsx.setEnabled(False)
        self.log.setPlainText("결과는 선택한 위치에만 저장됩니다. 실제 자료의 목록과 대조표는 사내에 보관하세요.")

    def select_files(self):
        from .precision_picker import Picker
        dialog = Picker(self, self.selection)
        if dialog.exec() and dialog.pick:
            self.selection = p = dialog.pick
            self.selected.setText(f"{p.first.name}   /   {p.second.name}   ·   EPSG {p.epsg}   ·   {p.datum}")
            self.clear()
        dialog.deleteLater()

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
        if mode == "files":
            if self.selection is None:
                self.select_files()
            if self.selection is None:
                return
            values["config"] = self.selection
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
        if not record.get("layers"):
            return
        has_map = len(record["layers"]) > 1
        has_stations = bool(record["profiles"])
        if not has_stations and not has_map:
            return
        self.log.setMaximumHeight(92)
        self.log.verticalScrollBar().setValue(0)
        self.maps.load(self.folder, record)
        self.jump.setVisible(has_map)
        self.preview.setTabVisible(1, has_map)
        self.preview.setTabVisible(0, has_stations)
        self.preview.setCurrentIndex(0 if has_stations else 1)
        self.preview.show()
        if not has_stations:
            return
        self.station.blockSignals(True)
        self.run_box.blockSignals(True)
        self.station.clear()
        self.run_box.clear()
        self.groups_by_run = defaultdict(list)
        self.station_index = {}
        for r in record["profiles"]:
            if r["cell_m"] is not None:
                station = (r["station"], r["face"])
                self.station_index.setdefault(station, len(self.station_index))
                self.groups_by_run[layer_key(r), station].append(r)
        for row in record["ranking"]:
            has_previous = bool(self.station_index[row["station"], row["face"]])
            self.sorted_rows[layer_key(row)].append(dict(row, has_previous=has_previous))
        for row in record["terrain"][1:]:
            self.run_box.addItem(layer_title(row), row)
        for station, face in self.station_index:
            self.station.addItem("측점   "+station_title(station, face), [station, face])
        if self.mode.currentData() == "demo":
            self.run_box.setCurrentIndex(2)
        self.station.blockSignals(False)
        self.run_box.blockSignals(False)
        self.select_run(initial=True)

    def select_run(self, *args, initial=False):
        r = self.run_box.currentData()
        if not r:
            return
        items = self.sorted_rows[layer_key(r)]
        self.review.model().set_rows(items)
        if initial:
            first = items[0]
            self.station.setCurrentIndex(self.station_index[first["station"], first["face"]])
        self.maps.pick(self.run_box.currentIndex())
        self.plot()

    def select_row(self, current, previous):
        if current.isValid():
            r = self.review.model().items[current.row()]
            self.station.setCurrentIndex(self.station_index[r["station"], r["face"]])

    def show_station(self):
        self.preview.setCurrentIndex(1)
        self.maps.maps.fit(self.chart.rows)

    def plot(self):
        r, station = self.run_box.currentData(), self.station.currentData()
        if not r or not station:
            return
        model = self.review.model()
        idx = model.indexes[tuple(station)]
        item = model.items[idx]
        if self.review.currentIndex().row() != idx:
            self.review.selectRow(idx)
        self.chart.rows = self.groups_by_run[layer_key(r), tuple(station)]
        self.chart.focus = item["point"]
        self.chart.update()
        self.maps.set_station(self.chart.rows, self.chart.focus)
        target = next(x for x in self.chart.rows if x["point"] == item["point"])
        dz = target["dz_m"]
        change = "지면 결측" if dz is None else f"높이차 {dz:+.3f} m"
        self.detail.setText(f"확인점 {item['point']}    {item['surface']}    횡거리 {item['offset_m']:.3f} m    "
                            f"{change}    ·    이 단면 보완 후보 {item['candidates']}개")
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
