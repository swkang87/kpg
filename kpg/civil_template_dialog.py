"""도면 표제란과 용지, 축척을 별도의 JSON 서식으로 작성한다."""
import json
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QGridLayout,
                               QHBoxLayout, QLineEdit, QSpinBox, QVBoxLayout)

from .civil_sheets import DEFAULT_TEMPLATE, validate_template
from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .evidence import read_record


def save_template(path, values):
    data = validate_template(values)
    if not path.suffix:
        path = path.with_suffix(".json")
    if path.suffix.lower() != ".json":
        raise InputError("서식 파일 이름의 확장자는 .json으로 지정하세요")
    try:
        stream = path.open("x", encoding="utf-8", newline="\n")
    except FileExistsError as exc:
        raise InputError("이미 있는 서식입니다. 새 파일 이름을 지정하세요") from exc
    try:
        with stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path


class TemplateDialog(QDialog):
    def __init__(self, parent, values):
        super().__init__(parent)
        self.setWindowTitle("KPG  |  도면 서식")
        self.resize(800, 500)
        self.fields = {}
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 18, 22, 18)
        box.setSpacing(12)
        box.addWidget(label("도곽·표제란과 축척", "hero"))
        box.addWidget(label("용지는 가로 방향입니다. 도면 종류별로 축척 분모를 지정하세요.", "muted"))
        body = QHBoxLayout()
        left, form = panel("work", gap=10)
        form.addWidget(label("표제란", "title"))
        rows = QFormLayout()
        rows.setVerticalSpacing(10)
        form.addLayout(rows)
        for key, title in (("company", "회사"), ("project", "공사명"), ("number", "도면 번호 앞자리"),
                           ("author", "작성"), ("reviewer", "검토"), ("datum", "표고 기준")):
            entry = QLineEdit()
            entry.setObjectName("fieldValue")
            entry.setPlaceholderText("원본 기록 사용" if key == "datum" else "선택" if key in ("author", "reviewer") else "필수")
            rows.addRow(title, entry)
            self.fields[key] = entry
        form.addStretch()
        body.addWidget(left, 1)

        right, specs = panel("work", gap=10)
        specs.addWidget(label("용지와 축척", "title"))
        grid = QGridLayout()
        specs.addLayout(grid)
        for j, title in enumerate(("도면", "용지", "축척   1 /")):
            grid.addWidget(label(title, "muted"), 0, j)
        for i, (key, title) in enumerate((("plan", "평면"), ("profile", "종단 수평"),
                                         ("vertical", "종단 수직"), ("section", "횡단")), 1):
            grid.addWidget(label(title), i, 0)
            if key != "vertical":
                paper = QComboBox()
                paper.addItems(["A1", "A2", "A3"])
                self.fields[key+"_paper"] = paper
                grid.addWidget(paper, i, 1, 2 if key == "profile" else 1, 1)
            scale = QSpinBox()
            scale.setRange(10, 100000)
            scale.setSingleStep(10)
            self.fields[key+"_scale"] = scale
            grid.addWidget(scale, i, 2)
        self.fields["per_sheet"] = count = QSpinBox()
        count.setRange(1, 3)
        grid.addWidget(label("횡단도 한 장의 단면 수"), 5, 0, 1, 2)
        grid.addWidget(count, 5, 2)
        specs.addStretch()
        specs.addWidget(rule())
        self.reading = label("", "reading")
        self.reading.setWordWrap(True)
        specs.addWidget(self.reading)
        body.addWidget(right, 1)
        box.addLayout(body)
        self.notice = label("새 서식 파일에 저장합니다. 회사명과 작성·검토 이름은 출력 도면에 표시됩니다.", "muted")
        self.notice.setWordWrap(True)
        box.addWidget(self.notice)
        actions = QHBoxLayout()
        actions.addWidget(button("기본 서식", "restore", lambda: self._fill(DEFAULT_TEMPLATE)))
        actions.addStretch()
        actions.addWidget(button("취소", "", self.reject))
        save = button("새 서식 저장", "content-save-outline", self.accept, "primary")
        actions.addWidget(save)
        box.addLayout(actions)
        for w in self.findChildren(type(save)):
            w.setAutoDefault(False)
        save.setDefault(True)
        self.fields["number"].textChanged.connect(self._update)
        for key in ("vertical_scale", "profile_scale"):
            self.fields[key].valueChanged.connect(self._update)
        self._fill(validate_template(values))

    def _update(self):
        fields = self.fields
        ratio = fields["profile_scale"].value() / fields["vertical_scale"].value()
        self.reading.setText(f"첫 도면   {fields['number'].text().strip()}-001\n종단 수직 배율   {ratio:.3g}배")

    def _fill(self, values):
        for key, control in self.fields.items():
            if isinstance(control, QLineEdit):
                control.setText(values[key])
            elif isinstance(control, QComboBox):
                control.setCurrentText(values[key])
            else:
                control.setValue(values[key])
        self._update()

    def values(self):
        return validate_template({
            k: w.text() if isinstance(w, QLineEdit) else w.currentText() if isinstance(w, QComboBox) else w.value()
            for k, w in self.fields.items()
        })

    def accept(self):
        try:
            values = self.values()
            name = QFileDialog.getSaveFileName(self, "새 도면 서식 저장", "", "도면 서식 (*.json)",
                                               options=QFileDialog.Option.DontConfirmOverwrite)[0]
            if not name:
                return
            self.path = save_template(Path(name), values)
        except (OSError, ValueError) as exc:
            self.notice.setStyleSheet("color: #f5c17f")
            self.notice.setText(str(exc))
            return
        super().accept()


def launch(parent, source):
    try:
        values = read_record(Path(source), 65536) if source else {}
        dialog = TemplateDialog(parent, values)
    except (ValueError, OSError) as exc:
        parent.warn(f"도면 서식을 확인하세요. {exc}")
        return None
    return dialog.path if dialog.exec() == QDialog.DialogCode.Accepted else None
