"""측량 후처리 공통 대화상자. 입력 경로와 표고 기준은 다른 현장에 자동 적용하지 않는다."""
import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QListWidget, QScrollArea, QVBoxLayout)

from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .field_tasks import TASKS, execute, read_preset


def _choose(parent, caption, pattern):
    if pattern:
        return QFileDialog.getOpenFileName(parent, caption, "", pattern)[0]
    return QFileDialog.getExistingDirectory(parent, caption)


class Settings(QDialog):
    def __init__(self, parent, command, initial=None):
        super().__init__(parent)
        self.command = command
        task = TASKS[command]
        self.setWindowTitle("현장 작업  |  " + task.title)
        self.resize(620, 568)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.addWidget(label(task.title, "hero"))
        note = label(task.note, "muted")
        note.setWordWrap(True)
        box.addWidget(note)
        scroller = QScrollArea()
        scroller.setWidgetResizable(True)
        page, body = panel("work", margin=5, gap=12)
        scroller.setWidget(page)
        scroller.setFrameShape(QScrollArea.Shape.NoFrame)
        box.addWidget(scroller, 1)
        self.paths = {}
        self.values = {}
        form = QFormLayout()
        form.setVerticalSpacing(8)
        body.addLayout(form)
        for src in task.sources:
            self._path(form, src.key, src.label, src.pattern)
        if initial:
            self.paths["source"].setText(str(initial))
        self._path(form, "output", "결과 상위 폴더", "")
        if command == "cad-sheets":
            body.addWidget(button("점군과 중심선으로 현장 YAML 만들기", "file-plus-outline", self._setup_route))
        body.addWidget(rule())
        row = QHBoxLayout()
        row.addWidget(label("계산 조건", "title"))
        row.addStretch()
        row.addWidget(button("조건 불러오기", "folder-outline", self.load_preset, "tool",
                             "이전에 저장한 settings.json을 불러옵니다"))
        body.addLayout(row)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        body.addLayout(form)
        for key, option in task.options.items():
            if option.choices:
                control = QComboBox()
                for code, title in option.choices:
                    control.addItem(title, code)
                control.setCurrentIndex(control.findData(option.default))
            else:
                control = QLineEdit()
                control.setObjectName("fieldValue")
                if option.default is None:
                    control.setPlaceholderText("선택")
                elif option.local:
                    control.setPlaceholderText("두 표고 자료에서 같은지 확인 후 직접 입력")
                else:
                    control.setText(str(option.default))
                if option.kind is not str:
                    control.setToolTip(f"{option.minimum} ~ {option.maximum}")
            form.addRow(option.label, control)
            self.values[key] = control
        body.addStretch()
        self.notice = label("결과는 매번 새 폴더에 저장됩니다.", "muted")
        self.notice.setWordWrap(True)
        box.addWidget(self.notice)
        bottom = QHBoxLayout()
        bottom.addStretch()
        bottom.addWidget(button("취소", "", self.reject))
        self.run_button = button("실행", "play", self.accept, "primary")
        bottom.addWidget(self.run_button)
        box.addLayout(bottom)
        for action in self.findChildren(type(self.run_button)):
            action.setAutoDefault(False)
        self.run_button.setDefault(True)

    def _setup_route(self):
        from .route_setup import launch

        data = self.parent().data
        path = launch(self, data.cloud_file if data else None)
        if path:
            self.paths["source"].setText(str(path))

    def _path(self, form, key, title, pattern):
        entry = QLineEdit()
        entry.setObjectName("fieldValue")
        entry.setClearButtonEnabled(True)
        self.paths[key] = entry

        def choose():
            name = _choose(self, title, pattern)
            if name:
                entry.setText(name)

        row = QHBoxLayout()
        row.addWidget(entry, 1)
        row.addWidget(button("", "folder-open-outline", choose, "tool", title))
        form.addRow(title, row)

    def warn(self, message):
        self.notice.setStyleSheet("color: #f5c17f")
        self.notice.setText(message)

    def load_preset(self):
        name = _choose(self, "계산 조건 불러오기", "저장한 설정 (settings.json)")
        if not name:
            return
        try:
            settings = read_preset(self.command, Path(name))
        except (OSError, ValueError) as exc:
            self.warn(str(exc))
            return
        for key, value in settings.items():
            w = self.values[key]
            if isinstance(w, QComboBox):
                w.setCurrentIndex(w.findData(value))
            else:
                w.setText("" if value is None else str(value))
        self.notice.setStyleSheet("")
        self.notice.setText("계산 조건을 불러왔습니다. 입력 자료와 현장 기준을 확인하세요.")

    def parameters(self):
        task = TASKS[self.command]
        inputs = {}
        for s in task.sources:
            path = self.paths[s.key].text().strip()
            if not path and s.optional:
                continue
            if not path or not (Path(path).is_file() if s.pattern else Path(path).is_dir()):
                raise InputError(f"{s.label} 경로를 확인하세요")
            inputs[s.key] = Path(path)
        output = self.paths["output"].text().strip()
        if not output:
            raise InputError("결과 상위 폴더를 선택하세요")
        settings = {}
        for key, opt in task.options.items():
            w = self.values[key]
            if opt.choices:
                value = w.currentData()
            else:
                text = w.text().strip()
                try:
                    value = None if not text and opt.default is None else opt.kind(text)
                except ValueError:
                    raise InputError(f"{opt.label} 숫자를 확인하세요") from None
            settings[key] = opt.validate(value)
        return dict(inputs=inputs, output=Path(output), options=settings)

    def accept(self):
        try:
            self.request = self.parameters()
        except InputError as exc:
            self.warn(str(exc))
            return
        super().accept()


def summary_line(folder):
    record = folder / "task.json"
    if record.exists():
        data = json.loads(record.read_text(encoding="utf-8"))
        stats = data["summary"]
        if data["command"] == "cad-sheets":
            return (f"횡단 {stats['drawn']}/{stats['stations']}개   ·   실측 대조 {stats['compared']}/{stats['measured']}점"
                    f"   ·   {stats['assessment']}   ·   경고 {stats['warnings']}건")
        if data["command"] == "earthwork":
            return (f"절토 {stats['cut']:,.3f} ㎥   ·   성토 {stats['fill']:,.3f} ㎥"
                    f"   ·   유효 면적 {stats['coverage']:.1%}   ·   단면 비교 면적 {stats['comparable_area']:,.1f} ㎡")
        if data["command"] == "quality-report":
            return (("합성 자료   ·   " if stats["synthetic"] else "")
                    + f"기준점 {stats['gcp']['points']}개   ·   검사점 {stats['check']['points']}개"
                    f"   ·   {stats['status']}   ·   검토 후보 {stats['candidates']}건")
        if data["command"] == "terrain":
            return (f"지면 관측 {stats['dtm_observed_cells']:,}칸   ·   보간 {stats['dtm_filled_cells']:,}칸"
                    f"   ·   삼각형 {stats['tin_faces']:,}개   ·   등고선 {stats['contours']:,}개")
    return ""


class Results(QDialog):
    """방금 계산한 실제 산출물 목록과 미리보기. 실행 파일은 열지 않는다."""
    def __init__(self, parent, title, folder):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("KPG  |  " + title)
        self.resize(920, 620)
        self.folder = folder
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 16, 18, 16)
        box.addWidget(label(title, "hero"))
        location = label(str(folder), "muted")
        location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        location.setWordWrap(True)
        box.addWidget(location)
        summary = summary_line(folder)
        if summary:
            box.addWidget(label(summary, "reading"))
        body = QHBoxLayout()
        self.files = QListWidget()
        self.files.setObjectName("results")
        self.files.setFixedWidth(235)
        body.addWidget(self.files)
        self.preview = label("미리보기", "muted")
        self.preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(50, 50)
        self.preview.setStyleSheet("background:#121c24; padding:8px;")
        self.preview.setWordWrap(True)
        body.addWidget(self.preview, 1)
        box.addLayout(body, 1)
        self.message = label("파일을 두 번 클릭하면 연결된 프로그램에서 엽니다.", "muted")
        row = QHBoxLayout()
        row.addWidget(self.message, 1)
        row.addWidget(button("결과 폴더", "folder-open-outline", lambda: self._open(folder)))
        row.addWidget(button("닫기", "", self.accept, "primary"))
        box.addLayout(row)
        self.pixmap = QPixmap()
        self.files.currentTextChanged.connect(self._select)
        self.files.itemDoubleClicked.connect(lambda item: self._open(folder / item.text()))
        files = [p.name for p in folder.iterdir() if p.is_file() and not p.is_symlink()]
        self.files.addItems(sorted(files, key=lambda s: (not s.endswith(".png"), s)))
        self.files.setCurrentRow(0)

    def _open(self, path):
        allowed = (".png", ".csv", ".dxf", ".pdf", ".xlsx", ".json", ".tif", ".xml", ".txt", ".geojson")
        if (path != self.folder and (path.suffix.lower() not in allowed or path.is_symlink())
                or not QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))):
            self.message.setText("결과 폴더에서 파일을 확인하세요.")

    def _select(self, name):
        self.pixmap = QPixmap(str(self.folder / name)) if name.endswith(".png") else QPixmap()
        if self.pixmap.isNull():
            self.preview.setText(name + "\n\n파일을 두 번 클릭하거나 결과 폴더를 여세요.")
        else:
            self._fit()

    def _fit(self):
        if not self.pixmap.isNull():
            self.preview.setPixmap(self.pixmap.scaled(self.preview.contentsRect().size(),
                                   Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()


def run_dialog(window, command):
    if window.job:
        return
    cloud = window.data.cloud_file if command == "terrain" and window.data else None
    dialog = Settings(window, command, cloud)
    result = dialog.exec()
    dialog.deleteLater()
    if not result:
        return
    options = dialog.request
    title = TASKS[command].title

    def done(folder):
        window.status.setText(f"{title} 완료   {folder}")
        window.console.appendPlainText(f"{title}   {folder}")
        Results(window, title, folder).open()

    window._run(f"{title} 작업 중", lambda job: execute(command, cancel=job.cancel, **options), done, field=True)
