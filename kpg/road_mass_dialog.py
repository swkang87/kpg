"""같은 측점의 직전·직후를 골라 사본에서만 편집한다."""
from copy import deepcopy
import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout,
                               QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from designcore.project import parse_json
from designcore.road_mass import rounded
from designcore.road_materials import ITEMS
from designcore.road_slopes import positive
from . import design_road
from .design_task import _file, _digest, _publish, _verify_inputs
from .desktop_widgets import button, label
from .road_mass import SCHEMA, snapshot
from .mass_adjust import apply_edits, FACE as _FACE
from .road_mass_example import from_road
from .mass_range import KINDS as _KIND, layers, save_review
from .road_navigation import StationField


_RESTORED = "토사절토 자동값 복원"


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _panel():
    widget = QWidget()
    widget.setObjectName("massPanel")
    widget.setStyleSheet("""
      QWidget#massPanel {background:#eef3f7;}
      #massPanel QLabel, #massPanel QCheckBox {color:#122f46; font-size:15px;}
      #massPanel QLabel#muted {color:#385367; font-size:14px;}
      #massPanel QLineEdit, #massPanel QComboBox, #massPanel QPlainTextEdit {
        background:white; color:#112638; border:1px solid #8ca3b4; padding:5px; font-size:15px;}
      #massPanel QLineEdit:focus {background:#fff5c9; border:2px solid #095b99; padding:4px;}
      #massPanel QLineEdit:disabled, #massPanel QComboBox:disabled {background:#dce6ef;color:#466279;}
      #massPanel QComboBox QAbstractItemView {background:white;color:#112638;selection-background-color:#095b99;
        selection-color:white;}
    """)
    return widget


def _field(value=""):
    field = StationField(str(value))
    field.setObjectName("fieldValue")
    return field


class MassDialog(QDialog):
    def __init__(self, parent, path, output, result=None):
        super().__init__(parent)
        self.path = _file(Path(path))
        self.output, self.saved = output, None
        raw = self.path.read_bytes()
        self.tracked = {self.path: _digest(raw)}
        self.data = data = parse_json(raw.decode("utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("도로 설계 JSON을 선택하세요")
        self.new = data.get("schema_version") == "KPG-road/1"
        if self.new:
            self.data = data = from_road(data, self.path, self.tracked)
        elif data.get("schema_version") != SCHEMA:
            raise ValueError("도로 설계 JSON을 선택하세요")
        for key in ("alignment", "terrain"):
            if "path" in data[key]:
                design_road._source(self.path.parent, data[key], self.tracked)
        self.rows = []
        self.saved_index = None
        self.pending = {}
        self.soil_edits = {}
        self.soil_modes = {}
        self.one_digit = data["policy"].get("soil_manual_digits") == 1
        self.loading = False
        if result and result.get("format") == "KPG-road-mass-result/1":
            if result["project_sha256"] != self.tracked[self.path] or any(
                    "path" in data[k] and result["input"][k]["sha256"] != self.tracked[
                        _file(self.path.parent/data[k]["path"])] for k in ("alignment", "terrain")):
                raise ValueError("방금 계산한 입력과 현재 자료가 다릅니다. 다시 계산하세요.")
            self.rows = result["sections"]
            self.totals = result["summaries"][0]
            self.calculated = result["input"]
        self.setWindowTitle("공종별 도로  |  표준횡단과 수량")
        self.resize(890, 690)
        layout = QVBoxLayout(self)
        layout.addWidget(label("표준횡단과 수량", "hero"))
        self.section = QComboBox()
        for r in self.rows:
            caption = f"{r['station_label']}    {_FACE[r['face']]}    /    {r['template']}"
            self.section.addItem(caption, caption)
        self.section.setVisible(bool(self.rows))
        layout.addWidget(self.section)
        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabWidget::pane { background: #21303a; border: 1px solid #3b515e; }
            QTabBar::tab { background: #293944; color: #c4d7e1; padding: 10px 18px; margin-right: 3px; }
            QTabBar::tab:selected { background: #164947; color: #7df1d9; border-bottom: 2px solid #58dfc8; }
            QTabBar::tab:hover { background: #32515b; }
            QLabel#muted { color: #b4c9d5; font-size: 13px; }
        """)
        layout.addWidget(self.tabs, 1)
        if self.rows:
            self._areas()
            self._widths()
        self.settings = _panel()
        form = QFormLayout(self.settings)
        self.survey = _field(data["survey_half_m"])
        form.addRow("조사 반폭 (m)", self.survey)
        self.policy = QPlainTextEdit(_json(data["policy"]))
        form.addRow("면적·환산 자릿수와 계수", self.policy)
        form.addRow(label("factors는 공종별 환산계수, loose_factors는 반출 운반용 L입니다. 미입력은 미검토로 남습니다.", "muted"))
        self.tabs.addTab(self.settings, "계산 조건")
        self.raw = QPlainTextEdit(_json({k:v for k,v in data.items() if k not in ("policy", "survey_half_m")}))
        self.tabs.addTab(self.raw, "설계 입력 전체")
        if self.rows:
            edit = QHBoxLayout()
            edit.addWidget(label("변경 사유", "muted"))
            self.note = _field()
            self.note.setPlaceholderText("수동 면적 또는 폭·경사를 바꾼 이유를 적으세요")
            edit.addWidget(self.note, 1)
            layout.addLayout(edit)
        self.info = label("", "reading")
        self.info.setWordWrap(True)
        self.info.setMinimumHeight(48)
        layout.addWidget(self.info)
        actions = QHBoxLayout()
        self.back = button("취소", "", self.reject)
        self.apply = button("사본 저장 후 계산", "play", self.save, "primary")
        actions.addStretch()
        actions.addWidget(self.back)
        actions.addWidget(self.apply)
        layout.addLayout(actions)
        for action in self.findChildren(QPushButton):
            action.setAutoDefault(False)
        if self.rows:
            self.select(0)
            self.section.currentIndexChanged.connect(self.select)
        elif self.new and "plan_edges" in data["templates"][data["template"]]:
            self.info.setText("계획 사본 · 포장 저면에서 좌우 사면을 연결합니다. 포장 합계와 노상 0 m를 사용합니다. 층별 배분은 미확인입니다.")
        elif self.new:
            self.info.setText("시산 사본입니다. 포장 합계는 기층에, 노상은 0으로 두었습니다. 철거 시점과 예시 사면, 조사 반폭을 확인하세요. 기존 도로 파일은 유지됩니다.")
        else:
            self.info.setText("단면별 편집은 계산 후에 표시됩니다. 수정할 입력을 확인하세요.")

    def _areas(self):
        tab = _panel()
        panel = QVBoxLayout(tab)
        bar = QHBoxLayout()
        self.series = QCheckBox("한 항목만 입력   F3")
        self.series.setShortcut(QKeySequence("F3"))
        self.item = QComboBox()
        self.item.setMinimumWidth(138)
        self.item.setAccessibleName("연속 입력 공종")
        for key, name in ITEMS.items():
            self.item.addItem("1. 토사절토" if key == "soil" else name, key)
        self.item.setEnabled(False)
        bar.addWidget(self.series)
        bar.addWidget(self.item)
        self.exchange = button("엑셀 입출력 · 보조기능", "file-excel-outline", self.adjust)
        bar.addWidget(self.exchange)
        bar.addStretch()
        self.progress = label("PgUp / PgDn   단면 이동", "muted")
        bar.addWidget(self.progress)
        panel.addLayout(bar)
        grid = QGridLayout()
        panel.addLayout(grid, 1)
        grid.setContentsMargins(22, 13, 22, 16)
        for i, weight in enumerate([2, 3, 3, 4]):
            grid.setColumnStretch(i, weight)
        self.level = label("", "reading")
        grid.addWidget(self.level, 0, 0, 1, 4)
        for i, text in enumerate(("공종", "계산 원값 (㎡)", "자동 채택 (㎡)", "수동 면적 (㎡)")):
            grid.addWidget(label(text, "muted"), 1, i)
        self.manual = {}
        for j, (key, text) in enumerate(ITEMS.items(), 2):
            values = label("", "reading"), label("", "reading"), _field()
            self.manual[key] = values
            values[2].setAccessibleName(text+" 수동 면적 ㎡")
            values[2].advance.connect(lambda k=key: self.advance(k))
            values[2].step.connect(self.move)
            values[2].textChanged.connect(lambda text, k=key: self._preview(k))
            grid.addWidget(label("1. 토사절토" if key == "soil" else text, "reading"), j, 0)
            for i, w in enumerate(values, 1):
                grid.addWidget(w, j, i)
        self.guidance = label("", "muted")
        grid.addWidget(self.guidance, 8, 0, 1, 4)
        commands = QHBoxLayout()
        self.convert = button("새 판에 토사절토 수동 1자리 적용", "", self.adopt_policy)
        self.restore = button(_RESTORED, "", self.restore_soil)
        self.recalc = button("현재횡단토공량 자동계산   Shift+Enter", "", self.recalculate)
        self.recalc.setToolTip("현재 단면의 토사절토를 자동값으로 바꾸고 두 인접 구간과 누계를 다시 계산합니다.")
        for b in (self.convert, self.restore, self.recalc):
            commands.addWidget(b)
        panel.addLayout(commands)
        self.show_policy()
        for sequence in ("Shift+Return", "Shift+Enter"):
            shortcut = QShortcut(QKeySequence(sequence), tab)
            shortcut.setAutoRepeat(False)
            shortcut.activated.connect(self.recalculate)
        self.tabs.addTab(tab, "토공량조정")
        self.series.toggled.connect(self._series_mode)
        self.item.currentIndexChanged.connect(self._focus_item)

    def _widths(self):
        tab = _panel()
        self.widths = QGridLayout(tab)
        self.widths.setContentsMargins(22, 12, 22, 16)
        self.widths.setHorizontalSpacing(15)
        self.tabs.addTab(tab, "이 단면의 표준횡단")

    def _series_mode(self, checked):
        if checked and (self.soil_edits or self._local_changed() or self.raw.document().isModified() or
                        self.policy.document().isModified() or self.survey.isModified()):
            with QSignalBlocker(self.series):
                self.series.setChecked(False)
            self.info.setText("한 단면의 변경을 먼저 저장하거나 취소하세요.")
            return
        for n in range(1, self.tabs.count()):
            self.tabs.setTabEnabled(n, not checked)
        self.item.setEnabled(checked)
        self.convert.setEnabled(not checked)
        if checked:
            self.note.clear()
            self.note.setPlaceholderText("이번에 바꾼 단면에 공통으로 기록할 사유")
            self._focus_item()
        else:
            self.note.setPlaceholderText("수동 면적 또는 폭·경사를 바꾼 이유를 적으세요")
            for _, _, field in self.manual.values():
                field.setEnabled(True)
            self.progress.setText("PgUp / PgDn   단면 이동")
            self._show(self.index)

    def _focus_item(self):
        key = self.item.currentData()
        for name, (_, _, field) in self.manual.items():
            field.setEnabled(name == key)
        field = self.manual[key][2]
        field.setFocus()
        field.selectAll()
        if self.one_digit and key == "soil":
            # 화면의 채택값을 다시 읽어 4.25 같은 입력 원값을 덮어쓰지 않는다.
            self._soil_preview()
        else:
            self._preview(key)

    def show_policy(self):
        self.convert.setVisible(not self.one_digit)
        self.guidance.setText("토사절토 수동 1자리   ·   기존값 삭제는 0, 자동 복원은 별도 선택   ·   다른 공종은 빈칸이 자동입니다."
                              if self.one_digit else "이전 판   ·   수동 원값 유지   ·   빈칸은 자동값으로 돌아갑니다.")

    def adopt_policy(self):
        if (self._local_changed() or self.raw.document().isModified() or self.policy.document().isModified()
                or self.series.isChecked()):
            self.info.setText("기존 변경을 먼저 저장하거나 취소하세요.")
            return
        self.one_digit = True
        self.policy.setPlainText(_json(dict(self.data["policy"], soil_manual_digits=1)))
        self.show_policy()
        self._show(self.index)
        if not self.rows[self.index]["manual_m2"].get("soil"):
            self._soil_preview()

    def _soil_preview(self):
        from .mass_adjust import preview
        edits = self.pending if self.series.isChecked() else self.soil_edits
        try:
            data = dict(self.data, policy=parse_json(self.policy.toPlainText()))
            rows, totals = preview(data, self.rows, {i: {"soil": v} for i, v in edits.items()})
        except (ValueError, TypeError, ArithmeticError, KeyError) as exc:
            self.info.setText(f"수량 확인   {exc}")
            return
        row = rows[self.index]
        self._level(row)
        value = row["manual_m2"].get("soil")
        source = "자동" if value is None else f"입력 {value:g}"
        self.info.setText(f"토사절토   {source}   →   채택 {row['area_m2']['soil']:.2f} ㎡"
                          f"    /    절토 합계 {totals['cut_m3']:,.3f} ㎥    ·    사본 저장 전")

    def restore_soil(self):
        field = self.manual["soil"][2]
        if not field.isEnabled() or field.composing:
            self.info.setText("토사절토 항목을 선택하고 입력을 마치세요.")
            return
        with QSignalBlocker(field):
            field.clear()
        if self.rows[self.index].get("hold_soil"):
            self.soil_modes[self.index] = False
        else:
            self.soil_modes.pop(self.index, None)
        self._preview("soil", restore=True)
        edits = self.pending if self.series.isChecked() else self.soil_edits
        if not self.note.text().strip() or self.note.text() == self.rows[self.index]["note"]:
            if not any(v is not None for v in edits.values()):
                self.note.setText(_RESTORED)

    def recalculate(self):
        if (self.tabs.currentIndex() or any(f.composing for _, _, f in self.manual.values())
                or not self.manual["soil"][2].isEnabled() or self.raw.document().isModified()
                or self.survey.isModified() or self.policy.document().isModified()
                or (not self.series.isChecked() and self._local()[2] != self.initial[2])):
            self.info.setText("토사절토를 선택하고 설계 조건 변경을 먼저 저장하세요.")
            return
        self.restore_soil()
        row = self.rows[self.index]
        if row.get("hold_soil") or row["manual_m2"].get("soil") is not None:
            self.soil_modes[self.index] = True
        self.info.setText("현재 단면만 자동 계산    /    " + self.info.text())

    def _value(self, key):
        if key == "soil" and self.one_digit and not self.series.isChecked():
            if self.invalid_soil:
                raise ValueError("토사절토 수동 면적을 확인하세요.")
            return self.soil_edits.get(self.index, self.rows[self.index]["manual_m2"].get(key))
        text = self.manual[key][2].text().strip()
        return positive(float(text), "수동 면적", zero=True) if text else None

    def _preview(self, key, *, restore=False):
        if self.loading or not hasattr(self, "index"):
            return
        row = self.rows[self.index]
        series = self.series.isChecked()
        if series and key != self.item.currentData():
            return
        try:
            if key == "soil" and self.one_digit:
                text = self.manual[key][2].text().strip()
                self.invalid_soil = True
                original = row["manual_m2"].get(key)
                edits = self.pending if series else self.soil_edits
                value = positive(float(text), "수동 면적", zero=True) if text else None
                if not text and not restore and (original is not None or edits.get(self.index) is not None):
                    value = 0.
                if value == original:
                    edits.pop(self.index, None)
                else:
                    edits[self.index] = value
                self.invalid_soil = False
                self.manual[key][2].setPlaceholderText("삭제 → 0.00" if value == 0 else "자동")
            else:
                value = self._value(key)
        except (ValueError, OverflowError):
            if series:
                self.series.setEnabled(False)
                self.item.setEnabled(False)
            self.info.setText("0 이상의 유한한 면적을 입력하거나 빈칸으로 두세요.")
            return
        after = f"자동 {row['auto_m2'][key]:g}" if value is None else f"수동 {value:g}"
        if key == "soil" and value is not None and self.note.text() == _RESTORED:
            self.note.clear()
        if series:
            caption = self.section.itemData(self.index)
            if value != row["manual_m2"].get(key):
                caption += f"    ·    {ITEMS[key]}  {after} ㎡   (저장 전)"
                self.pending[self.index] = value
            else:
                self.pending.pop(self.index, None)
            self.section.setItemText(self.index, caption)
            self.series.setEnabled(not self.pending)
            self.item.setEnabled(not self.pending)
            self.progress.setText(f"저장 전 {len(self.pending)}건    ·    Enter   다음 단면    ·    PgUp / PgDn   이동")
        self.info.setText(f"{ITEMS[key]}    현재 채택 {row['area_m2'][key]:g} ㎡    →    {after} ㎡    ·    사본 저장 전")
        if key == "soil" and (self.one_digit or restore):
            if self.one_digit:
                self._soil_preview()
            else:
                self.info.setText(f"토사절토 자동값 {row['auto_m2']['soil']:g} ㎡   ·   사본 저장 전")

    def advance(self, key):
        if self.series.isChecked() and self.item.currentData() == key:
            try:
                self._value(key)
            except (ValueError, OverflowError):
                self.info.setText("수동 면적을 확인한 후 이동하세요.")
                return
            self.move(1)

    def move(self, step):
        target = self.index + step
        if 0 <= target < len(self.rows):
            self.section.setCurrentIndex(target)
        elif self.series.isChecked():
            self._focus_item()
            self.info.setText(("마지막" if step > 0 else "첫")+" 단면입니다. 입력값은 사본 저장 전입니다.")

    def select(self, i):
        if hasattr(self, "index"):
            if self.series.isChecked():
                try:
                    self._value(self.item.currentData())
                except (ValueError, OverflowError):
                    with QSignalBlocker(self.section):
                        self.section.setCurrentIndex(self.index)
                    self.info.setText("수동 면적을 확인한 후 이동하세요.")
                    return
            elif self._local_changed() and not self._stage_soil():
                with QSignalBlocker(self.section):
                    self.section.setCurrentIndex(self.index)
                self.info.setText("먼저 변경한 단면을 저장하거나 취소하세요.")
                return
        self._show(i)

    def _stage_soil(self):
        if not self.one_digit or self.invalid_soil or self._local()[2] != self.initial[2]:
            return False
        if any(key != "soil" and field.text() != before for (key, (_, _, field)), before in
               zip(self.manual.items(), self.initial[0])):
            return False
        return self.note.text() == self.initial[1] or self.index in self.soil_edits

    def _level(self, row):
        self.level.setText(f"지반고 {row['ground_z_m']:.3f} m     계획고 {row['design_z_m']:.3f} m     "
                           f"절토 {row['cut_m2']:.3f} ㎡     성토 {row['fill_m2']:.3f} ㎡")

    def _show(self, i):
        self.index = i
        self.loading = True
        self.invalid_soil = False
        row = self.rows[i]
        self._level(row)
        for k,(raw, auto, manual) in self.manual.items():
            raw.setText(f"{row['raw_m2'][k]:,.6f}")
            auto.setText(str(row["auto_m2"][k]))
            v = row["manual_m2"].get(k)
            if self.series.isChecked() and k == self.item.currentData() and i in self.pending:
                v = self.pending[i]
            if k == "soil" and self.one_digit:
                v = self.soil_edits.get(i, v)
                manual.setText("" if v is None else f"{rounded(v, 1):.2f}")
            else:
                manual.setText("" if v is None else str(v))
            manual.setPlaceholderText("자동")
        self.loading = False
        if self.series.isChecked():
            self._focus_item()
            return
        if not self.soil_edits:
            self.note.setText(row["note"])
        t = self.data["templates"][row["template"]]
        g = self.widths
        while g.count():
            old = g.takeAt(0).widget()
            old.hide()
            old.deleteLater()
        self.fields = {}
        for j, s in enumerate(("left", "right")):
            g.addWidget(label(("왼쪽" if not j else "오른쪽")+"    폭 (m)  /  경사 (%)", "reading"), 0, j*3, 1, 3)
            for n, b in enumerate(t[s]["bands"], 1):
                g.addWidget(label(_KIND[b["kind"]], "muted"), n, 3*j)
                for c, k in enumerate(("width_m","slope_pct"), 1):
                    self.fields[s,n-1,k] = field = _field(b[k])
                    g.addWidget(field, n, j*3+c)
        step = max(len(t[s]["bands"]) for s in ("left","right"))+1
        for n,(k,name) in enumerate(layers(t).items()):
            self.fields[k] = field = _field(t[k] if k in t else t["pavement"][k])
            g.addWidget(label(name+" (m)", "muted"), step+n//2, n%2*3)
            g.addWidget(field, step+n//2, n%2*3+1, 1, 2)
        g.addWidget(label("기본은 이 단면만 저장합니다. 여러 단면은 구간을 지정하세요.", "muted"),
                    step+3, 0, 1, 4)
        self.range_button = button("구간에 적용…", "", self.edit_range)
        self.range_button.setAutoDefault(False)
        g.addWidget(self.range_button, step+3, 4, 1, 2)
        self.info.setText(" / ".join(row["warnings"]) or "수정한 단면의 앞뒤 구간을 포함해 전체를 다시 계산합니다.")
        self.initial = self._local()
        if self.one_digit and (self.soil_edits or row["manual_m2"].get("soil") is not None):
            self._soil_preview()

    def _local(self):
        return ([m.text() for _,_,m in self.manual.values()], self.note.text(),
                {k:v.text() for k,v in self.fields.items()})

    def _local_changed(self):
        return self._local() != self.initial

    def _series_edits(self, data):
        key = self.item.currentData()
        self._value(key)
        if not self.pending:
            raise ValueError("수동으로 변경한 단면이 없습니다.")
        note = design_road._label(self.note.text().strip(), "변경 사유")
        return apply_edits(data, self.rows, {i:{key:v} for i, v in self.pending.items()}, note)

    def adjust(self):
        from .mass_adjust_dialog import Adjustment
        if (self.pending or self.soil_edits or self._local_changed() or self.raw.document().isModified()
                or self.policy.document().isModified() or self.survey.isModified()):
            self.info.setText("입력 중인 변경을 먼저 저장하거나 취소하세요.")
            return
        dialog = Adjustment(self)
        if dialog.exec() and self.saved:
            self.saved_index = self.index
            self.accept()
        dialog.deleteLater()

    def edit_range(self):
        from .mass_range_dialog import RangeDialog
        if (self.series.isChecked() or self.pending or self.soil_edits or self._local()[0] != self.initial[0]
                or self.raw.document().isModified() or self.policy.document().isModified()
                or self.survey.isModified()):
            self.info.setText("수동 면적이나 설계 입력 변경을 먼저 저장하거나 취소하세요.")
            return
        dialog = RangeDialog(self)
        if dialog.exec() and self.saved:
            self.saved_index = self.index
            self.accept()
        dialog.deleteLater()

    def changed(self):
        from .mass_scope import set_modes
        return set_modes(self._changed(), self.rows, self.soil_modes)

    def _changed(self):
        data = parse_json(self.raw.toPlainText())
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA:
            raise ValueError("공종별 설계 입력 판본을 확인하세요")
        if self.rows and any("plan_edges" in t for t in self.data["templates"].values()):
            for key in ("alignment", "alignment_id", "horizontal_crs", "vertical_datum", "stations"):
                if self.data.get(key) != data.get(key):
                    raise ValueError("측선이나 측점 변경은 현황도 계획에서 새 사본을 만드세요. 수동 면적은 승계하지 않습니다.")
        data["policy"] = parse_json(self.policy.toPlainText())
        if not isinstance(data["policy"], dict):
            raise ValueError("면적·환산 자릿수와 계수를 확인하세요.")
        if (data["policy"].get("soil_manual_digits") == 1) != self.one_digit:
            raise ValueError("토사절토 입력 자릿수는 토공량조정에서 새 판에 적용하세요.")
        data["survey_half_m"] = positive(float(self.survey.text()), "조사 반폭")
        if self.rows and self.series.isChecked():
            return self._series_edits(data)
        if self.rows and self.invalid_soil:
            raise ValueError("토사절토 수동 면적을 확인하세요.")
        if self.soil_edits:
            if self.raw.document().isModified():
                raise ValueError("설계 입력 전체 변경과 개별 단면 변경은 따로 저장하세요.")
            note = design_road._label(self.note.text().strip(), "변경 사유")
            apply_edits(data, self.rows, {i: {"soil": v} for i, v in self.soil_edits.items()}, note)
            if self._stage_soil():
                return data
        if not self.rows or not self._local_changed():
            return data
        if self.raw.document().isModified():
            raise ValueError("설계 입력 전체 변경과 개별 단면 변경은 따로 저장하세요.")
        row = self.rows[self.index]
        key = row["station_m"], row["face"]
        edits = data.setdefault("edits", [])
        edit = next((e for e in edits if (e["station_m"], e["face"]) == key), None)
        if edit is None:
            edit = dict(station_m=key[0], face=key[1])
            edits.append(edit)
        edit["manual_m2"] = {k: v for k in self.manual if (v := self._value(k)) is not None}
        edit["note"] = design_road._label(self.note.text().strip(), "변경 사유")
        if self._local()[2] != self.initial[2]:
            t = deepcopy(data["templates"][row["template"]])
            for k, field in self.fields.items():
                v = float(field.text())
                if isinstance(k, tuple):
                    side, n, name = k
                    t[side]["bands"][n][name] = v if name == "slope_pct" else positive(v, "폭")
                else:
                    (t if k in t else t["pavement"])[k] = positive(v, "두께 또는 반폭", zero=True)
            name = f"단면 {key[0]} {_FACE[key[1]]}"
            while name in data["templates"]:
                name += "+"
            data["templates"][name] = t
            edit["template"] = name
        return data

    def store(self, data, extra, review=None):
        def build(folder):
            snapshot(data, self.path.parent, folder/"input", self.tracked)
            if review is not None:
                save_review(folder, review)
            _verify_inputs(self.tracked)
            _verify_inputs(extra)
        folder, _ = _publish(self.output, "road-edit", build)
        self.saved = folder/"input/project.json"

    def save(self):
        try:
            self.store(self.changed(), {})
            if self.rows:
                self.saved_index = (next(reversed(self.pending)) if self.pending and self.index not in self.pending
                                    else self.index)
        except (ValueError, TypeError, KeyError, OSError, OverflowError) as exc:
            self.info.setText(f"입력 확인    {exc}")
            return
        self.accept()
