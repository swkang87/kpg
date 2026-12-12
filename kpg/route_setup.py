"""종횡단용 현장 YAML을 새 파일로 만든다. 점군은 머리글만 읽고 선형·실측은 실제 입력기로 검사한다."""
import math
import os
from pathlib import Path
import re

import laspy
from pyproj import Transformer
from pyproj.exceptions import ProjError
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QScrollArea, QVBoxLayout)
import yaml

from .centerline import CURVES, Route, open_dxf, read_route
from .config import Config, InputError, decoded, positive
from .crs import Plane, projected
from .desktop_widgets import button, label, panel
from .sections import horizontal, make_sections, plane_gap, read_measured, start_station


class _Check:
    """저장 전 검사에서는 실행 폴더를 만들지 않고 첫 입력 오류를 대화상자에 표시한다."""
    errors = 0

    def read(self, path):
        return decoded(path)[0]

    def error(self, code, message, **where):
        prefix = f"{where['row']}행 " if where.get("row") else ""
        raise InputError(prefix + str(message))

    def note(self, *args, **kwargs):
        pass

    track = summary = warn = note


def _cloud(path):
    with laspy.open(path) as reader:
        header = reader.header
        stored = header.parse_crs()
        if not stored or not header.point_count:
            raise InputError("좌표계가 기록된 비어 있지 않은 LAS/LAZ가 필요합니다")
        if any(a.unit_conversion_factor != 1 or a.direction != "up" for a in stored.axis_info[2:]):
            raise InputError("점군의 높이는 위쪽이 양수인 미터 단위여야 합니다")
        if any(not math.isfinite(v) or v <= 0 for v in header.scales):
            raise InputError("점군의 좌표 배율을 확인하세요")
        source, name = projected(horizontal(stored))
        low, high = header.mins[:2], header.maxs[:2]
        if not all(math.isfinite(x) for x in (*low, *high)) or (low > high).any():
            raise InputError("점군의 좌표 범위를 확인하세요")
        gap = plane_gap(source, projected(name)[0], [low, high, (low + high) / 2])
        if gap is None or gap > .001:
            raise InputError("점군의 좌표계를 EPSG 번호로 확인할 수 없습니다")
        return name, (*low, *high)


def _validate(data):
    cfg = Config(Path.cwd() / "현장.yaml", "", "utf-8", data)
    plane = Plane(cfg)
    run = _Check()
    vertices, lines = read_route(cfg, run, plane)
    route = Route(vertices)
    start, _ = start_station(data["sections"])
    if route.total / data["sections"]["interval_m"] > 10_000:
        raise InputError("횡단이 10,000개를 넘습니다. 간격을 늘리거나 구간을 나누세요")
    sections = make_sections(cfg, route, lines)
    source, bounds = _cloud(cfg.file("pointcloud", "file"))
    data["pointcloud"]["crs"] = source
    west, south, east, north = Transformer.from_crs(
        source, plane.crs, always_xy=True).transform_bounds(*bounds, errcheck=True)

    def overlaps(section):
        (x1, y1), (x2, y2) = section.at(-section.left), section.at(section.right)
        return (min(x1, x2) <= east + .15 and max(x1, x2) >= west - .15 and
                min(y1, y2) <= north + .15 and max(y1, y2) >= south - .15)

    if not any(map(overlaps, sections)):
        raise InputError("횡단과 점군의 위치가 겹치지 않습니다. 현장 EPSG와 실제 좌표를 확인하세요")
    if "measured" in data:
        probes = read_measured(cfg, run, plane, sections, vertices, start, 1.)
        if not probes:
            raise InputError("실측 CSV에 자료 행이 없습니다")
        if not any(west - .3 <= p.e <= east + .3 and south - .3 <= p.n <= north + .3 for p in probes):
            raise InputError("실측점과 점군이 겹치지 않습니다. X(북), Y(동) 순서와 좌표계를 확인하세요")


def _write(path, data):
    if not path.suffix:
        path = path.with_suffix(".yaml")
    if path.suffix.lower() not in (".yaml", ".yml"):
        raise InputError("파일 이름의 확장자는 .yaml 또는 .yml이어야 합니다")
    for key in ("pointcloud", "centerline", "measured"):
        if key in data:
            try:
                data[key]["file"] = Path(os.path.relpath(data[key]["file"], path.parent)).as_posix()
            except ValueError:  # Windows의 다른 드라이브는 상대 경로로 표현할 수 없다.
                pass
    raw = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    try:
        stream = path.open("x", encoding="utf-8", newline="\n")
    except FileExistsError as exc:
        raise InputError("이미 있는 파일입니다. 새 파일 이름을 지정하세요") from exc
    try:
        with stream:
            stream.write(raw)
    except OSError:
        path.unlink(missing_ok=True)
        raise
    return path


class Setup(QDialog):
    def __init__(self, parent, cloud=None):
        super().__init__(parent)
        self.path = None
        self.setWindowTitle("KPG  |  현장 YAML 만들기")
        self.resize(660, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.addWidget(label("종횡단 현장 설정", "hero"))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        page, body = panel("work", margin=6)
        scroll.setWidget(page)
        layout.addWidget(scroll, 1)
        form = QFormLayout()
        form.setVerticalSpacing(8)
        body.addLayout(form)
        self.paths = {}
        self.cloud_info = label("", "muted")
        self.cloud_info.setWordWrap(True)
        self.layer, self.section_layer = QComboBox(), QComboBox()
        self.reverse = QCheckBox("DXF 중심선 진행 방향 뒤집기")
        for combo in (self.layer, self.section_layer):
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._file(form, "cloud", "점군", "LAS · LAZ (*.las *.laz)", self._inspect)
        form.addRow("", self.cloud_info)
        self.classes = QComboBox()
        self.classes.addItems(["지면만  ·  분류 2", "전체 분류  ·  수목과 건물 포함"])
        form.addRow("사용할 점", self.classes)
        self._file(form, "centerline", "중심선", "DXF · CSV (*.dxf *.csv)", self._layers)
        form.addRow("중심선 레이어", self.layer)
        form.addRow("횡단선 레이어 (선택)", self.section_layer)
        form.addRow("", self.reverse)
        self._file(form, "measured", "실측 CSV (선택)", "CSV (*.csv)")
        form.addRow("", label("DXF는 x=동, y=북   ·   CSV는 X=북, Y=동   ·   실측은 점명,X,Y,H", "muted"))
        self.values = {}
        for key, title, hint in (
                ("epsg", "도면·CSV의 현장 EPSG", "미터 단위 투영 좌표계 번호"),
                ("datum", "표고 기준명", "점군과 실측에 공통으로 적용한 표고 기준"),
                ("left", "왼쪽 폭 (m)", "진행 방향 기준"), ("right", "오른쪽 폭 (m)", "진행 방향 기준"),
                ("interval", "횡단 간격 (m)", "그려진 횡단선은 해당 위치에서 우선 적용"),
                ("start", "첫 측점", "거리(m) 또는 No.36+13.4"), ("base", "측점 번호 간격 (m)", "")):
            edit = QLineEdit()
            edit.setObjectName("fieldValue")
            edit.setPlaceholderText(hint)
            self.values[key] = edit
            form.addRow(title, edit)
        self.values["base"].setText("20")
        self.confirm = QCheckBox("도면·CSV의 실제 좌표와 EPSG, 점군·실측의 표고 기준과 단위(m)를 확인했습니다.")
        for edit in (*self.paths.values(), self.values["epsg"], self.values["datum"]):
            edit.textChanged.connect(lambda: self.confirm.setChecked(False))
        body.addWidget(self.confirm)
        body.addStretch()
        self.notice = label("점군의 평면 좌표만 현장 좌표계로 변환합니다. 표고는 변환하지 않습니다.", "muted")
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("취소", "", self.reject))
        self.save = button("새 YAML 저장", "content-save-outline", self.accept, "primary")
        row.addWidget(self.save)
        layout.addLayout(row)
        for action in self.findChildren(type(self.save)):
            action.setAutoDefault(False)
        self._layers()
        if cloud:
            self.paths["cloud"].setText(str(cloud))
            self._inspect()

    def _file(self, form, key, title, pattern, changed=None):
        edit = QLineEdit()
        edit.setObjectName("fieldValue")
        edit.setClearButtonEnabled(True)
        self.paths[key] = edit

        def choose():
            name = QFileDialog.getOpenFileName(self, title, "", pattern)[0]
            if name:
                edit.setText(name)
                if changed:
                    changed()

        if changed:
            edit.editingFinished.connect(changed)
        row = QHBoxLayout()
        row.addWidget(edit, 1)
        row.addWidget(button("", "folder-open-outline", choose, "tool", title))
        form.addRow(title, row)

    def _inspect(self):
        try:
            name, _ = _cloud(Path(self.paths["cloud"].text().strip()))
            self.cloud_info.setText(f"점군 좌표계   {name}")
        except Exception as exc:
            self.cloud_info.setText(f"점군 확인 필요   {exc}")

    def _layers(self):
        path = Path(self.paths["centerline"].text().strip())
        dxf = path.suffix.lower() == ".dxf"
        changed = path != getattr(self, "_layer_path", None)
        self._layer_path = path
        if changed:
            self.reverse.setChecked(False)
        names = []
        if dxf:
            try:
                doc = open_dxf(_Check(), path)
                names = sorted({e.dxf.layer for e in doc.modelspace() if e.dxftype() in CURVES})
            except Exception as exc:
                self.notice.setText(str(exc))
        for combo in (self.layer, self.section_layer):
            old = combo.currentText()
            combo.clear()
            combo.addItems(["", *names])
            if not changed and old in names:
                combo.setCurrentText(old)
            combo.setEnabled(dxf)
        self.reverse.setEnabled(dxf)

    def _config(self):
        paths = {k: Path(v.text().strip()).absolute() for k, v in self.paths.items() if v.text().strip()}
        for key, suffixes, title in (("cloud", (".las", ".laz"), "점군 LAS/LAZ"),
                                     ("centerline", (".dxf", ".csv"), "중심선 DXF/CSV"),
                                     ("measured", (".csv",), "실측 CSV")):
            if key == "measured" and key not in paths:
                continue
            if key not in paths or not paths[key].is_file() or paths[key].suffix.lower() not in suffixes:
                raise InputError(f"{title} 파일을 확인하세요")
        fields = {k: edit.text().strip() for k, edit in self.values.items()}
        code = re.fullmatch(r"(?:EPSG:)?([0-9]+)", fields["epsg"], re.IGNORECASE)
        if not code:
            raise InputError("도면·CSV의 현장 EPSG 번호를 입력하세요")
        try:
            _, epsg = projected("EPSG:" + code[1])
        except ProjError as exc:
            raise InputError("현장 EPSG 번호에 해당하는 투영 좌표계를 확인하세요") from exc
        datum = fields["datum"]
        if datum.casefold() in ("", "없음", "미지정", "미확인", "unknown", "none", "n/a", "-"):
            raise InputError("점군과 실측의 표고 기준명을 확인해 입력하세요")
        if not self.confirm.isChecked():
            raise InputError("현장 좌표계와 표고 기준을 확인하세요")
        route = dict(file=str(paths["centerline"]))
        if paths["centerline"].suffix.lower() == ".dxf":
            route.update(layer=self.layer.currentText().strip(), reverse=self.reverse.isChecked())
            if self.section_layer.currentText().strip():
                route["section_layer"] = self.section_layer.currentText().strip()
        group = dict(start_station_m=fields["start"], station_base_m=positive(fields["base"], "측점 번호 간격"),
                     interval_m=positive(fields["interval"], "횡단 간격"),
                     left_m=positive(fields["left"], "왼쪽 폭"), right_m=positive(fields["right"], "오른쪽 폭"))
        data = dict(project=dict(output_dir="종횡단 결과"), crs=dict(horizontal=epsg),
                    pointcloud=dict(file=str(paths["cloud"]), classes=[2] if self.classes.currentIndex() == 0 else "all",
                                    vertical_reference=datum),
                    centerline=route, sections=group)
        if "measured" in paths:
            data["measured"] = dict(file=str(paths["measured"]), vertical_reference=datum)
        _validate(data)
        return data

    def accept(self):
        try:
            data = self._config()
            name = QFileDialog.getSaveFileName(self, "새 현장 설정 저장", "", "현장 YAML (*.yaml *.yml)",
                                               options=QFileDialog.Option.DontConfirmOverwrite)[0]
            if not name:
                return
            self.path = _write(Path(name), data)
        except Exception as exc:
            self.notice.setStyleSheet("color: #f5c17f")
            self.notice.setText(str(exc))
            return
        super().accept()


def launch(parent, cloud: Path | None = None) -> Path | None:
    dialog = Setup(parent, cloud)
    return dialog.path if dialog.exec() == QDialog.DialogCode.Accepted else None
