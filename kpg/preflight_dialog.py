"""납품 전 토적표와 횡단 검수. 검산 결과만 보여 주고 승인 상태를 바꾸지 않는다."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QVBoxLayout)

from .desktop_widgets import button, label, panel, rule


def _run(project, output):
    from .preflight import run
    return run(project, output)


class PreflightDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = None
        self.setWindowTitle("KPG   |   납품 전 토적표·횡단 검수")
        self.resize(830, 546)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(label("납품 전 토적표·횡단 검수", "hero"))
        hint = label("토적표와 도면의 대조 대상을 지정한 프로젝트 JSON을 선택하세요. "
                     "XLSX와 DXF는 변환한 사본을 쓰세요. XLS는 LibreOffice가 설치된 경우만 지원합니다.", "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.inputs, box = panel("work", margin=0)
        form = QFormLayout()
        self.project, self.pick_project = self._field(form, "검수 프로젝트", "프로젝트 JSON (*.json)")
        self.output, self.pick_output = self._field(form, "결과 상위 폴더")
        box.addLayout(form)
        layout.addWidget(self.inputs)
        actions = QHBoxLayout()
        note = label("원본을 보존하고 새 폴더에 기록합니다. 납품 승인은 담당자가 결정합니다.", "muted")
        note.setWordWrap(True)
        actions.addWidget(note, 1)
        self.execute = button("검수 실행", "play", self.start, "primary")
        actions.addWidget(self.execute)
        layout.addLayout(actions)
        layout.addWidget(rule())

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.status = label("", "title")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setAccessibleName("검산 결과 요약")
        self.summary.setPlaceholderText("검수가 끝나면 여기에 검산 결과와 보류 건수가 표시됩니다.")
        layout.addWidget(self.summary, 1)
        self.path = label("", "muted")
        self.path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.path.setWordWrap(True)
        layout.addWidget(self.path)

        bottom = QHBoxLayout()
        self.files = {}
        for name, title, glyph in (("report.xlsx", "엑셀 검산표", "file-document-outline"),
                                   ("report.json", "검수 JSON", "file-document-outline"),
                                   ("overlay.png", "첫 비교 그림", "image-outline"),
                                   ("", "결과 폴더", "folder-open-outline")):
            action = button(title, glyph, lambda checked=False, file=name: self._open(file))
            self.files[name] = action
            bottom.addWidget(action)
        bottom.addStretch()
        self.close_button = button("닫기", "", self.reject)
        bottom.addWidget(self.close_button)
        layout.addLayout(bottom)
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        self._reset()

    def _field(self, form, title, file_filter=None):
        field = QLineEdit()
        field.setObjectName("fieldValue")
        field.setClearButtonEnabled(True)
        field.setAccessibleName(title)
        field.textChanged.connect(self._reset)

        def choose():
            name = (QFileDialog.getOpenFileName(self, title, field.text(), file_filter)[0]
                    if file_filter else QFileDialog.getExistingDirectory(self, title, field.text()))
            if name:
                field.setText(name)

        pick = button("찾아보기", "folder-open-outline", choose, tooltip=title + " 선택")
        line = QHBoxLayout()
        line.addWidget(field, 1)
        line.addWidget(pick)
        form.addRow(label(title), line)
        return field, pick

    def _reset(self):
        self.folder = None
        self.summary.clear()
        self.path.clear()
        self.status.setText("검수 대기")
        self.status.setStyleSheet("")
        for action in self.files.values():
            action.setEnabled(False)

    def _warn(self, text):
        self.status.setText(text)
        self.status.setStyleSheet("color:#ffc58a;")

    def _busy(self, busy):
        self.inputs.setEnabled(not busy)
        self.execute.setEnabled(not busy)
        self.close_button.setEnabled(not busy)
        self.progress.setVisible(busy)

    def start(self):
        from .desktop import Job
        if self.job:
            return
        self._reset()
        project = Path(self.project.text().strip())
        output = Path(self.output.text().strip())
        if project.suffix.lower() != ".json" or not project.is_file():
            self._warn("검수 프로젝트 JSON 파일을 선택하세요.")
            return
        if not self.output.text().strip() or (output.exists() and not output.is_dir()):
            self._warn("결과 상위 폴더를 지정하세요.")
            return
        self._busy(True)
        self.status.setText("토적표와 지정한 횡단을 검수하고 있습니다.")
        self.job = Job(lambda _: _run(project, output), self)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self._busy(False)
        if job.error:
            self._warn("검수를 마치지 못했습니다. 아래 내용을 확인하세요.")
            self.summary.setPlainText(str(job.error))
            return
        self.folder, result = job.result
        count = result["issue_count"]
        stats = f"보류 {count:,}건   ·   원표 대조 {len(result['rows']):,}행   ·   횡단 대조 {len(result['cad']):,}건"
        if count or result["status"] != "ready":
            self._warn(stats + "   |   보류 사유를 확인하세요.")
        else:
            self.status.setText(stats + "   |   담당자 검토가 필요합니다.")
        self.summary.setPlainText(result["summary"])
        self.path.setText(str(self.folder))
        for name, action in self.files.items():
            action.setEnabled(self._available(name))

    def _available(self, name):
        if not self.folder or self.folder.is_symlink() or not self.folder.is_dir():
            return False
        path = self.folder / name
        return not name or (not path.is_symlink() and path.is_file())

    def _open(self, name):
        if not self._available(name):
            self.files[name].setEnabled(False)
            self.path.setText(f"결과가 없거나 경로가 바뀌었습니다.   {self.folder}")
        elif not QDesktopServices.openUrl(QUrl.fromLocalFile(str((self.folder / name).absolute()))):
            self.path.setText(f"연결 프로그램을 확인하세요.   {self.folder / name}")

    def done(self, result):
        if self.job:
            self._warn("검수가 끝난 뒤 창을 닫을 수 있습니다.")
            return
        super().done(result)


def launch(parent):
    dialog = PreflightDialog(parent)
    try:
        dialog.exec()
    finally:
        if dialog.job:
            dialog.job.wait()
        dialog.deleteLater()
