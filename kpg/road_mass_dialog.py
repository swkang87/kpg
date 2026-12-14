"""같은 측점의 직전·직후를 골라 사본에서만 편집한다."""
from copy import deepcopy
import json
from pathlib import Path

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout,
                               QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget)

from designcore.project import parse_json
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


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _panel():
    widget = QWidget()
    widget.setObjectName("massPanel")
    widget.setStyleSheet("QWidget#massPanel {background: #21303a;}")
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
        self.series = QCheckBox("한 항목만 입력")
        self.item = QComboBox()
        self.item.setAccessibleName("연속 입력 공종")
        for key, name in ITEMS.items():
            self.item.addItem(name, key)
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
            grid.addWidget(label(text, "reading"), j, 0)
            for i, w in enumerate(values, 1):
                grid.addWidget(w, j, i)
        grid.addWidget(label("0은 면적 0으로 반영합니다. 빈칸은 자동값으로 돌아갑니다.", "muted"), 8, 0, 1, 4)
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
        if checked and (self._local_changed() or self.raw.document().isModified() or
                        self.policy.document().isModified() or self.survey.isModified()):
            with QSignalBlocker(self.series):
                self.series.setChecked(False)
            self.info.setText("한 단면의 변경을 먼저 저장하거나 취소하세요.")
            return
        for n in range(1, self.tabs.count()):
            self.tabs.setTabEnabled(n, not checked)
        self.item.setEnabled(checked)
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
        self._preview(key)

    def _value(self, key):
        text = self.manual[key][2].text().strip()
        return positive(float(text), "수동 면적", zero=True) if text else None

    def _preview(self, key):
        if self.loading or not hasattr(self, "index"):
            return
        row = self.rows[self.index]
        series = self.series.isChecked()
        if series and key != self.item.currentData():
            return
        try:
            value = self._value(key)
        except (ValueError, OverflowError):
            if series:
                self.series.setEnabled(False)
                self.item.setEnabled(False)
            self.info.setText("0 이상의 유한한 면적을 입력하거나 빈칸으로 두세요.")
            return
        after = f"자동 {row['auto_m2'][key]:g}" if value is None else f"수동 {value:g}"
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
            elif self._local_changed():
                with QSignalBlocker(self.section):
                    self.section.setCurrentIndex(self.index)
                self.info.setText("먼저 변경한 단면을 저장하거나 취소하세요.")
                return
        self._show(i)

    def _show(self, i):
        self.index = i
        self.loading = True
        row = self.rows[i]
        self.level.setText(f"지반고 {row['ground_z_m']:.3f} m     계획고 {row['design_z_m']:.3f} m     "
                           f"절토 {row['cut_m2']:.3f} ㎡     성토 {row['fill_m2']:.3f} ㎡")
        for k,(raw, auto, manual) in self.manual.items():
            raw.setText(f"{row['raw_m2'][k]:,.6f}")
            auto.setText(str(row["auto_m2"][k]))
            v = row["manual_m2"].get(k)
            if self.series.isChecked() and k == self.item.currentData() and i in self.pending:
                v = self.pending[i]
            manual.setText("" if v is None else str(v))
            manual.setPlaceholderText("자동")
        self.loading = False
        if self.series.isChecked():
            self._focus_item()
            return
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
        if (self.pending or self._local_changed() or self.raw.document().isModified()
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
        if (self.series.isChecked() or self.pending or self._local()[0] != self.initial[0]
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
        data = parse_json(self.raw.toPlainText())
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA:
            raise ValueError("공종별 설계 입력 판본을 확인하세요")
        if self.rows and any("plan_edges" in t for t in self.data["templates"].values()):
            for key in ("alignment", "alignment_id", "horizontal_crs", "vertical_datum", "stations"):
                if self.data.get(key) != data.get(key):
                    raise ValueError("측선이나 측점 변경은 현황도 계획에서 새 사본을 만드세요. 수동 면적은 승계하지 않습니다.")
        data["policy"] = parse_json(self.policy.toPlainText())
        data["survey_half_m"] = positive(float(self.survey.text()), "조사 반폭")
        if self.rows and self.series.isChecked():
            return self._series_edits(data)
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
        edit["manual_m2"] = {k:positive(float(m.text()), "면적", zero=True)
                             for k,(_,_,m) in self.manual.items() if m.text().strip()}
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
