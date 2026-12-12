"""원표 비교와 지형 검증의 실행 및 보류 사유 확인."""
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QFormLayout,
                               QHBoxLayout, QHeaderView, QLineEdit, QProgressBar, QPushButton,
                               QTableView, QVBoxLayout)

from .design_road_dialog import _example
from .desktop_widgets import button, label, panel


def _run(mode, source, reference, output):
    if mode == 1:
        from .design_ground import run
        return run(source, output)
    if mode == 2:
        from .design_road import run
        source, _ = run(_example(), output)
    from .design_audit import run
    return run(source, reference, output)


_TOTALS = {"alignment_id": "노선 / 블록", "item_name": "공종", "compared": "대조 구간",
           "reference_volume_m3": "원표 (㎥)", "kpg_volume_m3": "KPG (㎥)",
           "delta_volume_m3": "증감 (㎥)", "absolute_sum_m3": "절대차 합 (㎥)", "issue": "보류 사유"}
_QUALITY = {"stage": "구분", "surface": "지표", "targets": "대상", "valid": "유효",
            "bias_m": "편향 (m)", "rmse_m": "수직 RMSE (m)", "max_abs_m": "최대차 (m)", "review": "판정"}


_INTERVALS = {"alignment_id": "노선 / 블록", "item_name": "공종", "start_m": "시작 (m)",
              "station_m": "측점 (m)", "face": "구분", "delta_area_m2": "단면차 (㎡)",
              "delta_volume_m3": "구간차 (㎥)", "residual_m3": "역산차 (㎥)", "issue": "보류 사유"}
_FACE = {"single": "일반", "before": "직전", "after": "직후"}


class _Results(QAbstractTableModel):
    """대량의 정리표도 현재 보이는 행의 셀만 표시한다."""
    def __init__(self, parent):
        super().__init__(parent)
        self.reset(_TOTALS, [])

    def reset(self, columns, rows):
        self.beginResetModel()
        self.keys = tuple(columns)
        self.headers = tuple(columns.values())
        self.rows = rows
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.keys)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if role == Qt.DisplayRole and orientation == Qt.Horizontal:
            return self.headers[section]

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return
        row = self.rows[index.row()]
        key = self.keys[index.column()]
        value = row.get(key)
        if role == Qt.ForegroundRole and (row.get("issue") or row.get("review") == "미검증"):
            return QColor("#ffc58a")
        if role == Qt.TextAlignmentRole:
            return Qt.AlignVCenter | (Qt.AlignRight if isinstance(value, (int, float)) else Qt.AlignLeft)
        if role == Qt.ToolTipRole:
            return "\n".join(str(x) for x in (value, row.get("source_cell"), row.get("note"),
                                             row.get("issue")) if x is not None and x != "")
        if role == Qt.DisplayRole and value is not None:
            if key == "face":
                return _FACE.get(value, value)
            return f"{value:,.4f}" if isinstance(value, float) else str(value)


class DesignTools(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = None
        self.setWindowTitle("KPG   |   원표 비교 및 지형 검증")
        self.resize(952, 608)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        self.inputs, box = panel("work", margin=0, gap=10)
        top = QHBoxLayout()
        top.addWidget(label("설계 검증", "hero"))
        self.mode = QComboBox()
        self.mode.addItems(["원표와 KPG 결과 비교", "지형 표고 검증 및 보완", "합성 도로 계산 및 원표 비교 실습"])
        top.addWidget(self.mode, 1)
        self.example = button("지형 예제", "file-document-outline",
                              lambda: self.source.setText(str(_example().with_name("ground.json"))))
        top.addWidget(self.example)
        box.addLayout(top)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        box.addWidget(self.hint)
        self.form = QFormLayout()
        self.source_label = label("계산 결과 JSON")
        self.source = self._field(self.source_label, "JSON (*.json)")
        self.reference = self._field(label("정리 원표"), "정리 원표 (*.csv *.xlsx)")
        self.output = self._field(label("결과 상위 폴더"), None)
        box.addLayout(self.form)
        layout.addWidget(self.inputs)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = label("", "value")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.detail = QComboBox()
        self.detail.addItems(["공종별 합계", "측점별 차이", "구간차 절댓값 큰 순", "보류 단면"])
        self.detail.currentIndexChanged.connect(self._show_rows)
        layout.addWidget(self.detail)
        self.table = QTableView()
        self.model = _Results(self.table)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setStyleSheet("QTableView { background:#172128; alternate-background-color:#1d2932;"
                                 "gridline-color:#31424e; } QHeaderView::section { background:#2a3944; padding:5px; }")
        layout.addWidget(self.table, 1)
        self.path = label("", "muted")
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path.setWordWrap(True)
        layout.addWidget(self.path)
        actions = QHBoxLayout()
        self.open_report = button("검산표", "file-document-outline", self._report)
        self.open_folder = button("결과 폴더", "folder-open-outline", lambda: self._open(""))
        actions.addWidget(self.open_report)
        actions.addWidget(self.open_folder)
        actions.addStretch()
        self.close_button = button("닫기", "", self.reject)
        self.execute = button("검증 실행", "play", self.start, "primary")
        actions.addWidget(self.close_button)
        actions.addWidget(self.execute)
        layout.addLayout(actions)
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        self.mode.currentIndexChanged.connect(self._switch)
        self._switch(0)

    def _field(self, title, file_filter):
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setClearButtonEnabled(True)
        field.textChanged.connect(self._clear)

        def choose():
            name = (QFileDialog.getOpenFileName(self, title.text(), field.text(), file_filter)[0]
                    if file_filter else QFileDialog.getExistingDirectory(self, title.text(), field.text()))
            if name:
                field.setText(name)

        line = QHBoxLayout()
        line.addWidget(field, 1)
        line.addWidget(button("", "folder-open-outline", choose, "tool", "찾아보기"))
        self.form.addRow(title, line)
        return field

    def _switch(self, mode):
        self.source.clear()
        self.reference.clear()
        self.example.setVisible(mode == 1)
        self.form.setRowVisible(0, mode != 2)
        self.form.setRowVisible(1, mode == 0)
        self.source_label.setText("지형 검증 JSON" if mode == 1 else "계산 결과 JSON")
        self.hint.setText((
            "저장한 output 폴더의 road.json 또는 site.json을 선택하세요. 원표는 audit_road.csv 열 순서에 맞춰 정리하세요.",
            "설계와 실측점을 연결한 검증 JSON을 선택하세요. 표고 혼용이 의심되거나 근거가 부족하면 설계 사본을 발행하지 않습니다.",
            "합성 도로 road.json을 새로 계산해 audit_road.csv와 대조합니다. 독립 현장 검증에는 사용하지 않습니다.",
        )[mode])
        self.open_report.setText("지형 검증 그림" if mode == 1 else "엑셀 검산표")
        self._clear()

    def _clear(self):
        self.folder = None
        self.record = None
        self.detail.hide()
        self.detail.setCurrentIndex(0)
        columns = _QUALITY if self.mode.currentIndex() == 1 else _TOTALS
        self.model.reset(columns, [])
        self.open_folder.setEnabled(False)
        self.open_report.setEnabled(False)
        self.path.clear()
        self._message("원본은 유지하며 매번 새 결과 폴더를 만듭니다.")

    def _message(self, text, warning=False):
        self.status.setText(text)
        self.status.setStyleSheet("color:#ffbf70;" if warning else "color:#65e1ce;")

    def _busy(self, value):
        self.inputs.setEnabled(not value)
        self.close_button.setEnabled(not value)
        self.execute.setEnabled(not value)
        self.progress.setVisible(value)

    def start(self):
        from .desktop import Job
        if self.job:
            return
        self._clear()
        mode = self.mode.currentIndex()
        src, ref, out = [Path(field.text().strip()) for field in (self.source, self.reference, self.output)]
        if mode == 2:
            ref = _example().with_name("audit_road.csv")
        if (mode != 2 and not src.is_file()) or (mode != 1 and not ref.is_file()):
            self._message("입력 파일의 위치를 확인하세요.", True)
            return
        if not self.output.text().strip() or (out.exists() and not out.is_dir()):
            self._message("결과 상위 폴더를 지정하세요.", True)
            return
        self._busy(True)
        self._message("자료와 계산 근거를 대조하고 있습니다.")
        self.job = Job(lambda job: _run(mode, src, ref, out), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        if job.error:
            self._message(str(job.error), True)
            return
        self.folder, record = job.result
        self.record = record
        ground = self.mode.currentIndex() == 1
        if ground:
            self.model.reset(_QUALITY, record["surfaces"])
            self._message(record["assessment"], not record["transfer_ready"])
        else:
            self.detail.show()
            self._show_rows(0)
            self._message(f'대조 {len(record["rows"]):,}행   ·   보류 행과 합계 {record["issue_count"]:,}건'
                          f'   ·   역산 차이 {record["residual_count"]:,}건   ·   증감은 KPG에서 원표를 뺀 값입니다.'
                          ' 공종과 수량은 별도로 검토하세요.',
                          not record["quantity_complete"] or record["residual_count"])
        self.path.setText(str(self.folder))
        self.open_folder.setEnabled(True)
        self.open_report.setEnabled(True)

    def _show_rows(self, index):
        if self.record is None or "totals" not in self.record:
            return
        if index == 0:
            self.model.reset(_TOTALS, self.record["totals"])
            return
        rows = self.record["rows"]
        if index == 2:
            rows = sorted((r for r in rows if r.get("delta_volume_m3") is not None),
                          key=lambda r: -abs(r["delta_volume_m3"]))
        elif index == 3:
            rows = [r for r in rows if r.get("issue")]
        self.model.reset(_INTERVALS, rows)
        self.table.scrollToTop()

    def _report(self):
        self._open("ground.png" if self.mode.currentIndex() == 1 else "audit.xlsx")

    def _open(self, name):
        if self.folder:
            path = self.folder / name
            if path.is_symlink() or not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self._message("결과 위치와 파일 연결 프로그램을 확인하세요.", True)

    def done(self, result):
        if self.job:
            self._message("작업이 끝난 뒤 창을 닫을 수 있습니다.")
        else:
            super().done(result)
