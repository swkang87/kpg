"""지면 격자의 작업 범위. DXF는 좌표를 채우는 데 쓰고 계산에는 확인한 수치만 전달한다."""
from pathlib import Path

from PySide6.QtWidgets import QCheckBox, QFileDialog, QGridLayout, QHBoxLayout, QVBoxLayout, QWidget

from .config import InputError
from .desktop_widgets import button, label
from .tin_window import COORDS, FIELDS, bounds


class AreaInputs(QWidget):
    def __init__(self, dialog):
        super().__init__()
        self.dialog = dialog
        self.base = self.job = None
        self.source = dialog.paths["source"]
        self.edits = {key: dialog.values[key] for key in FIELDS}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(label("작업 범위 (m)", "title"))
        self.status = label("", "muted")
        self.status.setWordWrap(True)
        top.addWidget(self.status, 1)
        self.pick = button("현황 DXF에서 가져오기", "folder-open-outline", self.choose, "tool")
        top.addWidget(self.pick)
        top.addWidget(button("전체 사용", "close", self.clear, "tool"))
        layout.addLayout(top)
        coords = QGridLayout()
        for row, (axis, suffix) in enumerate((("동 E", "e"), ("북 N", "n"))):
            for col, (key, hint) in enumerate((("min_", "최소"), ("max_", "최대"))):
                field = self.edits[key+suffix]
                field.setPlaceholderText(hint)
                field.setAccessibleName(axis+" "+hint)
                coords.addWidget(label(axis+" "+hint, "muted"), row, 2*col)
                coords.addWidget(field, row, 2*col+1)
        coords.setColumnStretch(1, 2)
        coords.setColumnStretch(3, 2)
        coords.setColumnStretch(4, 1)
        coords.addWidget(label("사방 여유", "muted"), 0, 4)
        self.edits["margin"].setPlaceholderText("0 m")
        self.edits["margin"].setAccessibleName("사방 여유 (m)")
        coords.addWidget(self.edits["margin"], 1, 4)
        layout.addLayout(coords)
        self.metric_units = QCheckBox("DXF 단위 미지정 · 좌표가 m임을 확인했습니다.")
        layout.addWidget(self.metric_units)
        self.source.textChanged.connect(self.reset)
        self.reset()

    def reset(self):
        self.clear()
        self.setVisible(Path(self.source.text().strip()).suffix.lower() in (".tif", ".tiff"))

    def clear(self):
        if self.base:
            self.dialog.notice.setStyleSheet("")
            self.dialog.notice.setText("작업 범위를 초기화했습니다.")
        self.base = None
        self.metric_units.setChecked(False)
        self.metric_units.hide()
        self.status.setText("좌표를 비우면 전체")
        self.status.setToolTip("")
        for entry in self.edits.values():
            entry.clear()

    def choose(self):
        from .desktop import Job
        from .plan_base import BaseMap

        path, _ = QFileDialog.getOpenFileName(self, "작업 범위용 현황 DXF", "", "현황 DXF (*.dxf)")
        if not path:
            return
        self.status.setText("도면을 읽는 중...")
        self.dialog.setEnabled(False)
        self.job = Job(lambda job: BaseMap(path), self)
        self.job.finished.connect(self.loaded)
        self.job.start()

    def loaded(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.dialog.setEnabled(True)
        if job.error:
            self.status.setText("기존 입력 유지")
            self.dialog.warn(str(job.error))
            return
        self.base = job.result
        self.status.setText(self.base.path.name[:22])
        self.status.setToolTip(str(self.base.path))
        self.metric_units.setChecked(False)
        self.metric_units.setVisible(self.base.doc.units == 0)
        for key, value in zip(COORDS, self.base.bounds):
            self.edits[key].setText(str(value))
        ignored = sum(self.base.skipped.values())
        message = "모형 공간에서 읽은 도형의 외곽입니다. 좌표와 사면 여유를 확인하세요."
        if ignored:
            message += f"  미해석 객체 {ignored:,}개는 범위에서 제외했습니다."
        self.dialog.warn(message)
        self.edits["margin"].setFocus()

    def area(self):
        try:
            values = {k: float(w.text()) for k, w in self.edits.items() if w.text().strip()}
        except ValueError:
            raise InputError("작업 범위의 좌표와 여유는 m 단위 숫자로 입력하세요.") from None
        return bounds(values)

    def validate(self):
        if self.job:
            raise InputError("도면을 읽고 있습니다.")
        if self.base and self.base.doc.units == 0 and not self.metric_units.isChecked():
            raise InputError("현황 DXF의 실제 단위가 m인지 확인하세요.")
        return self.area()
