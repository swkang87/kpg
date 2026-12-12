"""KPG 결과 폴더를 모아 로컬 ZIP으로 만들고 기존 ZIP의 무결성을 검사한다."""
from concurrent.futures import CancelledError
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QHBoxLayout, QLineEdit,
                               QListWidget, QProgressBar, QPushButton, QSizePolicy, QVBoxLayout)

from . import delivery
from .config import InputError
from .desktop_widgets import button, label, panel, rule


def _list():
    items = QListWidget()
    items.setObjectName("results")
    items.setTextElideMode(Qt.TextElideMode.ElideMiddle)
    return items


def _plan(job, sources, full):
    if job.cancel.is_set():
        raise CancelledError
    names = delivery.plan(sources, include_data=full)
    if job.cancel.is_set():
        raise CancelledError
    if not names:
        raise InputError("포함할 성과품이 없습니다. 결과 폴더와 내보내기 범위를 확인하세요.")
    return names


class DeliveryDialog(QDialog):
    def __init__(self, window=None, initial=None):
        super().__init__(window)
        self.job = self.created = None
        self.sources = []
        self.names = []
        self.setWindowTitle("납품 ZIP 만들기 및 검증  |  KPG")
        self.resize(924, 602)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 16, 20, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.addWidget(label("납품 ZIP", "hero"))
        head.addStretch()
        self.verify_button = button("기존 ZIP 검증", "shield-check-outline", self.verify)
        head.addWidget(self.verify_button)
        layout.addLayout(head)
        warning = label("성과품에 현장 좌표와 점명 등이 포함됩니다. 외부에 전달하기 전에 목록과 내용을 확인하세요. "
                        "ZIP은 지정한 폴더에만 저장됩니다.", "soon")
        warning.setWordWrap(True)
        layout.addWidget(warning)
        layout.addWidget(rule())

        self.form, body = panel("work", margin=0, gap=10)
        layout.addWidget(self.form, 1)
        columns = QHBoxLayout()
        columns.setSpacing(14)
        body.addLayout(columns, 1)
        left, right = QVBoxLayout(), QVBoxLayout()
        columns.addLayout(left, 4)
        columns.addLayout(right, 5)
        row = QHBoxLayout()
        self.source_count = label("", "title")
        row.addWidget(self.source_count)
        row.addStretch()
        self.add_button = button("추가", "folder-plus-outline", self.choose_source)
        self.remove_button = button("제거", "minus", self.remove, "tool")
        row.addWidget(self.add_button)
        row.addWidget(self.remove_button)
        left.addLayout(row)
        self.folders = _list()
        self.folders.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)
        self.folders.itemSelectionChanged.connect(self._buttons)
        left.addWidget(self.folders, 1)
        note = label("편집, 계산, 현장 비교의 결과 폴더를 하나씩 추가하세요.", "muted")
        note.setWordWrap(True)
        left.addWidget(note)
        row = QHBoxLayout()
        self.file_count = label("", "title")
        row.addWidget(self.file_count)
        row.addStretch()
        self.mode = QComboBox()
        self.mode.addItem("일반  ·  보고서와 도면", False)
        self.mode.addItem("전체  ·  격자와 점군 포함", True)
        self.mode.currentIndexChanged.connect(self.refresh)
        row.addWidget(self.mode)
        self.refresh_button = button("", "refresh", self.refresh, "tool", "미리보기 새로고침")
        row.addWidget(self.refresh_button)
        right.addLayout(row)
        self.files = _list()
        right.addWidget(self.files, 1)
        note = label("ZIP의 성과품 목록입니다. 납품 목록과 검증용 기록은 개수에서 제외합니다.", "muted")
        note.setWordWrap(True)
        right.addWidget(note)

        row = QHBoxLayout()
        row.addWidget(label("결과 상위 폴더", "value"))
        self.output = QLineEdit()
        self.output.setObjectName("fieldValue")
        self.output.setPlaceholderText("새 ZIP을 저장할 상위 폴더를 지정하세요")
        self.output.setClearButtonEnabled(True)
        self.output.textChanged.connect(self._buttons)
        row.addWidget(self.output, 1)
        self.browse = button("찾아보기", "folder-open-outline", self.choose_output)
        row.addWidget(self.browse)
        body.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedHeight(3)
        self.progress.setTextVisible(False)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.result, report = panel("bottom", margin=10)
        self.summary = label("", "reading")
        report.addWidget(self.summary)
        row = QHBoxLayout()
        self.location = QLineEdit()
        self.location.setObjectName("fieldValue")
        self.location.setReadOnly(True)
        row.addWidget(self.location, 1)
        row.addWidget(button("폴더 열기", "folder-open-outline", self.open_folder))
        report.addLayout(row)
        self.result.hide()
        layout.addWidget(self.result)

        bottom = QHBoxLayout()
        self.status = label("", "muted")
        self.status.setWordWrap(True)
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bottom.addWidget(self.status, 1)
        self.cancel_button = button("중단", "close", self.interrupt, "stop")
        self.cancel_button.hide()
        self.close_button = button("닫기", "", self.reject)
        self.create_button = button("ZIP 만들기", "archive-outline", self.create, "primary")
        for action in (self.cancel_button, self.close_button, self.create_button):
            bottom.addWidget(action)
        layout.addLayout(bottom)
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        if initial is not None:
            self.add(Path(initial))
        else:
            self.refresh()

    def _buttons(self):
        idle = self.job is None
        self.remove_button.setEnabled(bool(self.folders.selectedItems()))
        self.refresh_button.setEnabled(bool(self.sources))
        self.create_button.setEnabled(idle and bool(self.names) and bool(self.output.text().strip()))
        self.verify_button.setEnabled(idle)

    def _message(self, text, error=False):
        self.status.setStyleSheet("color: #f5c17f" if error else "")
        self.status.setText(text)

    def choose_source(self):
        start = str(self.sources[-1].parent) if self.sources else ""
        name = QFileDialog.getExistingDirectory(self, "실행 결과 폴더 추가", start)
        if name:
            self.add(Path(name))

    def add(self, folder):
        folder = Path(folder).absolute()
        if folder in self.sources:
            self.folders.setCurrentRow(self.sources.index(folder))
            self._message("이미 추가한 결과 폴더입니다.", True)
            return
        self.sources.append(folder)
        self.folders.addItem(str(folder))
        self.folders.setCurrentRow(len(self.sources) - 1)
        self.folders.currentItem().setToolTip(str(folder))
        self.refresh()

    def remove(self):
        rows = [i.row() for i in self.folders.selectedIndexes()]
        for row in sorted(rows, reverse=True):
            self.sources.pop(row)
            self.folders.takeItem(row)
        self.refresh()

    def choose_output(self):
        folder = QFileDialog.getExistingDirectory(self, "결과 상위 폴더", self.output.text())
        if folder:
            self.output.setText(folder)

    def refresh(self):
        self.names = []
        self.files.clear()
        self.file_count.setText("성과품 0개")
        self.source_count.setText(f"결과 폴더 {len(self.sources):,}개")
        self.result.hide()
        self._buttons()
        if not self.sources:
            self._message("결과 폴더를 추가하거나 기존 ZIP을 선택해 검증하세요.")
            return
        sources, full = self.sources.copy(), self.mode.currentData()
        self._run("성과품 목록 확인 중", lambda job: _plan(job, sources, full), self._preview)

    def _preview(self, names):
        self.names = names
        self.files.addItems(names)
        for i, name in enumerate(names):
            self.files.item(i).setToolTip(name)
        self.file_count.setText(f"성과품 {len(names):,}개")
        self._message("포함할 파일과 저장 위치를 확인하세요. 점군 편집 사본은 전체를 선택해야 포함됩니다.")

    def create(self):
        sources, full = self.sources.copy(), self.mode.currentData()
        output, names = Path(self.output.text().strip()), self.names.copy()

        def task(job):
            if _plan(job, sources, full) != names:
                raise InputError("성과품 목록이 바뀌었습니다. 새로고침한 뒤 다시 확인하세요.")
            return delivery.create(sources, output, include_data=full, cancel=job.cancel, log=job.line.emit)

        def created(path):
            self.created = path
            self._report(path, f"생성 및 검증 완료   ·   성과품 {len(names):,}개")

        self._run("납품 ZIP 생성 중", task, created)

    def verify(self):
        name, _ = QFileDialog.getOpenFileName(self, "기존 납품 ZIP 검증", self.output.text(), "납품 ZIP (*.zip)")
        if not name:
            return
        path = Path(name)

        def verified(info):
            self._report(path, f"검증 통과   ·   성과품 {info['count']:,}개   ·   압축 전 {info['size']:,}바이트")

        self._run("ZIP 검증 중", lambda job: delivery.verify(path, cancel=job.cancel, log=job.line.emit), verified)

    def _report(self, path, message):
        self.summary.setText(message)
        self.location.setText(str(path))
        self.result.show()
        self._message("검증은 ZIP 내부 파일의 무결성을 확인합니다. 현장 측량 정확도는 별도로 검토하세요.")

    def open_folder(self):
        folder = Path(self.location.text()).parent
        if not folder.is_dir() or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder))):
            self._message("결과 위치를 복사해 파일 탐색기에서 확인하세요.", True)

    def _run(self, text, task, done):
        from .desktop import Job
        if self.job is not None:
            return
        self.result.hide()
        self._message(text)
        self.form.setEnabled(False)
        self.progress.show()
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.close_button.hide()
        self.job = Job(task, self)
        self._buttons()
        self._done = done
        self.job.line.connect(self._log)
        self.job.finished.connect(self._finished)
        self.job.start()

    def _log(self, line):
        if self.job and not self.job.cancel.is_set():
            self._message(line)

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.form.setEnabled(True)
        self.progress.hide()
        self.cancel_button.hide()
        self.close_button.show()
        if isinstance(job.error, CancelledError):
            self._message("작업을 중단했습니다.")
        elif job.error is not None:
            self._message(f"작업 실패   {job.error}", True)
        elif job.result is None:
            self._message("작업이 결과 없이 종료되었습니다. 다시 시도하세요.", True)
        else:
            self._done(job.result)
        self._buttons()

    def interrupt(self):
        if self.job:
            self.job.cancel.set()
            self.cancel_button.setEnabled(False)
            self._message("작업 중단 중")

    def done(self, result):
        # Esc, 창 닫기, 상위 창에서 보낸 종료 요청 모두 작업이 끝난 다음에만 닫는다.
        if self.job:
            self.interrupt()
        else:
            super().done(result)


def launch(window, initial=None):
    if getattr(window, "job", None):
        return None
    dialog = DeliveryDialog(window, initial)
    try:
        dialog.exec()
        return dialog.created
    finally:
        # 상위 창이나 이벤트 루프가 먼저 종료될 때도 실행 중인 스레드를 파괴하지 않는다.
        if dialog.job:
            dialog.interrupt()
            dialog.job.wait()
        dialog.deleteLater()
