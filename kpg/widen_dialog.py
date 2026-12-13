"""현황도에서 관측 폭을 확인하고 계획 대안을 같은 축척으로 비교한다."""

from copy import deepcopy

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QInputDialog,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QTableWidgetItem,
)
from .desktop_widgets import button, label, panel
from .plan_base import BaseMap
from .plan_canvas import PlanCanvas
from .plan_dialog import _field, _line, _number, _table
from .widen_map import suggestions
from .widen_report import TITLES
from .widen_run import calculate
from .widen_task import _read, publish, verify


def reopen(path, parent):
    spec = _read(path, 16)
    if spec.get("format") != "KPG-widen/1" or not isinstance(spec.get("base"), str):
        raise ValueError("확장 비교 설정을 확인하세요")
    from .terrain_select import resolve_input

    spec = resolve_input(spec, path.parent)
    base = BaseMap(path.parent / spec["base"])
    previous = path.with_name("comparison.json")
    if previous.exists():
        verify(previous)
    WidenDialog(base, spec, parent, previous if previous.exists() else None).exec()


def _points(text):
    return [[float(x) for x in row.split(",")] for row in text.split(";") if row.strip()]


def _display(points):
    return " ; ".join(", ".join(str(float(n)).removesuffix(".0") for n in p) for p in points)


class WidenDialog(QDialog):
    def __init__(self, base, spec, parent=None, previous=None):
        super().__init__(parent)
        self.resize(1320, 850)
        self.setWindowTitle("KPG   |   관측 폭과 확장 대안 비교")
        self.job = self.result = self.saved = None
        self.base, self.previous, self.initial = base, previous, deepcopy(spec)
        self.cache, self.views, self.redo = {}, {}, []
        self.old = verify(previous) if previous else None
        self.edited = deepcopy(spec.get("options", {}))
        existing = spec.get("format") == "KPG-widen/1"
        options = spec.get("options", {}) if existing else {k: {} for k in "ABC"}
        h = QHBoxLayout(self)
        self.body, page = panel("home", True, margin=0, gap=0)
        h.addWidget(self.body)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(375)
        left, form = panel("left", margin=16)
        scroll.setWidget(left)
        page.addWidget(scroll)
        form.addWidget(label("도로 확장 대안", "hero"))
        form.addWidget(label("01   현황 포장과 계획 폭", "accent"))
        self.layer = QComboBox()
        self.layer.addItem("기존 포장 레이어 확인", None)
        for n in sorted(
            {f.layer for f in base.features if f.kind in ("LINE", "POLYLINE", "LWPOLYLINE", "ARC")}
        ):
            flag = "   ·  후보" if "existing_observed" in suggestions(n) else ""
            self.layer.addItem(n + flag, n)
        self.layer.setCurrentIndex(max(0, self.layer.findData(spec.get("observed", {}).get("layer"))))
        form.addWidget(self.layer)
        grid = QFormLayout()
        self.max_width, self.target = _field(), _field()
        self.max_width.setText(str(spec.get("observed", {}).get("max_width_m", 15)))
        self.target.setText(str(spec.get("target_m", "")))
        grid.addRow("관측 한쪽 한도 (m)", self.max_width)
        grid.addRow("계획 전폭 (m)", self.target)
        form.addLayout(grid)
        self.handles = _field("혼합 레이어는 핸들 지정  예) A3,B2")
        self.handles.setText(",".join(spec.get("observed", {}).get("handles", [])))
        form.addWidget(self.handles)
        form.addWidget(label("02   확장 방향과 철거 범위", "accent"))
        form.addWidget(label("안별 횡거리 구간    |    좌측 음수 · 우측 양수", "muted"))
        depth = spec.get("section", {}).get("removal_m", 0)
        self.choices = {}
        for k, name in TITLES.items():
            option = options.get(k, {})
            enabled = QCheckBox(k + "  " + name)
            enabled.setChecked(k in options)
            enabled.setFixedWidth(106)
            bands = _field("전면 / 존치 / -1.25,1.25")
            current = option.get("removal")
            if current:
                raw = current["ranges"]
                bands.setText("전면" if raw is None else "존치" if not raw else _display(raw))
                depth = current["depth_m"]
            form.addLayout(_line(enabled, bands))
            self.choices[k] = enabled, bands
        self.depth = _field("철거 두께 (m)")
        self.depth.setText(str(depth) if depth else "")
        self.lowered = QCheckBox("철거 후 지형")
        self.lowered.setChecked(
            any(o.get("removal", {}).get("ground_stage") == "after" for o in options.values())
        )
        if spec.get("terrain"):
            item = spec["terrain"]
            self.lowered.setChecked(item["stage"] == "post_demo")
            self.lowered.setEnabled(False)
            form.addWidget(label("검토 삼각망  " + item["sha256"][:12] + "  ·  빨강은 결측", "muted"))
        self.original_depth = self.depth.text(), self.lowered.isChecked()
        form.addLayout(_line(label("두께 (m)"), self.depth, self.lowered))
        self.taper = _field("D안  측점, 좌측 비율   예) 20,0 ; 50,1")
        self.taper.setText(_display(options.get("D", {}).get("taper", [])))
        form.addWidget(self.taper)
        self.points = _field("E안  E,N ; E,N  또는 도면에서 클릭")
        axis = options.get("E", {}).get("axis", {})
        self.points.setText(_display(axis.get("points", [])))
        self.radius = _field("반경 (m)")
        self.radius.setText(str(axis.get("radius_m", 0)))
        form.addWidget(self.points)
        form.addLayout(
            _line(
                label("E안 R"),
                self.radius,
                button("되돌리기", None, self._undo),
                button("다시", None, self._redo),
            )
        )
        self.slopes = QCheckBox("지형 단면의 사면까지 저촉 검토")
        self.slopes.setEnabled("section" in spec)
        self.slopes.setChecked(spec.get("include_slopes", False))
        form.addWidget(self.slopes)
        form.addWidget(label("03   재계산 및 저장", "accent"))
        self.calculate = button("선택 대안 계산", None, self.refresh, "primary")
        form.addWidget(self.calculate)
        self.save = button("검토 사본 저장", None, lambda: self.save_to())
        self.open = button("결과 폴더", None, self._open)
        form.addLayout(_line(self.save, self.open))
        self.reviewer = _field("검토자 이름")
        self.issue = button("선택 도서 생성", None, lambda: self.save_to(issue=True))
        form.addLayout(_line(self.reviewer, self.issue))
        note = label(
            "계산 후 검토 사본을 저장하세요. 지형과 철거 조건을 확인한 안은 도면과 토적표를 만들 수 있습니다.",
            "muted",
        )
        note.setWordWrap(True)
        form.addWidget(note)
        form.addStretch()
        right, work = panel("work", margin=14)
        page.addWidget(right, 1)
        work.addWidget(label(spec["name"], "hero"))
        self.hint = label("기존 포장 레이어를 선택하고 철거 구간 또는 존치를 입력하세요.", "muted")
        self.hint.setWordWrap(True)
        work.addWidget(self.hint)
        self.canvas = PlanCanvas()
        self.canvas.mode = "draw"
        self.canvas.snap = False
        self.canvas.load(base)
        self.canvas.roles = spec.get("roles", {})
        self.canvas.picked.connect(self._add)
        work.addWidget(self.canvas, 1)
        work.addWidget(
            label(
                "대안 행을 선택하면 도면에 표시됩니다.   ·   E안 선택 시 시점부터 차례로 지정하세요.", "muted"
            )
        )
        self.table = _table(
            ["안", "계획 ㎡", "철거 ㎥", "건물 ㎡", "담장 m", "필지 ㎡", "절토 ㎥", "성토 ㎥", "상태"]
        )
        self.table.setFixedHeight(199)
        self.table.currentCellChanged.connect(self._show)
        work.addWidget(self.table)
        self.add_station = button("측점 추가", None, self._station)
        self.correct = button("관측 폭 보정", None, self._correct)
        self.adopt = button("교차 측점 적용", None, self._adopt)
        work.addLayout(_line(self.add_station, self.correct, self.adopt))
        self.status = label("법령·보상·과업 기준 미검토", "muted")
        self.status.setWordWrap(True)
        self.status.setMaximumHeight(70)
        work.addWidget(self.status)
        for w in self.findChildren(QLineEdit):
            if w is not self.reviewer:
                w.textChanged.connect(self.changed)
        for w in self.findChildren(QCheckBox):
            w.toggled.connect(self.changed)
        for w in self.findChildren(QPushButton):
            w.setAutoDefault(False)
        self.points.textEdited.connect(lambda: self.redo.clear())
        self.layer.currentIndexChanged.connect(self.changed)
        self.changed()
        if previous:
            self.refresh()

    def changed(self):
        self.result = self.saved = self.canvas.result = None
        self.views = {}
        self.table.setRowCount(0)
        for w in (self.add_station, self.correct, self.adopt):
            w.setEnabled(False)
        self.save.setEnabled(False)
        self.issue.setEnabled(False)
        self.open.setEnabled(False)
        self.status.setText("입력 변경 · 다시 계산하세요")
        self.canvas.points = []
        self.hint.setText("기존 포장 레이어를 확인한 뒤 대안을 다시 계산하세요.")
        if self.choices["E"][0].isChecked():
            try:
                pts = _points(self.points.text())
                if all(len(p) == 2 and max(map(abs, p)) < 1e12 for p in pts):
                    self.canvas.points = pts
            except ValueError:
                pass
        self.canvas.update()

    def _add(self, p):
        if self.choices["E"][0].isChecked() and isinstance(p, list) and self.result is None:
            self.redo.clear()
            self.points.setText(_display([*self.canvas.points, p]))

    def _undo(self):
        if self.canvas.points:
            self.redo.append(self.canvas.points[-1])
            self.points.setText(_display(self.canvas.points[:-1]))

    def _redo(self):
        if self.redo:
            self.points.setText(_display([*self.canvas.points, self.redo.pop()]))

    def _active(self):
        k = self.table.item(self.table.currentRow(), 0).text()
        return self.result["options"][k], self.edited.setdefault(k, {})

    def _station(self):
        a, option = self._active()
        s, ok = QInputDialog.getDouble(
            self, "측점 추가", "선택한 대안에서 다시 측정할 누가거리 (m)", 0, 0, 1e8, 8
        )
        if ok:
            option.setdefault("extra_stations_m", []).append(s)
            self.changed()

    def _adopt(self):
        a, option = self._active()
        extra = option.get("extra_stations_m", [])
        option["extra_stations_m"] = sorted(set(extra + a["transitions_m"] + a.get("missing_stations_m", [])))
        self.changed()

    def _correct(self):
        a, option = self._active()
        available = {f"{w['station_m']} m": w for w in a["widths"] if "source_sha256" in w}
        key, ok = QInputDialog.getItem(self, "관측 폭 보정", "측점", list(available), 0, False)
        if not ok:
            return
        w = available[key]
        raw, ok = QInputDialog.getText(
            self,
            "관측 폭 보정",
            "좌폭, 우폭, 보정 사유   /   빈칸으로 확인하면 보정 해제",
            text=f"{w['observed_left_m']}, {w['observed_right_m']}, ",
        )
        if not ok:
            return
        corrections = [c for c in option.get("corrections", []) if c["station_m"] != w["station_m"]]
        if raw.strip():
            try:
                left, right, reason = raw.split(",", 2)
                corrections.append(
                    dict(
                        station_m=w["station_m"],
                        source_sha256=w["source_sha256"],
                        left_m=float(left),
                        right_m=float(right),
                        reason=reason.strip(),
                    )
                )
            except ValueError:
                self.status.setText("좌폭, 우폭과 사유를 쉼표로 구분해 입력하세요.")
                return
        option["corrections"] = corrections
        self.changed()

    def config(self):
        spec = deepcopy(self.initial)
        spec.update(
            format="KPG-widen/1",
            target_m=_number(self.target, "목표 폭"),
            include_slopes=self.slopes.isChecked(),
            observed=dict(
                purpose="existing_observed",
                layer=self.layer.currentData(),
                max_width_m=_number(self.max_width, "최대 편측 폭"),
            ),
        )
        if self.handles.text().strip():
            spec["observed"]["handles"] = [h.strip() for h in self.handles.text().split(",")]
        if "section" in spec:
            spec["section"]["removal_m"] = 0
        prior = deepcopy(self.edited)
        options = {}
        for key, (enable, band) in self.choices.items():
            if not enable.isChecked():
                continue
            item = options[key] = prior.get(key, {})
            if key == "D":
                item["taper"] = _points(self.taper.text())
            if key == "E":
                item["axis"] = dict(points=_points(self.points.text()), radius_m=_number(self.radius, "반경"))
            text = band.text().strip()
            if text:
                ranges = None if text == "전면" else [] if text == "존치" else _points(text)
                if ranges == [] and text != "존치":
                    raise ValueError("존치 또는 철거 횡거리를 입력하세요")
                old = item.get("removal")
                if (
                    old
                    and self.original_depth == (self.depth.text(), self.lowered.isChecked())
                    and old["ranges"] == ranges
                ):
                    item["removal"] = old
                else:
                    item["removal"] = dict(
                        ranges=ranges,
                        depth_m=_number(self.depth, "철거 두께") if ranges != [] else 0.0,
                        ground_stage="after" if self.lowered.isChecked() else "before",
                    )
            else:
                item.pop("removal", None)
        spec["options"] = options
        # 저장한 설정을 열기만 한 경우 0과 0.0 또는 생략된 기본값이 판을 바꾸지 않게 한다.
        if self.initial["format"] == "KPG-widen/1":
            if not spec["include_slopes"] and "include_slopes" not in self.initial:
                spec.pop("include_slopes")
            if "E" in options:
                axis = options["E"]["axis"]
                if not axis["radius_m"] and "radius_m" not in self.initial["options"].get("E", {}).get(
                    "axis", {}
                ):
                    axis.pop("radius_m")
            for name, item in options.items():
                if self.initial["options"].get(name) == item:
                    options[name] = deepcopy(self.initial["options"][name])
            for key in ("observed", "target_m"):
                if spec[key] == self.initial[key]:
                    spec[key] = deepcopy(self.initial[key])
        return spec

    def _start(self, task, kind):
        from .desktop import Job

        self.kind = kind
        self.job = Job(task, self)
        self.body.setEnabled(False)
        self.status.setText("원도와 설계판을 대조하고 있습니다.")
        self.job.finished.connect(self._finish)
        self.job.start()

    def refresh(self):
        try:
            spec = self.config()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        self._start(lambda _: calculate(self.base, spec, self.old, cache=self.cache), "preview")

    def save_to(self, output=None, issue=False):
        if not self.result:
            return
        folder = output or QFileDialog.getExistingDirectory(self, "검토 결과를 저장할 위치")
        if folder:
            key = self.table.item(self.table.currentRow(), 0).text() if issue else None
            spec, reviewer = self.config(), self.reviewer.text()
            self._start(
                lambda _: publish(
                    self.base,
                    spec,
                    folder,
                    previous=self.previous,
                    expected=self.result,
                    issue=key,
                    reviewer=reviewer,
                ),
                "save",
            )

    def _finish(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.body.setEnabled(True)
        if job.error:
            self.status.setText(str(job.error))
            return
        if self.kind == "save":
            self.saved, self.old = job.result
            self.previous = self.saved / "comparison.json"
            self.open.setEnabled(True)
            self.refresh()
            return
        self.result, self.views = job.result
        self.table.setRowCount(len(self.result["options"]))
        for i, (k, a) in enumerate(self.result["options"].items()):
            values = [
                k,
                *[
                    a["totals"].get(f)
                    for f in (
                        "plan_m2",
                        "removal_plan_m3",
                        "building_m2",
                        "wall_m",
                        "parcel_m2",
                        "cut_m3",
                        "fill_m3",
                    )
                ],
                a["state"],
            ]
            for j, v in enumerate(values):
                text = f"{v:,.3f}" if isinstance(v, (int, float)) else str(v) if v is not None else "미산정"
                cell = QTableWidgetItem(text)
                cell.setTextAlignment(Qt.AlignCenter)
                self.table.setItem(i, j, cell)
        self.save.setEnabled(True)
        self.table.selectRow(0)
        self._show(0)
        if self.saved:
            self.status.setText("저장 완료   " + str(self.saved))

    def _show(self, i, *_):
        if not self.result or i < 0 or not self.table.item(i, 0):
            return
        k = self.table.item(i, 0).text()
        a = self.result["options"][k]
        self.canvas.result = self.views.get(k)
        self.canvas.points = _points(self.points.text()) if k == "E" else []
        self.canvas.update()
        self.hint.setText(
            k
            + "안   ·   "
            + TITLES[k]
            + "    |    "
            + str(len(a["widths"]))
            + "개 측선    |    "
            + a["state"]
        )
        notes = (
            "   /   ".join(a["blockers"] + a["notes"])
            or "확인된 범위의 검토값입니다. 실제 편입과 법령 기준은 미검토입니다."
        )
        if "coverage" in a:
            c = a["coverage"]
            if c["missing_m2"] is not None:
                self.hint.setText(
                    self.hint.text()
                    + f"    |    결측 {c['missing_m2']:.3f} ㎡ · 보류 {c['missing_length_m']:g} m"
                )
        self.status.setToolTip(notes)
        self.status.setText(notes[:150])
        self.add_station.setEnabled(bool(a["widths"]))
        self.adopt.setEnabled(bool(a["transitions_m"] or a.get("missing_stations_m")))
        self.correct.setEnabled(any("source_sha256" in w for w in a["widths"]))
        self.issue.setEnabled(
            bool(self.saved and not a["blockers"] and a["totals"].get("cut_m3") is not None)
        )

    def _open(self):
        if self.saved:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.saved)))

    def done(self, result):
        if not self.job:
            super().done(result)
