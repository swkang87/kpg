"""명령행과 같은 입력·비교 규칙으로 만드는 관보 표준 토적표."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QFileDialog, QGridLayout,
                               QHBoxLayout, QHeaderView, QLineEdit, QProgressBar, QPushButton,
                               QTableView, QVBoxLayout)

from designcore.project import resource
from .design_road_dialog import _example
from .design_tools_dialog import _Results
from .desktop_widgets import button, label, panel

_COLUMNS = dict(title="공종", unit="단위", raw="구간합", display="표기 합계", previous="이전 구간합", delta="증감")


def _rows(record):
    changes = record["changes"] or {}
    for key, title in resource("resources/ledger.json")["labels"].items():
        if key not in record["totals"]:
            continue
        raw = record["totals"][key]
        value = record["display_totals"][key]
        yield dict(title=title, unit="㎡" if key.endswith("_m2") else "㎥",
                   raw="미산정" if raw is None else raw, display="미산정" if value is None else value,
                   previous=changes.get("before_totals", {}).get(key), delta=changes.get("totals", {}).get(key),
                   issue="산정 근거를 확인하세요" if raw is None else "")


class LedgerDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("KPG   |   관보 표준 토적표")
        self.resize(955, 670)
        self.job = self.folder = self.report = None
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.setSpacing(10)
        self.inputs, form = panel("work", margin=0, gap=9)
        box.addWidget(self.inputs)
        heading = QHBoxLayout()
        heading.addWidget(label("관보 표준 토적표", "hero"))
        heading.addWidget(label("1.0", "accent"))
        heading.addStretch()
        self.demo = button("최초판 예제", "file-document-outline", self._example)
        self.alternative = button("변경판 예제", "compare", self._alternative)
        heading.addWidget(self.demo)
        heading.addWidget(self.alternative)
        form.addLayout(heading)
        hint = label("도로·단지·야장 설계 입력, 계산 결과 또는 토적표 입력 JSON을 선택하세요. "
                     "두 판을 비교할 때는 이전 결과의 ledger.json을 지정하세요.", "muted")
        hint.setWordWrap(True)
        form.addWidget(hint)
        grid = QGridLayout()
        form.addLayout(grid)
        self.source = self._field(grid, 0, "현재 설계", "설계 입력 또는 결과 JSON")
        self.previous = self._field(grid, 1, "이전 결과", "선택 사항 · 비교할 판의 ledger.json")
        self.output = self._field(grid, 2, "결과 상위 폴더", "실행마다 새 폴더에 저장합니다", folder=True)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        box.addWidget(self.progress)
        bar = QHBoxLayout()
        self.status = label("", "value")
        self.status.setWordWrap(True)
        bar.addWidget(self.status, 1)
        self.detail = QComboBox()
        self.detail.addItems(["공종별 수량", "검토 사항"])
        self.detail.currentIndexChanged.connect(self._refresh)
        bar.addWidget(self.detail)
        box.addLayout(bar)
        self.table = QTableView()
        self.model = _Results(self.table)
        self.table.setModel(self.model)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setStyleSheet("QTableView { background:#172128; alternate-background-color:#1d2932;"
                                 "gridline-color:#31424e; } QHeaderView::section { background:#2a3944; padding:5px; }")
        box.addWidget(self.table, 1)
        self.location = label("", "muted")
        self.location.setWordWrap(True)
        self.location.setTextInteractionFlags(Qt.TextSelectableByMouse)
        box.addWidget(self.location)
        bar = QHBoxLayout()
        self.excel = button("엑셀 열기", "table-large", lambda: self._open("ledger.xlsx"))
        self.browse = button("저장 폴더", "folder-open-outline", lambda: self._open(""))
        self.close_button = button("닫기", "", self.reject)
        self.generate = button("토적표 생성", "play", self.start, "primary")
        bar.addWidget(self.excel)
        bar.addWidget(self.browse)
        bar.addStretch()
        bar.addWidget(self.close_button)
        bar.addWidget(self.generate)
        box.addLayout(bar)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self.clear_result()

    def _field(self, grid, row, title, hint, folder=False):
        field = QLineEdit()
        field.setAccessibleName(title)
        field.setObjectName("fieldValue")
        field.setClearButtonEnabled(True)
        field.setPlaceholderText(hint)
        field.textChanged.connect(self.clear_result)

        def choose():
            name = (QFileDialog.getExistingDirectory(self, title, field.text()) if folder else
                    QFileDialog.getOpenFileName(self, title, field.text(), "JSON (*.json)")[0])
            if name:
                field.setText(name)

        grid.addWidget(label(title), row, 0)
        grid.addWidget(field, row, 1)
        grid.addWidget(button("", "folder-open-outline", choose, "tool", title), row, 2)
        return field

    def _example(self):
        self.source.setText(str(_example().with_name("ledger.json")))
        self.previous.clear()

    def _alternative(self):
        first = _example().with_name("ledger.json")
        base = self.folder if self.report and Path(self.source.text()) == first else None
        self.source.setText(str(_example().with_name("ledger_next.json")))
        self.previous.setText(str(base / "ledger.json") if base else "")
        if not base:
            self._message("변경량을 보려면 이전 결과에 최초판 예제의 ledger.json을 지정하세요.", True)

    def _message(self, text, alert=False):
        self.status.setText(text)
        self.status.setStyleSheet("color:#ffbf70" if alert else "color:#65e1ce")

    def clear_result(self):
        self.folder = self.report = None
        self.excel.setEnabled(False)
        self.browse.setEnabled(False)
        self.location.clear()
        self.detail.setCurrentIndex(0)
        self.detail.setEnabled(False)
        self.model.reset(_COLUMNS, [])
        self._message("설계 원본을 보존합니다. 구간합과 표기 합계는 설계의 반올림 조건에 따라 다를 수 있습니다.")

    def _refresh(self):
        if self.report:
            if self.detail.currentIndex() == 0:
                self.model.reset(_COLUMNS, list(_rows(self.report)))
            else:
                self.model.reset({"issue": "검산표에 기록된 검토 사항"},
                                 [dict(issue=note) for note in self.report["issues"]])
            self.table.scrollToTop()

    def _busy(self, value):
        self.inputs.setEnabled(not value)
        self.generate.setEnabled(not value)
        self.close_button.setEnabled(not value)
        self.progress.setVisible(value)

    def start(self):
        from .desktop import Job
        from .design_ledger import run
        if self.job:
            return
        self.clear_result()
        src, out = Path(self.source.text().strip()), Path(self.output.text().strip())
        previous = Path(self.previous.text().strip()) if self.previous.text().strip() else None
        if not src.is_file() or (previous and not previous.is_file()):
            self._message("설계와 이전 결과의 파일 위치를 확인하세요.", True)
            return
        if not self.output.text().strip() or (out.exists() and not out.is_dir()):
            self._message("결과 상위 폴더를 지정하세요.", True)
            return
        self._busy(True)
        self._message("단면별 수량을 계산하고 표준 토적표를 만들고 있습니다.")
        self.job = Job(lambda job: run(src, out, previous), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        if job.error:
            self._message(str(job.error), True)
            return
        self.folder, self.report = job.result
        self.excel.setEnabled(True)
        self.browse.setEnabled(True)
        self.location.setText(str(self.folder))
        project = self.report["project"]
        n = len(self.report["issues"])
        self.detail.setEnabled(n > 0)
        self._message(f"{project['name']}   /   {project['revision']}   ·   {len(self.report['rows']):,}단면"
                      f"   ·   검토 사항 {n:,}건", bool(n))
        self._refresh()

    def _open(self, name):
        if self.folder:
            path = self.folder / name
            if path.is_symlink() or not path.exists() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path))):
                self._message("파일과 연결 프로그램을 확인하세요.", True)

    def done(self, result):
        if self.job:
            self._message("계산이 끝난 뒤 창을 닫을 수 있습니다.", True)
        else:
            super().done(result)


def launch(window):
    if getattr(window, "job", None):
        return
    dialog = LedgerDialog(window)
    try:
        dialog.exec()
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
