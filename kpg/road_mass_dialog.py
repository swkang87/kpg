"""같은 측점의 직전·직후를 골라 사본에서만 편집한다."""
from copy import deepcopy
import json
from pathlib import Path

from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QGridLayout, QHBoxLayout,
                               QLineEdit, QPlainTextEdit, QTabWidget, QVBoxLayout, QWidget)

from designcore.project import parse_json
from designcore.road_materials import ITEMS
from designcore.road_slopes import positive
from . import design_road
from .design_task import _file, _digest, _publish, _verify_inputs
from .desktop_widgets import button, label
from .road_mass import SCHEMA, snapshot
from .road_mass_example import from_road

_FACE = {"single": "일반", "before": "직전", "after": "직후"}
_KIND = {"lane": "차도", "shoulder": "길어깨", "extension": "확장", "walk": "보도"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)


def _panel():
    widget = QWidget()
    widget.setObjectName("massPanel")
    widget.setStyleSheet("QWidget#massPanel {background: #21303a;}")
    return widget


def _field(value=""):
    field = QLineEdit(str(value))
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
        if result and result.get("format") == "KPG-road-mass-result/1":
            if result["project_sha256"] != self.tracked[self.path] or any(
                    "path" in data[k] and result["input"][k]["sha256"] != self.tracked[
                        _file(self.path.parent/data[k]["path"])] for k in ("alignment", "terrain")):
                raise ValueError("방금 계산한 입력과 현재 자료가 다릅니다. 다시 계산하세요.")
            self.rows = result["sections"]
        self.setWindowTitle("공종별 도로  |  표준횡단과 수량")
        self.resize(850, 665)
        layout = QVBoxLayout(self)
        layout.addWidget(label("표준횡단과 수량", "hero"))
        self.section = QComboBox()
        for r in self.rows:
            self.section.addItem(f"{r['station_label']}    {_FACE[r['face']]}    /    {r['template']}")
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
        if self.rows:
            self.select(0)
            self.section.currentIndexChanged.connect(self.select)
        elif self.new:
            self.info.setText("시산 사본입니다. 포장 합계는 기층에, 노상은 0으로 두었습니다. 철거 시점과 예시 사면, 조사 반폭을 확인하세요. 기존 도로 파일은 유지됩니다.")
        else:
            self.info.setText("단면별 편집은 계산 후에 표시됩니다. 수정할 입력을 확인하세요.")

    def _areas(self):
        tab = _panel()
        grid = QGridLayout(tab)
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
            grid.addWidget(label(text, "reading"), j, 0)
            for i, w in enumerate(values, 1):
                grid.addWidget(w, j, i)
        grid.addWidget(label("0은 면적 0으로 반영합니다. 빈칸은 자동값으로 돌아갑니다.", "muted"), 8, 0, 1, 4)
        self.tabs.addTab(tab, "단면별 수량")

    def _widths(self):
        tab = _panel()
        self.widths = QGridLayout(tab)
        self.widths.setContentsMargins(22, 12, 22, 16)
        self.widths.setHorizontalSpacing(15)
        self.tabs.addTab(tab, "이 단면의 표준횡단")

    def select(self, i):
        if hasattr(self, "index") and self._local_changed():
            self.section.blockSignals(True)
            self.section.setCurrentIndex(self.index)
            self.section.blockSignals(False)
            self.info.setText("먼저 변경한 단면을 저장하거나 취소하세요.")
            return
        self.index = i
        row = self.rows[i]
        self.level.setText(f"지반고 {row['ground_z_m']:.3f} m     계획고 {row['design_z_m']:.3f} m     "
                           f"절토 {row['cut_m2']:.3f} ㎡     성토 {row['fill_m2']:.3f} ㎡")
        for k,(raw, auto, manual) in self.manual.items():
            raw.setText(f"{row['raw_m2'][k]:,.6f}")
            auto.setText(str(row["auto_m2"][k]))
            v = row["manual_m2"].get(k)
            manual.setText("" if v is None else str(v))
            manual.setPlaceholderText("자동")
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
        for n,(k,name) in enumerate((("asphalt_m","아스콘"), ("base_m","기층"), ("subbase_m","보조기층"),
                                    ("subgrade_m","노상"), ("median_half_m","중앙 반폭"))):
            self.fields[k] = field = _field(t[k] if k in t else t["pavement"][k])
            g.addWidget(label(name+" (m)", "muted"), step+n//2, n%2*3)
            g.addWidget(field, step+n//2, n%2*3+1, 1, 2)
        g.addWidget(label("이 단면에만 적용합니다. 구조물·사면과 공종 공제는 설계 입력 전체에서 편집하세요.", "muted"),
                    step+3, 0, 1, 6)
        self.info.setText(" / ".join(row["warnings"]) or "수정한 단면의 앞뒤 구간을 포함해 전체를 다시 계산합니다.")
        self.initial = self._local()

    def _local(self):
        return ([m.text() for _,_,m in self.manual.values()], self.note.text(),
                {k:v.text() for k,v in self.fields.items()})

    def _local_changed(self):
        return self._local() != self.initial

    def changed(self):
        data = parse_json(self.raw.toPlainText())
        if not isinstance(data, dict) or data.get("schema_version") != SCHEMA:
            raise ValueError("공종별 설계 입력 판본을 확인하세요")
        data["policy"] = parse_json(self.policy.toPlainText())
        data["survey_half_m"] = positive(float(self.survey.text()), "조사 반폭")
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

    def save(self):
        try:
            data = self.changed()
            def build(folder):
                snapshot(data, self.path.parent, folder/"input", self.tracked)
                _verify_inputs(self.tracked)
            folder, _ = _publish(self.output, "road-edit", build)
            self.saved = folder/"input/project.json"
        except (ValueError, TypeError, KeyError, OSError, OverflowError) as exc:
            self.info.setText(f"입력 확인    {exc}")
            return
        self.accept()
