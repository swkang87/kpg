"""설정 파일을 직접 쓰지 않는 두 처리판 입력 화면."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLineEdit,
                               QSpinBox, QVBoxLayout, QWidget)

from .desktop_widgets import button, label, rule
from .precision_files import Selection, prepare


def _field(placeholder):
    entry = QLineEdit()
    entry.setObjectName("fieldValue")
    entry.setPlaceholderText(placeholder)
    return entry


class Picker(QDialog):
    def __init__(self, parent=None, previous=None):
        super().__init__(parent)
        self.pick = None
        self.setWindowTitle("비교 자료 선택")
        self.resize(800, 490)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(10)
        layout.addWidget(label("두 지형 불러오기", "brand"))
        layout.addWidget(label("좌표계가 같은 LAS·LAZ 또는 지면 GeoTIFF를 선택합니다. 실측 횡단이 있으면 토공량도 비교합니다.", "muted"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        for i, title in enumerate(("처리판 이름", "지형 파일", "", "지면 분류")):
            grid.addWidget(label(title, "accent"), 0, i)
        self.names, self.ground, self.files = [], [], {}
        for i, name in enumerate(("KPG", "Matic")):
            field = _field("처리판")
            field.setText(name)
            field.setMaximumWidth(136)
            self.names.append(field)
            grid.addWidget(field, i+1, 0)
            count = QSpinBox()
            count.setRange(0, 255)
            count.setValue(2)
            count.setToolTip("점군의 지면 분류 번호입니다. DTM에는 적용되지 않습니다.")
            self.ground.append(count)
            grid.addWidget(count, i+1, 3)
            self._row(grid, i+1, ("first", "second")[i], "", "LAS · LAZ · TIF")
        self._row(grid, 3, "sections", "실측 횡단", "선택 사항 · 좌표와 토공고가 있는 횡단 CSV")
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        options = QHBoxLayout()
        self.datum, self.steps, self.limit = (_field("공통 표고 기준명"), _field("예   0.25, 0.5, 1"), _field("미지정"))
        self.steps.setText("0.25, 0.5, 1")
        for title, field, weight in (("표고 기준", self.datum, 4), ("점군 격자 (m)", self.steps, 3),
                                     ("보완 후보 |높이차| (m)", self.limit, 2)):
            options.addWidget(label(title, "value"))
            options.addWidget(field, weight)
            field.textChanged.connect(self.changed)
        layout.addLayout(options)
        layout.addWidget(rule())
        self.include = QComboBox()
        self.include.addItems(["독립 검사점 표 생략", "독립 검사점도 함께 비교"])
        self.include.currentIndexChanged.connect(self.changed)
        layout.addWidget(self.include)
        self.point_box = QWidget()
        pts = QGridLayout(self.point_box)
        pts.setContentsMargins(0, 0, 0, 0)
        for i, (key, title) in enumerate((("checkpoints", "원측량표"), ("first_points", "첫 판 검사점"),
                                         ("second_points", "둘째 판 검사점"))):
            self._row(pts, i, key, title, "점명과 용도를 구분한 검사점 CSV")
        layout.addWidget(self.point_box)
        self.status = label("", "reading")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        notice = label("실측표는 동 E·북 N·표고 순서입니다. 점 용도, 표고 기준과 철거 조건을 확인하세요. 실행 시 입력 사본과 설정을 새 폴더에 저장합니다.", "muted")
        notice.setWordWrap(True)
        layout.addWidget(notice)
        footer = QHBoxLayout()
        self.use = button("확인한 자료 사용", "check", self.accept, "primary")
        self.verify = button("좌표계와 범위 확인", "map-marker-outline", self.inspect)
        footer.addWidget(button("닫기", None, self.reject))
        footer.addStretch()
        footer.addWidget(self.verify)
        footer.addWidget(self.use)
        layout.addLayout(footer)
        for field in (*self.names, *self.files.values()):
            field.textChanged.connect(self.changed)
        for field in self.ground:
            field.valueChanged.connect(self.changed)
        if previous:
            self.populate(previous)
        self.changed()

    def _row(self, layout, row, key, title, tip):
        if title:
            layout.addWidget(label(title, "value"), row, 0)
        self.files[key] = _field(tip)
        layout.addWidget(self.files[key], row, 1)
        layout.addWidget(button("찾기", "folder-open-outline", lambda: self.browse(key)), row, 2)

    def browse(self, key):
        form = "지형 (*.las *.laz *.tif *.tiff *.LAS *.LAZ *.TIF *.TIFF)" if key in ("first", "second") else "CSV (*.csv *.CSV)"
        location = self.files[key].text()
        path = QFileDialog.getOpenFileName(self, "비교 자료 선택", location, form)[0]
        if path:
            self.files[key].setText(path)

    def populate(self, item):
        for key, field in self.files.items():
            field.setText(str(getattr(item, key) or ""))
        self.datum.setText(item.datum)
        self.steps.setText(", ".join(map(str, item.steps)))
        self.limit.setText("" if item.limit is None else str(item.limit))
        self.include.setCurrentIndex(int(bool(item.checkpoints)))
        for i, name in enumerate(item.names):
            self.names[i].setText(name)
            self.ground[i].setValue(item.ground[i])

    def changed(self):
        self.pick = None
        self.use.setEnabled(False)
        self.point_box.setVisible(bool(self.include.currentIndex()))
        for i, key in enumerate(("first", "second")):
            self.ground[i].setEnabled(Path(self.files[key].text()).suffix.lower() not in (".tif", ".tiff"))
        self.steps.setEnabled(any(g.isEnabled() for g in self.ground))
        self.limit.setEnabled(bool(self.files["sections"].text().strip()))
        self.status.setText("두 파일을 고르고 표고 기준을 입력한 뒤 좌표계와 범위를 확인하세요.")

    def inspect(self):
        values = {key: Path(f.text().strip()) if f.text().strip() else None for key, f in self.files.items()}
        if not self.include.currentIndex():
            for key in ("checkpoints", "first_points", "second_points"):
                values[key] = None
        try:
            if not values["first"] or not values["second"]:
                raise ValueError("지형 파일 두 개를 선택하세요")
            if self.include.currentIndex() and not values["checkpoints"]:
                raise ValueError("원측량표와 두 처리판의 검사점 표를 선택하세요")
            try:
                steps = tuple(float(s) for s in self.steps.text().split(",")) if self.steps.isEnabled() else ()
                limit = float(self.limit.text()) if self.limit.isEnabled() and self.limit.text().strip() else None
            except ValueError:
                raise ValueError("격자 간격과 후보 기준은 m 단위 숫자로 입력하세요") from None
            pick = Selection(**values, datum=self.datum.text().strip(), steps=steps, limit=limit,
                             names=tuple(f.text().strip() for f in self.names), ground=tuple(g.value() for g in self.ground))
            cfg, sources, bounds = prepare(pick)
            size = sum(p.stat().st_size for p in sources.values())
            self.pick = replace(pick, epsg=cfg["epsg"])
            w, s, e, n = bounds
            self.status.setText(f"EPSG {cfg['epsg']}   ·   공통 범위 {e-w:,.2f} × {n-s:,.2f} m   ·   입력 {size/2**20:,.1f} MiB\n"
                                f"동 {w:.3f} ~ {e:.3f} m      북 {s:.3f} ~ {n:.3f} m")
            self.use.setEnabled(True)
        except Exception as exc:
            self.changed()
            self.status.setText("확인 필요  "+str(exc))
