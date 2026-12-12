"""도면의 지반선과 지형지물 후보를 대조하고 승인 내역을 새 결과로 만든다."""
from collections import Counter
from concurrent.futures import CancelledError
from math import isfinite
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView,
                               QLineEdit, QMessageBox, QPushButton, QSizePolicy, QTableWidget,
                               QTableWidgetItem, QVBoxLayout)

from . import road_features as model
from .config import InputError
from .desktop_widgets import button, label, panel, rule
from .feature_dialog_chart import SectionChart, STATUS, decision, location

SIDE = {"L": "좌측", "R": "우측"}


def _cell(text, color=None, align=Qt.AlignCenter):
    item = QTableWidgetItem(text)
    item.setTextAlignment(align)
    item.setToolTip(text)
    if color:
        item.setForeground(QColor(color))
    return item


class FeatureDialog(QDialog):
    def __init__(self, parent, folder):
        super().__init__(parent)
        self.folder = Path(folder)
        self.session = self.job = self.output = None
        self.rows = []
        self.past, self.future = [], []
        self.changed = set()
        self.setWindowTitle("지형지물 검토  |  KPG")
        self.setWindowFlag(Qt.WindowMaximizeButtonHint)
        self.resize(1220, 790)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header, head = panel("header", horizontal=True)
        head.addWidget(label("지형지물 검토", "title"))
        self.summary = label("", "muted")
        self.summary.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        head.addWidget(self.summary, 1)
        self.undo = button("", "undo", self._undo, "tool", "실행 취소  Ctrl+Z")
        self.redo = button("", "redo", self._redo, "tool", "다시 실행  Ctrl+Y")
        self.save = button("새 결과 저장", "export-variant", self._save, "primary")
        for item in (self.undo, self.redo, self.save):
            head.addWidget(item)
        layout.addWidget(self.header)
        self.body, body = panel("body", horizontal=True, margin=0, gap=0)
        left, column = panel("home", margin=0, gap=0)
        body.addWidget(left, 1)
        self.navigation, nav = panel("bar", horizontal=True, margin=9, gap=6)
        nav.addWidget(label("측점", "muted"))
        self.previous = button("", "chevron-left", lambda: self._step(-1), "tool", "이전 측점  Page Up")
        self.station = QComboBox()
        self.station.setMinimumWidth(145)
        self.station.currentIndexChanged.connect(self._station_changed)
        self.following = button("", "chevron-right", lambda: self._step(1), "tool", "다음 측점  Page Down")
        self.position = label("", "muted")
        self.position.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.position.setMinimumWidth(110)
        self.next_unreviewed = button("다음 미검토", "skip-next", self._next)
        self.zoom = button("선택 확대", "magnify-plus-outline", self._zoom, "tab")
        self.zoom.setCheckable(True)
        for item in (self.previous, self.station, self.following):
            nav.addWidget(item)
        nav.addWidget(self.position, 1)
        nav.addWidget(self.zoom)
        nav.addWidget(self.next_unreviewed)
        column.addWidget(self.navigation)
        self.chart = SectionChart()
        self.chart.selected.connect(self._select)
        self.chart.snapped.connect(self._snap)
        self.chart.notice.connect(self._status)
        column.addWidget(self.chart, 3)
        self.table = self._make_table()
        column.addWidget(self.table, 2)
        body.addWidget(self._make_inspector())
        layout.addWidget(self.body, 1)
        bottom, footer = panel("bottom", horizontal=True, margin=10)
        self.note = label("", "muted")
        self.note.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        footer.addWidget(self.note, 1)
        self.stop = button("중단", "close", self._cancel, "stop")
        footer.addWidget(self.stop)
        layout.addWidget(bottom)
        for btn in self.findChildren(QPushButton):
            btn.setAutoDefault(False)
        for key, control in ((Qt.Key_PageUp, self.previous), (Qt.Key_PageDown, self.following)):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.activated.connect(control.click)
        self._open()

    def _make_table(self):
        table = QTableWidget(0, 7)
        table.setHorizontalHeaderLabels(["번호", "방향", "지형지물", "거리 (m)", "표고 (m)", "검토 상태", "선정 근거"])
        table.setStyleSheet("""
            QTableWidget { background:#18242d; alternate-background-color:#1b2934;
                border:none; selection-background-color:#285053; selection-color:white; outline:none; }
            QHeaderView::section { background:#283744; color:#bbceda; padding:7px 0; border:none; }
        """)
        table.setShowGrid(False)
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.SingleSelection)
        table.verticalHeader().hide()
        table.verticalHeader().setDefaultSectionSize(31)
        table.setMinimumHeight(120)
        header = table.horizontalHeader()
        header.setMinimumSectionSize(40)
        for col, width in enumerate((48, 52, 104, 93, 93, 92)):
            table.setColumnWidth(col, width)
        header.setSectionResizeMode(6, QHeaderView.Stretch)
        table.currentCellChanged.connect(lambda row, *_: self._inspect(row))
        return table

    def _make_inspector(self):
        right, side = panel("right", margin=15, gap=10)
        right.setFixedWidth(316)
        self.caption = label("", "muted")
        self.caption.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.title = label("", "reading")
        self.state = label("", "value")
        self.original = label()
        self.original.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.reason = label("", "muted")
        self.reason.setWordWrap(True)
        self.reason.setFixedHeight(55)
        self.reason.setAlignment(Qt.AlignTop)
        for item in (self.caption, self.title, self.state, rule(), label("처음 제안한 위치", "value"),
                     self.original, self.reason, rule()):
            side.addWidget(item)
        row = QHBoxLayout()
        self.approve = button("승인", "check", lambda: self._decide("approve"), "primary")
        self.exclude = button("제외", "close", lambda: self._decide("exclude"))
        self.reset = button("미검토", "", lambda: self._decide(None))
        for item in (self.approve, self.exclude, self.reset):
            row.addWidget(item)
        side.addLayout(row)
        self.correct = button("위치 정정", "pencil-outline", self._toggle_correction, "measure")
        self.correct.setCheckable(True)
        side.addWidget(self.correct)
        form = QFormLayout()
        self.offset, self.elevation = QLineEdit(), QLineEdit()
        for name, box in (("거리 (m)", self.offset), ("표고 (m)", self.elevation)):
            box.setObjectName("fieldValue")
            box.textChanged.connect(self._draft)
            form.addRow(label(name, "muted"), box)
        side.addLayout(form)
        self.hint = label("", "muted")
        self.hint.setWordWrap(True)
        side.addWidget(self.hint)
        row = QHBoxLayout()
        self.commit = button("정정 승인", "check", self._commit, "primary")
        self.discard = button("정정 취소", "", lambda: self._toggle_correction(False))
        row.addWidget(self.commit)
        row.addWidget(self.discard)
        side.addLayout(row)
        side.addStretch()
        notice = label("승인·정정 승인한 점만 승인 DXF에 넣습니다. 실측 원본과 기존 결과는 그대로 둡니다.", "muted")
        notice.setWordWrap(True)
        side.addWidget(notice)
        return right

    def _status(self, message):
        self.note.setText(message)
        self.note.setToolTip(message)

    def _run(self, message, action):
        from .desktop import Job
        self._status(message)
        self.header.setEnabled(False)
        self.body.setEnabled(False)
        self.stop.show()
        self.stop.setEnabled(True)
        self.job = Job(action, self)
        self.job.finished.connect(self._done)
        self.job.start()

    def _open(self, source=None):
        self._run("기존 결과와 도면의 해시를 검증하고 후보를 대조합니다.",
                  lambda job: model.open_result(self.folder, cancel=job.cancel, source=source))

    def _cancel(self):
        if self.job:
            self.job.cancel.set()
            self.stop.setEnabled(False)
            self._status("작업을 중단합니다.")

    def _done(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.stop.hide()
        self.header.setEnabled(True)
        self.body.setEnabled(True)
        if job.error or (not self.session and job.cancel.is_set()):
            if job.cancel.is_set() or isinstance(job.error, CancelledError):
                self._status("작업을 중단했습니다.")
            elif not self.session and isinstance(job.error, model.MissingSource):
                reply = QMessageBox.question(self, "종횡단 도면 위치 확인",
                                             f"{job.error}\n\n이동한 종횡단 도면 결과 폴더를 지정하시겠습니까?")
                if reply == QMessageBox.Yes:
                    name = QFileDialog.getExistingDirectory(self, "기존 종횡단 도면 결과 폴더 선택",
                                                            str(self.folder.parent))
                    if name:
                        self._open(Path(name))
                        return
            else:
                self._status(str(job.error))
                QMessageBox.warning(self, "지형지물 검토", str(job.error))
            if not self.session:
                super().reject()
        elif self.session is None:
            self._load(job.result)
        else:
            self.output = Path(job.result)
            self.accept()

    def _load(self, session):
        self.session = session
        self.edits = dict(session.edits)
        self.counts = Counter(decision(edit) for edit in self.edits.values())
        self.by_station = {name: [] for name in session.profiles}
        for row in session.rows:
            self.by_station[row["station"]].append(row)
        self.order = []
        self.position_by_id = {}
        for k, rows in enumerate(self.by_station.values()):
            rows.sort(key=lambda r: r["offset_m"])
            for i, row in enumerate(rows):
                self.position_by_id[row["id"]] = (k, i, len(self.order))
                self.order.append(row["id"])
        self.station.addItems(list(self.by_station))
        if self.order:
            self._show(next((key for key in self.order if key not in self.edits), self.order[0]))

    def _step(self, delta):
        k = self.station.currentIndex()+delta
        if 0 <= k < self.station.count():
            self.station.setCurrentIndex(k)

    def _station_changed(self, k):
        name = self.station.currentText()
        last = self.rows[self.index] if self.rows else None
        self.previous.setEnabled(k > 0)
        self.following.setEnabled(k < self.station.count()-1)
        self.rows = self.by_station[name]
        self.chart.set_section(self.session.profiles[name], self.session.gap, self.rows, self.edits)
        with QSignalBlocker(self.table):
            self.table.setRowCount(len(self.rows))
            for i in range(len(self.rows)):
                self._update_row(i)
        if self.rows:
            # 인접 측점으로 넘어가면 같은 쪽의 같은 지형지물을 먼저 대조한다.
            match = next((i for i, row in enumerate(self.rows)
                          if last and row["kind"] == last["kind"] and row["side"] == last["side"]), None)
            self._select(match if match is not None else 0)
            if last and match is None:
                self._status("같은 방향과 종류의 후보가 없는 측점입니다. 첫 후보를 표시합니다.")
        else:
            self._inspect(-1)

    def _update_row(self, i):
        row = self.rows[i]
        edit = self.edits.get(row["id"])
        status, color = STATUS[decision(edit)]
        x, z = location(row, edit)
        items = [_cell(str(i+1), color), _cell(SIDE[row["side"]]), _cell(model.LABELS[row["kind"]]),
                 _cell(f"{x:+.3f}"), _cell(f"{z:.3f}"), _cell(status, color),
                 _cell(row["reason"], align=Qt.AlignVCenter | Qt.AlignLeft)]
        for column, item in enumerate(items):
            self.table.setItem(i, column, item)

    def _select(self, index):
        with QSignalBlocker(self.table):
            self.table.setCurrentCell(index, 0)
        self._inspect(index)

    def _show(self, key):
        station, i, _ = self.position_by_id[key]
        self.station.setCurrentIndex(station)
        self._select(i)

    def _next(self):
        start = self.position_by_id[self.rows[self.index]["id"]][2]+1 if self.rows else 0
        for i in range(len(self.order)):
            key = self.order[(start+i) % len(self.order)]
            if key not in self.edits:
                self._show(key)
                break

    def _zoom(self):
        self.chart.select(self.index, self.zoom.isChecked())

    def _inspect(self, i):
        self.index = i
        self._zoom()
        distance = self.session.sections[self.station.currentText()]["station_m"]
        checked = sum(row["id"] in self.edits for row in self.rows)
        self.position.setText(f"{self.station.currentIndex()+1} / {self.station.count()}"
                              f"    ·    누가거리 {distance:,.2f} m    ·    검토 {checked}/{len(self.rows)}점")
        self.position.setToolTip(self.position.text())
        count = len(self.order)-len(self.edits)
        corrected = self.counts["correct"]
        approved = self.counts["approve"] + corrected
        self.summary.setText(f"전체 {len(self.order):,}점   ·   미검토 {count:,}점   ·   "
                             f"승인 {approved:,}점 (정정 {corrected:,}점 포함)   ·   제외 {self.counts['exclude']:,}점")
        self.summary.setToolTip(self.summary.text())
        self.next_unreviewed.setEnabled(count > 0)
        self.undo.setEnabled(bool(self.past))
        self.redo.setEnabled(bool(self.future))
        self.save.setEnabled(bool(self.changed))
        for widget in (self.approve, self.exclude, self.correct, self.zoom):
            widget.setEnabled(i >= 0)
        for widget in (self.offset, self.elevation, self.commit, self.discard, self.reset):
            widget.setEnabled(False)
        self.hint.setText("같은 쪽의 연속 구간에서 거리와 표고를 각각 1 m 이내로 정정할 수 있습니다.")
        if i < 0:
            self.caption.setText("후보 없음")
            self.caption.setToolTip("")
            self.reason.setToolTip("")
            self.title.setText("지반선 검토")
            for widget in (self.original, self.reason, self.state, self.offset, self.elevation):
                widget.clear()
            self._status("이 측점에는 제안된 지형지물이 없습니다.")
            return
        row = self.rows[i]
        edit = self.edits.get(row["id"])
        state, color = STATUS[decision(edit)]
        self.caption.setText(f"{row['station']}    /    후보 {i+1}    /    {SIDE[row['side']]}    /    {self.session.crs}")
        self.caption.setToolTip(self.caption.text() + "\n" + row["id"])
        self.title.setText(model.LABELS[row["kind"]])
        self.state.setStyleSheet(f"color:{color}")
        x, z = location(row, edit)
        change = (f"    거리 {x-row['offset_m']:+.3f}  ·  표고 {z-row['elevation_m']:+.3f} m"
                  if decision(edit) == "correct" else "")
        self.state.setText("●  " + state + change)
        self.original.setText(f"거리 {row['offset_m']:+.3f} m     표고 {row['elevation_m']:.3f} m\n"
                              f"E  {row['easting_m']:.3f} m\nN  {row['northing_m']:.3f} m")
        self.reason.setText(row["reason"])
        self.reason.setToolTip(row["reason"])
        self._snap(x, z)
        self.reset.setEnabled(bool(edit))
        self.approve.setEnabled(decision(edit) != "approve")
        self.exclude.setEnabled(decision(edit) != "exclude")
        self.approve.setText("원안 승인" if decision(edit) == "correct" else "승인")
        self._status("번호 또는 표에서 후보를 선택하세요. 각 지형지물은 따로 검토합니다."
                     + (f"   ·   저장 전 변경 {len(self.changed)}점" if self.changed else ""))

    def _snap(self, x, z):
        self.offset.setText(str(float(x)))
        self.elevation.setText(str(float(z)))

    def _toggle_correction(self, editing):
        self.correct.setChecked(editing)
        self.chart.picking = editing
        self.chart.draft = None
        self.navigation.setEnabled(not editing)
        self.table.setEnabled(not editing)
        self.header.setEnabled(not editing)
        if editing:
            for widget in (self.approve, self.exclude, self.reset):
                widget.setEnabled(False)
            for widget in (self.offset, self.elevation, self.commit, self.discard):
                widget.setEnabled(True)
            self.chart.select(self.index, True)
            self.hint.setText("지반점을 클릭하거나 값을 입력하세요. 정정 승인을 눌러야 반영됩니다.")
            self._status("정정 중    ·    같은 쪽의 연속 구간에서 거리·표고 각각 1 m 이내    ·    Esc로 정정 취소")
            self.offset.setFocus()
        else:
            self._inspect(self.index)

    def _draft(self):
        if not self.chart.picking:
            return
        self.chart.draft = self._values()
        self.chart.update()

    def _values(self):
        try:
            x, z = float(self.offset.text()), float(self.elevation.text())
            if isfinite(x) and isfinite(z):
                return x, z
        except ValueError:
            pass
        return None

    def _commit(self):
        values = self._values()
        if values is None:
            self._status("거리와 표고를 유한한 숫자로 입력하세요.")
            return
        self._decide("correct", offset_m=values[0], elevation_m=values[1])

    def _check_curb(self, row, edit):
        # 재계산에서 거부되는 상하 역전을 결정 시점에 알려 준다.
        if row["kind"] not in ("curb_top", "curb_bottom") or edit["decision"] == "exclude":
            return
        levels = {row["kind"]: location(row, edit)[1]}
        for other in self.rows:
            choice = self.edits.get(other["id"])
            if (other["id"] != row["id"] and other["side"] == row["side"]
                    and decision(choice) in ("correct", "approve")):
                levels[other["kind"]] = location(other, choice)[1]
        if "curb_top" in levels and "curb_bottom" in levels and levels["curb_top"] <= levels["curb_bottom"]:
            raise InputError("승인할 경계석 상단은 같은 쪽의 하단보다 높아야 합니다.")

    def _decide(self, action, **values):
        row = self.rows[self.index]
        key = row["id"]
        edit = dict(decision=action, **values) if action else None
        if edit:
            try:
                model.validate_edit(self.session, row, edit)
                self._check_curb(row, edit)
            except InputError as exc:
                self._status(str(exc))
                return
        if self.chart.picking:
            self._toggle_correction(False)
        old = self.edits.get(key)
        if edit != old:
            self.past.append((key, old, edit))
            self.future.clear()
            self._apply(key, edit)

    def _apply(self, key, edit):
        old = self.edits.pop(key, None)
        if old:
            self.counts[old["decision"]] -= 1
        if edit:
            self.edits[key] = edit
            self.counts[decision(edit)] += 1
        if edit == self.session.edits.get(key):
            self.changed.discard(key)
        else:
            self.changed.add(key)
        self._show(key)
        self._update_row(self.index)

    def _undo(self):
        key, before, after = self.past.pop()
        self.future.append((key, before, after))
        self._apply(key, before)

    def _redo(self):
        key, before, after = self.future.pop()
        self.past.append((key, before, after))
        self._apply(key, after)

    def _save(self):
        name = QFileDialog.getExistingDirectory(self, "새 지형지물 결과를 저장할 상위 폴더", str(self.folder.parent))
        if not name:
            return
        target = Path(name).resolve()
        if any(target.is_relative_to(path.resolve()) for path in (self.folder, self.session.source)):
            self._status("기존 지형지물 결과와 종횡단 도면 폴더 바깥을 지정하세요.")
            return
        edits = dict(self.edits)
        self._run("원본과 승인 내역을 검증하고 새 성과를 만듭니다.",
                  lambda job: model.rebuild(self.session, target, edits, cancel=job.cancel))

    def keyPressEvent(self, event):
        if self.session and not self.job:
            if self.chart.picking:
                if event.key() == Qt.Key_Escape:
                    self._toggle_correction(False)
                    return
            elif event.matches(QKeySequence.Undo):
                self.undo.click()
                return
            elif event.matches(QKeySequence.Redo) or event.keyCombination() == QKeySequence("Ctrl+Y")[0]:
                self.redo.click()
                return
        super().keyPressEvent(event)

    def reject(self):
        if self.job:
            self._cancel()
            return
        if self.changed or self.chart.picking:
            if QMessageBox.question(self, "지형지물 검토", "저장하지 않은 검토 내용을 버리시겠습니까?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        super().reject()


def launch(parent, folder):
    dialog = FeatureDialog(parent, folder)
    dialog.exec()
    dialog.deleteLater()
    return dialog.output
