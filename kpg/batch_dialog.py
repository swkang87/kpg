"""현장 작업 대기열을 구성하고 이전 실행에서 검증한 성공 결과를 재사용한다."""
from concurrent.futures import CancelledError
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QCompleter, QDialog,
                               QFileDialog, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from . import batch
from .config import InputError
from .desktop_widgets import button, label, rule
from .evidence import read_record
from .field_dialog import Results, Settings, _review_folder
from .field_tasks import TASKS


STATUS = {
    "pending": ("대기", "#a1b3bf"), "running": ("실행 중", "#8bbfff"),
    "success": ("성공", "#65e1ce"), "reused": ("재사용", "#a0d68a"),
    "failed": ("실패", "#ff9384"), "cancelled": ("중단", "#f5c17f"),
}


class ItemSettings(Settings):
    """개별 결과 경로 대신 대기열에서 고유한 이름을 받고 앞 작업 참조를 허용한다."""

    def __init__(self, parent, command, row):
        initial = parent.data.cloud_file if command == "terrain" and parent.data else None
        super().__init__(parent, command, initial)
        self.row = row
        self.run_button.setText("추가" if row == len(parent.jobs) else "변경 적용")
        self.notice.setText("앞 작업의 결과는 @작업명 또는 @작업명/파일명으로 입력합니다. 결과 폴더는 대기열에서 지정합니다.")
        choices = []
        for item in parent.jobs[:row]:
            base = "@" + item["name"]
            choices.append(base)
            if item["command"] == "terrain":
                choices.extend([base + "/dtm.tif", base + "/dsm.tif"])
            elif item["command"] == "surface-edit":
                choices.extend([base + "/edited.tif", base + "/surface.json"])
        for entry in self.paths.values():
            entry.setCompleter(QCompleter(choices, entry))
        if row < len(parent.jobs):
            item = parent.jobs[row]
            self.name.setText(item["name"])
            for key, entry in self.paths.items():
                entry.setText(str(item["inputs"].get(key) or ""))
            for key, value in item["options"].items():
                control = self.values[key]
                if isinstance(control, QComboBox):
                    control.setCurrentIndex(control.findData(value))
                else:
                    control.setText("" if value is None else str(value))
        else:
            names = {job["name"] for job in parent.jobs}
            i = 1
            while f"작업 {i}" in names:
                i += 1
            self.name.setText(f"작업 {i}")
        self.name.selectAll()
        self.name.setFocus()

    def _path(self, form, key, title, pattern):
        if key != "output":
            super()._path(form, key, title, pattern)
            return
        self.name = QLineEdit()
        self.name.setObjectName("fieldValue")
        form.insertRow(0, "작업 이름", self.name)

    def parameters(self):
        if self.area:
            self.area.validate()
        inputs = {k: w.text().strip() for k, w in self.paths.items() if w.text().strip()}
        options = {}
        for key, spec in TASKS[self.command].options.items():
            control = self.values[key]
            if spec.choices:
                options[key] = control.currentData()
            else:
                raw = control.text().strip()
                try:
                    options[key] = None if not raw and spec.default is None else spec.kind(raw)
                except ValueError:
                    raise InputError(f"{spec.label} 값을 확인하세요") from None
        jobs = self.parent().jobs.copy()
        jobs[self.row:self.row + 1] = [dict(name=self.name.text().strip(), command=self.command,
                                           inputs=inputs, options=options)]
        return batch.validate(jobs)


class BatchDialog(QDialog):
    updated = Signal(object, object)

    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("일괄 작업[*]  |  KPG")
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        self.resize(1040, 690)
        self.data = getattr(window, "data", None)
        self.jobs = []
        self.items = []
        self.dirty = False
        self.job = self.resume = self.folder = None
        self.updated.connect(self._progress)
        body = QVBoxLayout(self)
        body.setContentsMargins(20, 16, 20, 18)
        body.setSpacing(10)
        top = QHBoxLayout()
        top.addWidget(label("일괄 작업", "hero"))
        self.source = label("새 대기열", "muted")
        self.source.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        top.addWidget(self.source, 1)
        self.load = button("YAML 불러오기", "folder-outline", self.load_yaml)
        self.save = button("새 YAML 저장", "content-save-outline", self.save_yaml)
        self.previous = button("이전 실행 불러오기", "history", self.load_previous)
        for item in (self.load, self.save, self.previous):
            top.addWidget(item)
        body.addLayout(top)
        body.addWidget(rule())
        actions = QHBoxLayout()
        self.kind = QComboBox()
        for key, task in TASKS.items():
            self.kind.addItem(task.title, key)
        actions.addWidget(self.kind)
        self.add = button("추가", "plus", lambda: self.configure(len(self.jobs)))
        actions.addWidget(self.add)
        actions.addStretch()
        self.edit = button("편집", "pencil-outline", lambda: self.configure(self.table.currentRow()), "tool")
        self.remove = button("삭제", "delete-outline", lambda: self.reorder(0), "tool")
        self.up = button("", "arrow-up", lambda: self.reorder(-1), "tool", "위로 이동")
        self.down = button("", "arrow-down", lambda: self.reorder(1), "tool", "아래로 이동")
        self.result_button = button("결과 보기", "file-find-outline", self.show_result)
        for item in (self.edit, self.remove, self.up, self.down, self.result_button):
            actions.addWidget(item)
        body.addLayout(actions)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["순서", "작업 이름", "현장 작업", "입력 자료", "상태"])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setStyleSheet("""
            QTableWidget {background:#161f27; alternate-background-color:#1b262f;
                          selection-background-color:#24514e; border:1px solid #37454e;}
            QHeaderView::section {background:#2c3944; color:#a9bdca; border:none; padding:8px;}
            QTableWidget::item {padding:5px;}
        """)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(40)
        header = self.table.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        for col, width in ((0, 55), (1, 165), (2, 205), (4, 100)):
            self.table.setColumnWidth(col, width)
        self.table.currentCellChanged.connect(self._controls)
        self.table.cellDoubleClicked.connect(self._double_click)
        body.addWidget(self.table, 1)
        self.mode = label("작업을 추가하면 위에서 아래 순서로 실행합니다.", "muted")
        self.mode.setWordWrap(True)
        body.addWidget(self.mode)
        path = QHBoxLayout()
        path.addWidget(label("결과 상위 폴더", "value"))
        self.output = QLineEdit()
        self.output.setObjectName("fieldValue")
        self.output.setPlaceholderText("실행할 때마다 이 위치 아래 새 폴더를 만듭니다.")
        path.addWidget(self.output, 1)
        self.browse = button("", "folder-open-outline", self.choose_folder, "tool", "결과 상위 폴더 선택")
        path.addWidget(self.browse)
        self.keep = QCheckBox("오류 시 다음 작업 계속")
        path.addWidget(self.keep)
        body.addLayout(path)
        self.progress = QProgressBar()
        self.progress.setFixedHeight(5)
        self.progress.setTextVisible(False)
        body.addWidget(self.progress)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(1500)
        self.log.setFixedHeight(106)
        self.log.setPlaceholderText("진행 기록과 오류가 여기에 표시됩니다.")
        body.addWidget(self.log)
        bottom = QHBoxLayout()
        self.summary = label("", "accent")
        bottom.addWidget(self.summary, 1)
        self.open_folder = button("실행 폴더", "folder-open-outline", self.show_folder, "tool")
        self.stop = button("중단", "stop", self.interrupt, "stop")
        self.run = button("일괄 실행", "play", self.start, "primary")
        for item in (self.open_folder, self.stop, self.run):
            bottom.addWidget(item)
        body.addLayout(bottom)
        for item in self.findChildren(QPushButton):
            item.setAutoDefault(False)
        self._display(0)

    def _controls(self):
        row = self.table.currentRow()
        idle = self.job is None
        selected = idle and 0 <= row < len(self.jobs)
        for item in (self.load, self.previous, self.add, self.kind, self.output, self.browse, self.keep):
            item.setEnabled(idle)
        self.edit.setEnabled(selected)
        self.remove.setEnabled(selected)
        self.up.setEnabled(selected and row > 0)
        self.down.setEnabled(selected and row + 1 < len(self.jobs))
        self.run.setEnabled(idle and bool(self.jobs))
        self.run.setText("이어서 실행" if self.resume else "일괄 실행")
        self.save.setEnabled(idle and bool(self.jobs))
        self.stop.setVisible(not idle)
        self.open_folder.setEnabled(bool(self.folder))
        self.result_button.setEnabled(selected and row < len(self.items)
                                      and self.items[row]["status"] in ("success", "reused"))

    def _display(self, row):
        self.items = []
        self.table.setRowCount(len(self.jobs))
        self.progress.setRange(0, max(1, len(self.jobs)))
        self.progress.setValue(0)
        for i, job in enumerate(self.jobs):
            inputs = "   ·   ".join(str(v) for v in job["inputs"].values())
            for col, value in enumerate((str(i+1), job["name"], TASKS[job["command"]].title, inputs, "대기")):
                cell = QTableWidgetItem(value)
                cell.setToolTip(value)
                self.table.setItem(i, col, cell)
        self.table.selectRow(min(row, len(self.jobs)-1))
        self.summary.setText(f"대기 {len(self.jobs)}건")
        self.setWindowModified(self.dirty)
        self._controls()

    def _change(self, jobs, row):
        if jobs == self.jobs:
            return
        self.jobs = jobs
        self.dirty = True
        self.resume = self.folder = None
        self.mode.setText("편집한 목록은 처음부터 새로 실행합니다. 작업을 참조할 때는 앞 작업 이름에 @를 붙이세요.")
        self._display(row)

    def configure(self, row):
        if self.job or row < 0:
            return
        command = self.kind.currentData() if row == len(self.jobs) else self.jobs[row]["command"]
        form = ItemSettings(self, command, row)
        if form.exec():
            self._change(form.request, row)
        form.deleteLater()

    def reorder(self, step):
        row = self.table.currentRow()
        jobs = self.jobs.copy()
        selected = jobs.pop(row)
        if step:
            jobs.insert(row + step, selected)
        try:
            self._change(batch.validate(jobs) if jobs else [], row + step)
        except InputError as exc:
            self.log.appendPlainText(str(exc))

    def _double_click(self, row, column):
        if self.result_button.isEnabled():
            self.show_result()
        elif self.edit.isEnabled():
            self.configure(row)

    def choose_folder(self):
        path = QFileDialog.getExistingDirectory(self, "결과 상위 폴더", self.output.text())
        if path:
            self.output.setText(path)

    def _discard(self):
        if not self.dirty or not self.jobs:
            return True
        choice = QMessageBox.question(self, "대기열 저장", "변경한 작업 목록을 새 YAML 파일로 저장할까요?",
                                      QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard
                                      | QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Cancel)
        if choice == QMessageBox.StandardButton.Save:
            return self.save_yaml()
        return choice == QMessageBox.StandardButton.Discard

    def _source(self, path):
        self.source.setText(path.name)
        self.source.setToolTip(str(path))
        self.dirty = False
        self.setWindowModified(False)

    def save_yaml(self):
        path, _ = QFileDialog.getSaveFileName(self, "새 대기열로 저장", "batch.yaml", "대기열 (*.yaml *.yml)",
                                              options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return False
        path = Path(path)
        if not path.suffix:
            path = path.with_suffix(".yaml")
        try:
            batch.save_plan(path, self.jobs)
        except FileExistsError:
            self.log.appendPlainText("이미 있는 파일입니다. 새 이름으로 저장하세요.")
            return False
        except (OSError, ValueError) as exc:
            self.log.appendPlainText(str(exc))
            return False
        self._source(path)
        self.log.appendPlainText(f"대기열 저장   {path}")
        return True

    def load_yaml(self):
        path, _ = QFileDialog.getOpenFileName(self, "대기열 불러오기", "", "대기열 (*.yaml *.yml)")
        if path:
            self._load(Path(path), False)

    def load_previous(self):
        path = QFileDialog.getExistingDirectory(self, "batch.json이 있는 이전 실행 폴더", self.output.text())
        if path:
            self._load(Path(path), True)

    def _load(self, path, previous):
        try:
            jobs = batch.previous_plan(path) if previous else batch.load_plan(path)
            record = batch.read_batch(path) if previous else None
        except (OSError, ValueError) as exc:
            self.log.appendPlainText(str(exc))
            return
        if not self._discard():
            return
        self._source(path)
        self.jobs = jobs
        self.resume = self.folder = path if previous else None
        self.log.clear()
        self._display(0)
        if previous:
            self.output.setText(str(path.parent))
            self.keep.setChecked(record.get("keep_going", False))
            self._progress(path, record)
            self.mode.setText("이전 실행 기록입니다. 검증된 성공 결과를 재사용합니다. 목록을 변경하면 처음부터 실행합니다.")
        else:
            self.mode.setText("불러온 작업의 입력 자료와 현장 조건을 확인한 뒤 실행하세요.")
        self.log.appendPlainText(f"대기열 불러옴   {path}")

    def start(self):
        if self.job or not self.jobs:
            return
        output = self.output.text().strip()
        if not output:
            self.log.appendPlainText("결과 상위 폴더를 지정하세요.")
            self.output.setFocus()
            return
        jobs, resume, keep = self.jobs, self.resume, self.keep.isChecked()

        def execute(job):
            return batch.run_batch(jobs, Path(output), resume=resume, keep_going=keep,
                                   cancel=job.cancel, log=job.line.emit, progress=self.updated.emit)

        self.folder = None
        self.log.clear()
        self.mode.setText("작업 중에는 목록을 변경할 수 없습니다. 중단하면 완료된 작업은 남습니다.")
        self._display(0)
        self._start_job(execute, self._finished)

    def _start_job(self, task, finished):
        from .desktop import Job

        self.job = Job(task, self)
        self.job.line.connect(self.log.appendPlainText)
        self.job.finished.connect(finished)
        self.stop.setEnabled(True)
        self._controls()
        self.job.start()

    def _progress(self, folder, data):
        self.folder = Path(folder)
        self.items = data["items"]
        completed = 0
        for i, item in enumerate(self.items):
            status = item["status"]
            text, color = STATUS[status]
            cell = self.table.item(i, 4)
            cell.setText(text)
            cell.setForeground(QColor(color))
            cell.setToolTip(str(item.get("error") or item.get("result") or text))
            if status == "running" and self.job:
                self.table.selectRow(i)
            if status in ("success", "reused", "failed"):
                completed += 1
        self.progress.setValue(completed)
        self.summary.setText("    ·    ".join(f"{text} {count}건" for state, (text, _) in STATUS.items()
                              if (count := sum(item["status"] == state for item in self.items))))
        self._controls()

    def interrupt(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self.mode.setText("작업 중단을 기다리고 있습니다.")

    def _finished(self):
        job, self.job = self.job, None
        job.deleteLater()
        if job.result:
            self.folder = Path(job.result)
        if self.folder:
            try:
                record = batch.read_batch(self.folder)
                self._progress(self.folder, record)
                self.resume = self.folder if record["status"] != "completed" else None
            except (ValueError, OSError) as exc:
                self.log.appendPlainText(f"실행 기록을 확인하세요. {exc}")
            self.log.appendPlainText(f"실행 폴더   {self.folder}")
        if job.error:
            self.log.appendPlainText("일괄 작업을 중단했습니다." if isinstance(job.error, CancelledError)
                                     else f"일괄 작업 오류   {job.error}")
        if self.resume:
            self.mode.setText("이어서 실행하면 확인된 성공 결과를 재사용합니다. 목록을 변경하면 처음부터 실행합니다.")
        else:
            self.mode.setText("실행 기록을 확인하세요. 성공한 항목은 두 번 클릭하여 결과를 볼 수 있습니다.")
        self._controls()

    def show_folder(self):
        if self.folder and not QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))):
            self.log.appendPlainText(f"실행 폴더를 열 수 없습니다. {self.folder}")

    def show_result(self):
        row = self.table.currentRow()
        if self.job or row < 0 or row >= len(self.items) or not self.items[row].get("result"):
            return
        item = self.items[row]
        path = Path(item["result"])

        def verify(job):
            folder, title, checked = _review_folder(path, job.cancel)
            record = read_record(folder / "task.json")
            if (not checked or folder != path or record.get("command") != item["command"]
                    or record.get("record_sha256") != item.get("digest")):
                raise InputError("실행 기록과 대기열에 저장한 결과가 일치하지 않습니다.")
            return folder, title

        self._before_review = self.mode.text()
        self.mode.setText("실행 기록과 결과 파일을 대조하고 있습니다.")
        self._start_job(verify, self._reviewed)

    def _reviewed(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.mode.setText(self._before_review)
        self._controls()
        if job.cancel.is_set() or isinstance(job.error, CancelledError):
            self.log.appendPlainText("결과 확인을 중단했습니다.")
            return
        if job.error:
            self.log.appendPlainText(f"결과 확인 실패   {job.error}")
            return
        folder, title = job.result
        try:
            Results(self, title, folder).open()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.log.appendPlainText(f"결과를 읽지 못했습니다. {exc}")

    def reject(self):
        if self.job:
            self.interrupt()
        elif self._discard():
            super().reject()


def launch(window):
    if not window.job:
        dialog = BatchDialog(window)
        dialog.exec()
        dialog.deleteLater()
