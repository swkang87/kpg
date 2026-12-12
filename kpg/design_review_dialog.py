"""실제 선형의 검토 대상과 이전 예외를 보여 주고 하나씩 다시 확인한다."""
from math import isfinite

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout,
                               QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout)

from .desktop_widgets import button, label, panel


def _value(row, key, unit):
    return "미입력" if row.get(key) is None else f"{row[key]:.6g} {unit}"


def _actual(row):
    if row["kind"] == "radius":
        return "평면 반경  " + _value(row, "radius_m", "m")
    return ("종곡선장  " + _value(row, "vcl_m", "m") + "    ·    종단경사  "
            + _value(row, "grade_in_pct", "%") + " → " + _value(row, "grade_out_pct", "%"))


def _past(event):
    row = event["before"]
    when = (row.get("reviewed_at") or "")[:16].replace("T", " ")
    info = [event["reason"], row["status"], _actual(row), row.get("reviewer"), when + " UTC" if when else ""]
    lines = ["   ·   ".join(filter(None, info))]
    for title, key in (("예외", "exception_reason"), ("메모", "review_note"), ("특기사항", "contract_notes")):
        if row.get(key):
            lines.append(f"{title}  {row[key]}")
    return "\n".join(lines)


class ReviewDialog(QDialog):
    def __init__(self, editor):
        super().__init__(editor)
        self.setWindowTitle("KPG   |   도로 설계기준 검토")
        self.resize(852, 568)
        self.rows = editor.record["reviews"]
        self.updated = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.addWidget(label("설계기준 검토", "hero"))
        self.target = QComboBox()
        for r in self.rows:
            kind = "반경" if r["kind"] == "radius" else "종곡선"
            self.target.addItem(f'{r["element"]}   ·   {kind}   ·   {r["station_m"]:.3f} m   /   {r["status"]}')
        top.addWidget(self.target, 1)
        layout.addLayout(top)
        details, box = panel("bottom", margin=12, gap=6)
        self.geometry = label("", "reading")
        self.status = label("", "value")
        self.status.setWordWrap(True)
        box.addWidget(self.geometry)
        box.addWidget(self.status)
        layout.addWidget(details)
        columns = QHBoxLayout()
        layout.addLayout(columns, 1)
        left = QFormLayout()
        left.setVerticalSpacing(7)
        columns.addLayout(left, 5)
        self.fields = {}
        for key, title in (("reviewer", "검토자"), ("scope", "적용 범위"), ("road_type", "도로 유형"),
                           ("design_speed_kmh", "설계속도 (km/h)"), ("max_superelevation_pct", "최대 편경사 (%)"),
                           ("contract_notes", "과업 특기사항"), ("review_note", "검토 메모"),
                           ("exception_reason", "예외 사유")):
            field = QLineEdit()
            field.setMinimumHeight(28)
            field.setPlaceholderText("선택 입력" if len(self.fields) >= 5 else "필수 입력")
            left.addRow(title, field)
            self.fields[key] = field
            field.textEdited.connect(self._edited)
        right = QVBoxLayout()
        columns.addSpacing(16)
        columns.addLayout(right, 4)
        right.addWidget(label("적용 근거", "title"))
        self.basis = label("", "muted")
        self.basis.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.basis.setWordWrap(True)
        right.addWidget(self.basis)
        right.addWidget(label("이전 검토 이력", "title"))
        self.history = QPlainTextEdit()
        self.history.setReadOnly(True)
        right.addWidget(self.history, 1)
        self.confirmed = QCheckBox("이 항목에 표시된 판본과 조항 및 과업 조건의 적용을 확인했습니다.")
        self.confirmed.toggled.connect(self._edited)
        layout.addWidget(self.confirmed)
        self.notice = label("", "soon")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        actions = QHBoxLayout()
        actions.addWidget(label("편집기에 반영한 뒤 ‘새 판 저장’으로 보관하세요. 최종 적합성은 별도 검토합니다.", "muted"))
        actions.addStretch()
        actions.addWidget(button("취소", "", self.reject))
        self.apply = button("검토 기록 반영", "", self._submit, "primary")
        actions.addWidget(self.apply)
        layout.addLayout(actions)
        self.target.currentIndexChanged.connect(self._select)
        first = next((i for i, r in enumerate(self.rows) if r["stale"]), 0)
        if first:
            self.target.setCurrentIndex(first)
        else:
            self._select(0)

    def _edited(self):
        # 다른 항목을 고르면서 작성 중인 예외 근거가 사라지는 일을 막는다.
        self.target.setEnabled(False)
        self.notice.setText("다른 항목을 선택하려면 현재 기록을 반영하거나 취소하세요.")

    def _select(self, i):
        r = self.rows[i]
        self.geometry.setText(f'{_actual(r)}     /     {r["start_m"]:.3f} ~ {r["end_m"]:.3f} m')
        message = r["message"]
        if (r["standard_id"] or "").startswith("KPG-"):
            message = message.replace(r["standard_id"] + " ", "")
        status = r["status"] + ("  /  참고 " + r["calculated_status"] if r["stale"] else "")
        self.status.setText(f"{status}   ·   {message}")
        rule = r["rule"]
        standard = r["standard"] or dict(rule, clause=rule[r["kind"]]["clause"])
        self.basis.setText("  ".join(str(standard.get(k) or "") for k in ("title", "clause", "edition"))
                           + "\n" + str(standard.get("source") or "출처 미입력"))
        self.history.setPlainText("\n\n".join(_past(h) for h in reversed(r["history"])) or "이전 이력이 없습니다.")
        for key, field in self.fields.items():
            field.setText("" if r.get(key) is None else str(r[key]))
        self.fields["max_superelevation_pct"].setEnabled(r["kind"] == "radius")
        self.confirmed.setChecked(False)
        self.target.setEnabled(True)
        self.notice.setText("예외 사유는 검토 기록에 남습니다. 변경된 조건을 확인하고 직접 반영하세요.")

    def _submit(self):
        row = self.rows[self.target.currentIndex()]
        if not self.confirmed.isChecked():
            self.notice.setText("적용 근거와 과업 조건을 확인한 뒤 확인란을 선택하세요.")
            return
        values = {k: v.text().strip() for k, v in self.fields.items()}
        try:
            speed = int(values.pop("design_speed_kmh"))
            slope = values.pop("max_superelevation_pct")
            slope = float(slope) if row["kind"] == "radius" else None
            if speed <= 0 or (slope is not None and (not isfinite(slope) or slope <= 0)):
                raise ValueError
        except ValueError:
            self.notice.setText("설계속도는 양의 정수, 반경 검토용 최대 편경사는 양수로 입력하세요.")
            return
        editor = self.parent()
        try:
            self.updated = editor.doc.review(editor.state, row["uid"], confirmed=True,
                                             design_speed_kmh=speed, max_superelevation_pct=slope, **values)
        except (ValueError, OSError, OverflowError) as exc:
            self.notice.setText(str(exc))
            return
        self.accept()
