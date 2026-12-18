"""도로 주창과 토공 계산판이 공유하는 기본자료, 도면배치, CAD 출력."""
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import Qt, QRectF, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QTransform
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QDoubleSpinBox, QFileDialog, QFormLayout, QGraphicsScene, QGraphicsView,
                               QHBoxLayout, QLabel, QMenuBar, QMessageBox, QPushButton, QRadioButton,
                               QLineEdit, QListWidget, QSpinBox, QToolButton, QVBoxLayout, QWidget)
from ezdxf.colors import aci2rgb
from ezdxf.path import make_path

from .road_plot import KINDS, FORMS, NUMBER_MODES, Source, caption, defaults, station_text_width
from .road_arrangement import Arrangements
from .road_link import outside
from .road_publication_dialog import CheckTable, OutputForm, OutputName
from .road_check_dialog import LayoutReview, Review
from .road_workspace import MENU_STYLE

LIGHT = """
QDialog {background:#f1f4f8;}
QDialog QLabel, QDialog QRadioButton, QDialog QCheckBox {color:#102a42; font-size:15px;}
QDialog QComboBox, QDialog QSpinBox, QDialog QDoubleSpinBox, QDialog QPushButton {
    background:#ffffff; color:#12293c; border:1px solid #879eaf; border-radius:3px;
    padding:5px 7px; font-size:15px; min-width:74px;}
QDialog QComboBox QAbstractItemView {background:white; color:#12293c;
    selection-background-color:#145b91; selection-color:white;}
QDialog QSpinBox:focus, QDialog QDoubleSpinBox:focus, QDialog QComboBox:focus {
    background:#fff2b7; border:1px solid #0955a5;}
QDialog QPushButton:default, QDialog QPushButton:hover {background:#095589; color:white;}
QDialog QPushButton:disabled, QDialog QSpinBox:disabled,
QDialog QDoubleSpinBox:disabled {background:#e3ebf1; color:#657682;}
QDialog QLabel#alert {color:#a33216;}
"""


class Basic(QDialog):
    def __init__(self, parent, source, kind, index, cfg):
        super().__init__(parent)
        self.setWindowTitle({"선형도": "평면선형도 출력", "계획평면도": "계획평면도 선택사항"}.get(kind, kind+" 기본자료"))
        self.setStyleSheet(LIGHT)
        self.setMinimumWidth(465)
        self.cfg = cfg
        self.inputs = {}
        self.automatic = {}
        form = QFormLayout(self)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setContentsMargins(21, 22, 21, 17)
        form.setSpacing(9)
        def number(key, title, limit=10000, decimals=None, low=0, auto=False):
            box = QSpinBox() if decimals is None else QDoubleSpinBox()
            if decimals is not None:
                box.setDecimals(decimals)
            box.setRange(low, limit)
            box.setValue(getattr(cfg, key) or 0)
            box.setAccessibleName(title)
            box.setKeyboardTracking(False)
            if auto:
                row = QHBoxLayout()
                toggle = QCheckBox("자동(&A)" if key == "columns" else "자동(&D)")
                toggle.setAccessibleName(title+" 자동")
                toggle.toggled.connect(box.setDisabled)
                toggle.setChecked(box.value() == 0)
                self.automatic[key] = toggle
                row.addWidget(toggle)
                row.addWidget(box, 1)
                row.addWidget(QLabel("(개)"))
                form.addRow(title, row)
            else:
                form.addRow(title, box)
            self.inputs[key] = box
            return box
        def flag(key, title, yes, no):
            row = QHBoxLayout()
            group = QButtonGroup(self)
            for i, text in ((1, yes), (0, no)):
                opt = QRadioButton(text)
                group.addButton(opt, i)
                row.addWidget(opt)
                opt.setChecked(i == int(getattr(cfg, key)))
            form.addRow(title, row)
            self.inputs[key] = group
        def stations():
            names = [caption(r) for r in source.rows]
            for key, title in (("first", "시작측점 (m)"), ("last", "끝측점 (m)")):
                combo = QComboBox()
                combo.setAccessibleName(title)
                combo.addItems(names)
                val = getattr(cfg, key)
                combo.setCurrentIndex(len(names)-1 if val is None else val)
                form.addRow(title, combo)
                self.inputs[key] = combo
            return names

        if kind in KINDS[:2]:
            number("horizontal", "수평 SCALE(&H)", low=1)
            number("vertical", "수직 SCALE(&V)", low=1)
            names = stations()
            single = QPushButton(f"현재 측점만   {names[index]}")
            single.clicked.connect(lambda: [self.inputs[k].setCurrentIndex(index) for k in ("first", "last")])
            if kind == "횡단면도":
                form.addRow("", single)
                number("interval", "출력간격(&I) (m)", 1000000, 4)
                number("columns", "도면당 줄 수", 99, auto=True)
                number("per_column", "줄당 단면수", 99, auto=True)
                row = QHBoxLayout()
                group = self.inputs["form"] = QButtonGroup(self)
                for title, i in (("보이기(&T)", 0), ("감추기(&U)", 1)):
                    opt = QRadioButton(title)
                    group.addButton(opt, i)
                    row.addWidget(opt)
                    opt.setChecked((cfg.form == FORMS[1]) == bool(i))
                form.addRow("토공테이블", row)
                self.rp_table = QCheckBox("RP 기본 서식")
                self.rp_table.setChecked(cfg.rp_table if cfg.rp_table is not None else
                                         all(r.get("derived_mass") for r in source.detail_rows))
                self.rp_table.setToolTip("토사·리핑암·노체·노상 채택 면적을 표시합니다. "
                                         "입력 원값·구간 수량을 함께 보려면 체크를 해제하세요.")
                if source.detail_table:
                    self.rp_table.setToolTip("토사절토 면적과 노반준비공·거적 절토 길이를 표시합니다.")
                row.addWidget(self.rp_table)
                flag("ground_only", "작업 대상", "지반선(&O)", "지반선+계획선(&P)")
                flag("grid", "눈금표시", "Yes(&Y)", "No(&N)")
                self.gap = QCheckBox("평탄 절토 좌측 0.5 mm 자동 적용" if cfg.rp_gap is None
                                     else "평탄 절토 좌측 0.5 mm 띄우기")
                self.gap.setChecked(cfg.rp_gap is not False)
                self.gap.setToolTip("자동은 양측 지반이 연장된 1:100 평탄 절토의 한 줄·세 줄에 적용합니다. "
                                    "설계 좌표와 계산 경계는 유지합니다.")
                form.addRow("RP 표시 간격", self.gap)
            else:
                number("interval", "텍스트 간격(&I) (m)", 1000000, 4)
                choices = QHBoxLayout()
                group = QButtonGroup(self)
                for text, auto in (("예(&Y)", False), ("아니오(&N)", True)):
                    option = QRadioButton(text)
                    group.addButton(option)
                    choices.addWidget(option)
                    option.setChecked((cfg.pole is None) == auto)
                    if auto:
                        self.auto = option
                form.addRow("폴 최하단 높이맞춤", choices)
                pole = number("pole", "폴 최하단 높이(&L)", 100000, 3, -100000)
                pole.setDisabled(self.auto.isChecked())
                self.auto.toggled.connect(pole.setDisabled)
                flag("grid", "방안선 표시", "예(&O)", "아니오(&X)")
        else:
            number("plan_step", "계산간격(&I) (m)", 100000, 4, .01)
            number("chain", "체인표시간격(&C) (m)", 100000, 4)
            self.shoulders = QCheckBox("길어깨 출력(&G)")
            self.shoulders.setChecked(cfg.shoulders)
            form.addRow("평면선형", self.shoulders)
            if kind == "계획평면도":
                flag("ip_boxes", "IP 박스 출력", "예(&Y)", "아니오(&N)")
                stations()
                self.marks = QCheckBox("주·보조 측점 기호")
                self.marks.setChecked(cfg.plan_marks if cfg.plan_marks is not None else
                                      len(source.line.curves) > 1 or any(hasattr(c, "ts_m") for c in source.line.curves))
                self.additional = QCheckBox("추가 측점 표시")
                self.additional.setChecked(cfg.extra_marks)
                self.additional.setEnabled(self.marks.isChecked())
                self.marks.toggled.connect(self.additional.setEnabled)
                form.addRow(self.marks, self.additional)
            number("interval", "측점 표시간격(&S) (m)", 100000, 4)
            number("grid_step", "도각 1개의 거리(&D) (m)", 100000, 4)
            number("grid_labels", "좌표 표기 간격", 1000, low=1)
            if kind == "계획평면도":
                form.addRow(QLabel("주측점 간격 0은 100 m, 체인 간격 0은 보조 기호 생략"))
            else:
                form.addRow(QLabel("계산간격은 길어깨선의 최대 분할 길이입니다."))
            form.addRow(QLabel("동·북 실좌표 (m)     /     간격 0은 도각 생략"))
        if source.native_detail(kind, replace(cfg, rp_detail=True)):
            label = "평탄 지반 2열 배치와 장별 사면층" if kind == "횡단면도" else "측구선 정점 간소화"
            self.rp_detail = QCheckBox(label+" (비교용)")
            self.rp_detail.setChecked(cfg.rp_detail is not False)
            self.rp_detail.setToolTip("1:100 평탄 지반 전체 양식에서 적용합니다. 도면층 이름으로 절성토를 판정하지 마세요."
                                      if kind == "횡단면도" else
                                      "전 구간 1 m 간격에서 적용합니다. 표시 편차 상한은 0.125 m입니다. 정밀 좌표는 해제하세요.")
            form.addRow("RP 상세 작도", self.rp_detail)
        self.error = QLabel()
        self.error.setObjectName("alert")
        self.error.setWordWrap(True)
        form.addRow(self.error)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("확인")
        buttons.button(QDialogButtonBox.Cancel).setText("취소")
        buttons.button(QDialogButtonBox.Ok).setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        first = next(iter(self.inputs.values()))
        first.setFocus()
        first.selectAll()

    def accept(self):
        args = {}
        for key, box in self.inputs.items():
            if isinstance(box, QButtonGroup):
                args[key] = FORMS[box.checkedId()] if key == "form" else bool(box.checkedId())
            elif isinstance(box, QComboBox):
                args[key] = box.currentIndex()
            else:
                box.interpretText()
                args[key] = box.value()
        if hasattr(self, "rp_detail"):
            args["rp_detail"] = self.rp_detail.isChecked()
        if "pole" in args and self.auto.isChecked():
            args["pole"] = None
        if "plan_step" in args:
            args["shoulders"] = self.shoulders.isChecked()
        if "ip_boxes" in args:
            args["plan_marks"] = self.marks.isChecked()
            args["extra_marks"] = self.additional.isChecked()
            if args["first"] == args["last"]:
                self.error.setText("시작측점과 끝측점을 다르게 지정하세요.")
                return
        if "ground_only" in args:
            args["rp_table"] = self.rp_table.isChecked()
            args["rp_gap"] = self.gap.isChecked() if self.cfg.rp_gap is not None else (
                None if self.gap.isChecked() else False)
            for key, toggle in self.automatic.items():
                if toggle.isChecked():
                    args[key] = 0
                elif not args[key]:
                    self.error.setText(self.inputs[key].accessibleName()+"에 1 이상 입력하거나 자동을 선택하세요.")
                    self.inputs[key].setFocus()
                    return
            last = self.inputs["last"].count()-1 if self.cfg.last is None else self.cfg.last
            if args["last"] != last or any(args[k] != getattr(self.cfg, k)
                                           for k in ("first", "interval", "columns", "per_column")):
                args["column_counts"] = None
            if (args["first"], args["last"], args["interval"]) != (0, self.inputs["last"].count()-1, 0):
                args["selection"] = None
        if args.get("first", 0) > args.get("last", 0):
            self.error.setText("끝측점이 시작측점 앞에 있습니다.")
            return
        self.cfg = replace(self.cfg, **args)
        super().accept()


class Canvas(QGraphicsView):
    picked = Signal(int)
    moved = Signal(str, float, float)
    cancelled = Signal()

    def __init__(self):
        super().__init__()
        self.boxes = []
        self.drag_note = None
        self.edit_notes = False
        self.paper = self.selected = self.pressed = None
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor("#060b13"))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)

    def show_plot(self, plot):
        self.boxes.clear()
        self.paper = self.selected = self.pressed = None
        scene = self.scene()
        scene.clear()
        self.drag_note = None
        self.plan_rect = QRectF()
        for entity, key in plot.visible_items():
            d = entity.dxf
            aci = plot.doc.layers.get(d.layer).color
            color = QColor({1: "#ff5454", 3: "#62ee86", 4: "#59edff"}.get(aci, QColor(*aci2rgb(aci)).name()))
            if entity.dxftype() == "TEXT":
                item = scene.addSimpleText(d.text, QFont("Malgun Gothic", 24, QFont.DemiBold))
                item.setData(0, key)
                item.setBrush(QColor("#caffae") if d.layer == "표내용문자" else color)
                rect = item.boundingRect()
                scale = d.height*1.35/rect.height()
                _, anchor, _ = entity.get_placement()
                item.setPos(anchor.x, -anchor.y)
                if d.valign == 0:
                    metrics = QFontMetricsF(item.font())
                    x = metrics.horizontalAdvance(d.text)*{1: .5, 2: 1}.get(d.halign, 0)
                    y = metrics.ascent()
                    # 일부 Qt 글꼴 백엔드는 대문자 높이를 제공하지 않는다.
                    if metrics.capHeight() > 0:
                        scale = d.height / metrics.capHeight()
                else:
                    x, y = rect.center().x(), rect.center().y()
                sx = scale
                if d.layer == "측점문자" and plot.layout >= 12 and rect.width() > 0:
                    # 대체 글꼴도 평면도에서 확보한 측점 문자 폭 안에 그린다.
                    sx = min(sx, station_text_width(d)/rect.width())
                item.setTransform(QTransform().rotate(-d.rotation).scale(sx*d.width, scale)
                                  .translate(-x, -y))
                if key:
                    self.plan_rect = self.plan_rect.united(item.sceneBoundingRect())
                continue
            vertices = iter(make_path(entity).flattening(.025))
            start = next(vertices)
            path = QPainterPath()
            path.moveTo(start.x, -start.y)
            for v in vertices:
                path.lineTo(v.x, -v.y)
            pen = QPen(color)
            pen.setCosmetic(True)
            pen.setWidthF(1.1 if d.layer in ("표주요선", "도각선", "보조그리드선") else 1.8)
            scene.addPath(path, pen).setData(0, key)
            if plot.kind == "계획평면도" and d.layer != "도각선":
                self.plan_rect = self.plan_rect.united(path.boundingRect().adjusted(-.1, -.1, .1, .1))
        if plot.kind == "횡단면도":
            self.mark_y = [-p["ground_y"] for p in plot.positions]
            for pos, w in zip(plot.positions, plot.pick_widths, strict=True):
                j = (pos["page"]-1)*plot.columns + pos["column"]-1
                h = 520/plot.sizes[j]
                x = pos["center_x"]
                y = -12-(pos["level"]-.5)*h
                top = min(y-min(88, h/2), -pos["ground_y"]-20)
                bottom = max(y+min(88, h/2), -pos["foot"]+4)
                self.boxes.append(QRectF(x-w/2, top, w, bottom-top))
                text = scene.addSimpleText(pos["label"], QFont("Malgun Gothic", 14, QFont.Bold))
                text.setBrush(QColor("#ffdf68"))
                text.setScale(.18)
                text.setPos(pos["center_x"]-.09*text.boundingRect().width(), -pos["foot"]+1)
        scene.setSceneRect(scene.itemsBoundingRect().adjusted(-4, -4, 4, 4))
        self.fit()

    def fit(self):
        self.paper = None
        self.setSceneRect(self.scene().sceneRect())
        self.viewport().update()
        self.fitInView(self.sceneRect(), Qt.KeepAspectRatio)

    def fit_plan(self):
        if self.plan_rect.isValid():
            self.fitInView(self.plan_rect.adjusted(-5, -5, 5, 5), Qt.KeepAspectRatio)

    def drawForeground(self, painter, rect):
        if self.paper:
            outside = QPainterPath()
            outside.addRect(rect)
            sheet = QPainterPath()
            sheet.addRect(self.paper)
            painter.fillPath(outside.subtracted(sheet), QColor("#394552"))
        if self.selected is not None:
            box = self.boxes[self.selected]
            pen = QPen(QColor("#29efff"), 1.6)
            pen.setCosmetic(True)
            painter.setPen(pen)
            painter.drawRect(box)
            painter.setPen(QPen(QColor("#ff4848"), 0))
            painter.drawRect(QRectF(box.center().x()-10, self.mark_y[self.selected]-10, 20, 20))

    def set_note_mode(self, enabled):
        self.edit_notes = enabled
        self.cancel_move()
        self.setDragMode(QGraphicsView.NoDrag if enabled else QGraphicsView.ScrollHandDrag)
        if enabled:
            self.viewport().setCursor(Qt.CrossCursor)
        else:
            self.viewport().unsetCursor()

    def cancel_move(self):
        if self.drag_note:
            self.scene().removeItem(self.drag_note[2])
            self.drag_note = None

    def mouseMoveEvent(self, event):
        if self.drag_note:
            _, start, ghost = self.drag_note
            ghost.setPos(self.mapToScene(event.pos())-start)
            return
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event):
        if self.edit_notes and event.button() == Qt.RightButton:
            if self.drag_note:
                self.cancel_move()
            else:
                self.cancelled.emit()
            return
        if self.edit_notes and event.button() == Qt.LeftButton:
            self.cancel_move()
            hit = next((item for item in self.items(event.pos()) if item.data(0)), None)
            if hit:
                key = hit.data(0)
                box = QRectF()
                for item in self.scene().items():
                    if item.data(0) == key:
                        box = box.united(item.sceneBoundingRect())
                pen = QPen(QColor("#ffd65e"), 1, Qt.DashLine)
                pen.setCosmetic(True)
                ghost = self.scene().addRect(box, pen)
                self.drag_note = key, self.mapToScene(event.pos()), ghost
            return
        self.pressed = event.position() if event.button() == Qt.LeftButton else None
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if self.edit_notes and event.button() == Qt.LeftButton:
            if self.drag_note:
                key, start, _ = self.drag_note
                self.cancel_move()
                delta = self.mapToScene(event.pos())-start
                if delta.manhattanLength()*self.transform().m11() > 3:
                    self.moved.emit(key, delta.x(), -delta.y())
            return
        super().mouseReleaseEvent(event)
        start, self.pressed = self.pressed, None
        if start is None or (event.position()-start).manhattanLength() > 4 or not self.boxes:
            return
        point = self.mapToScene(event.position().toPoint())
        self.picked.emit(next((i for i, box in enumerate(self.boxes) if box.contains(point)
                              and (not self.paper or self.paper.contains(point))), -1))

    def wheelEvent(self, event):
        n = 1.22 if event.angleDelta().y() > 0 else 1/1.22
        self.scale(n, n)

    def mouseDoubleClickEvent(self, event):
        self.fit()


class SheetDialog(QDialog):
    def __init__(self, parent, title="횡단면도"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.body = QVBoxLayout(self)
        row = QHBoxLayout()
        self.body.addLayout(row)
        self.fields = QFormLayout()
        row.addLayout(self.fields, 1)
        buttons = QDialogButtonBox(Qt.Vertical)
        self.ok = buttons.addButton("확인(&O)", QDialogButtonBox.AcceptRole)
        self.ok.setDefault(True)
        buttons.addButton("취소", QDialogButtonBox.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons, 0, Qt.AlignTop)


class ColumnDialog(SheetDialog):
    def __init__(self, view):
        super().__init__(view)
        self.resize(425, 145)
        self.view = view
        self.count = QSpinBox()
        self.count.setRange(0, 99)
        self.fields.addRow("새로운 줄수", self.count)
        self.note = QLabel("0은 자동 배치입니다. 선택한 순서를 유지합니다.")
        self.note.setWordWrap(True)
        self.body.addWidget(self.note)
        self.count.setFocus()
        self.count.selectAll()

    def accept(self):
        self.count.interpretText()
        cols = self.count.value()
        total = len(self.view.plot.positions)
        if cols > total:
            self.note.setText(f"현재 배치한 단면은 {total}개입니다.")
            return
        per = 0
        sizes = None
        if cols:
            # 기존 한 장의 단면을 새 줄 수에 맞게 나누고 긴 구간은 용지 높이에서 끊는다.
            size = max(sum(self.view.plot.sizes[i:i+self.view.plot.columns])
                       for i in range(0, len(self.view.plot.sizes), self.view.plot.columns))
            per = min(self.view.plot.capacity, (size+cols-1)//cols)
            sizes = []
            for start in range(0, total, cols*per):
                n = min(cols*per, total-start)
                q, remainder = divmod(n, cols)
                sizes.extend(q+(j < remainder) for j in range(min(cols, n)))
        cfg = replace(self.view.cfg, columns=cols, per_column=per, column_counts=sizes)
        try:
            self.view.source.draw("횡단면도", cfg)
        except (ValueError, ArithmeticError) as exc:
            self.note.setText(str(exc))
            return
        self.cfg = cfg
        super().accept()


class StartStation(SheetDialog):
    def __init__(self, view):
        super().__init__(view, view.kind)
        self.resize(440, 156)
        self.view = view
        self.station = QComboBox()
        self.station.setEditable(True)
        self.station.setInsertPolicy(QComboBox.NoInsert)
        self.station.setCompleter(None)
        self.station.addItems([caption(r) for r in view.source.rows])
        self.station.setCurrentIndex(view.cfg.first)
        self.fields.addRow("시작측점 (STA.)", self.station)
        self.notice = QLabel("이 측점부터 끝까지 다시 배치합니다. 전체 수량은 유지됩니다.")
        self.notice.setWordWrap(True)
        self.body.addWidget(self.notice)
        self.station.setFocus()
        self.station.lineEdit().selectAll()

    def accept(self):
        text = self.station.currentText().strip()
        rows = self.view.source.rows
        matches = [i for i,r in enumerate(rows) if caption(r) == text]
        if not matches:
            import re
            match = re.fullmatch(r"(-?)(?:(\d+)\+)?(\d+(?:\.\d+)?)", text)
            if match:
                sign, km, offset = match.groups()
                if not km or float(offset) < 1000:
                    m = (float(km or 0)*1000+float(offset))*(-1 if sign else 1)
                    matches = [i for i,r in enumerate(rows) if abs(r["station_m"]-m) < .00005]
        if len(matches) != 1:
            self.notice.setText("같은 거리의 직전·직후를 목록에서 선택하세요." if matches
                                else "저장판에 있는 측점을 지정하세요.")
            return
        index = matches[0]
        if self.view.kind == "종단면도":
            last = self.view.cfg.last
            if rows[last if last is not None else -1]["station_m"] <= rows[index]["station_m"]:
                self.notice.setText("종단면도는 끝측점 앞에서 시작하세요.")
                return
            self.cfg = replace(self.view.cfg, first=index)
            super().accept()
            return
        single = len(rows)-index <= 2
        self.cfg = replace(self.view.cfg, first=index, last=None, interval=0, selection=None, column_counts=None,
                           columns=len(rows)-index if single else 0, per_column=1 if single else 0)
        super().accept()


class ArrangeSections(QDialog):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.setWindowTitle("임의 횡단면 배치")
        self.resize(630, 500)
        self.setStyleSheet(LIGHT + """
            QListWidget {background:white; color:#12293c; font-size:16px;}
            QListWidget::item {padding:4px;}
            QListWidget::item:selected {background:#145b91;color:white;}
        """)
        self.cfg = view.cfg
        outline = QVBoxLayout(self)
        lists = QHBoxLayout()
        outline.addLayout(lists, 1)
        self.available = QListWidget()
        self.chosen = QListWidget()
        for title, box in (("측점(STA.)", self.available), ("횡단면 배치(&H)", self.chosen)):
            col = QVBoxLayout()
            label = QLabel(title)
            label.setBuddy(box)
            col.addWidget(label)
            col.addWidget(box)
            lists.addLayout(col, 1)
        buttons = QVBoxLayout()
        lists.insertLayout(1, buttons)
        buttons.addStretch()
        for text, fn in (("→ (&A)", self.add), ("← (&D)", self.remove),
                         ("위로", lambda: self.shift(-1)), ("아래로", lambda: self.shift(1)),
                         ("현재 배치", lambda: self.copy_order(False)),
                         ("현재 장", lambda: self.copy_order(True))):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        buttons.addStretch()
        self.notice = QLabel("원하는 측점을 순서대로 두 번 누르세요.")
        outline.addWidget(self.notice)
        bottom = QHBoxLayout()
        outline.addLayout(bottom)
        for title, fn in (("전체 복원", self.reset), ("확인", self.accept), ("취소", self.reject)):
            b = QPushButton(title)
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            bottom.addWidget(b)
        self.available.addItems([caption(r) for r in view.source.rows])
        self.order = list(view.cfg.selection or [])
        self.chosen.addItems([self.available.item(i).text() for i in self.order])
        self.available.setCurrentRow(view.stations.currentData())
        self.available.itemDoubleClicked.connect(self.add)
        self.chosen.itemDoubleClicked.connect(self.remove)

    def copy_order(self, single_page):
        view = self.view
        current = view.stations.currentIndex()
        positions = view.plot.positions
        self.order = [view.stations.itemData(i) for i, pos in enumerate(positions)
                      if not single_page or pos["page"] == positions[current]["page"]]
        self.chosen.clear()
        self.chosen.addItems([self.available.item(i).text() for i in self.order])
        self.chosen.setCurrentRow(self.order.index(view.stations.currentData()))
        self.notice.setText(f"출력할 {len(self.order)}단면을 가져왔습니다. 확인 전에는 반영되지 않습니다.")

    def shift(self, step):
        i = self.chosen.currentRow()
        j = i+step
        if i < 0 or not 0 <= j < len(self.order):
            return
        self.order.insert(j, self.order.pop(i))
        self.chosen.insertItem(j, self.chosen.takeItem(i))
        self.chosen.setCurrentRow(j)
        self.notice.setText(f"배치 순서 {j+1} / {len(self.order)}   ·   전 구간 수량은 유지됩니다.")

    def add(self):
        i = self.available.currentRow()
        if i < 0:
            return
        if i in self.order:
            self.chosen.setCurrentRow(self.order.index(i))
            self.notice.setText("이미 배치에 들어 있습니다.")
            return
        self.order.append(i)
        self.chosen.addItem(self.available.item(i).text())
        self.chosen.setCurrentRow(len(self.order)-1)
        self.notice.setText(f"지정한 {len(self.order)}단면만 도면에 표시합니다.")

    def remove(self):
        i = self.chosen.currentRow()
        if i >= 0:
            self.available.setCurrentRow(self.order.pop(i))
            self.chosen.takeItem(i)
            self.notice.setText(f"배치 {len(self.order)}단면   ·   원래 측점은 유지됩니다.")

    def reset(self):
        self.cfg = replace(self.cfg, selection=None, first=0, last=None, interval=0, column_counts=None)
        super().accept()

    def accept(self):
        if not self.order:
            self.notice.setText("측점을 선택하거나 전체 복원을 눌러 주세요.")
            return
        sizes = self.cfg.column_counts if len(self.order) == len(self.view.plot.positions) else None
        self.cfg = replace(self.cfg, selection=self.order.copy(), first=0, last=None, interval=0, column_counts=sizes)
        super().accept()


class SheetSlot(SheetDialog):
    def __init__(self, parent, numbers, saving):
        super().__init__(parent, "도면배치저장" if saving else "저장된 배치도면 불러오기")
        self.saving = saving
        if not saving:
            self.resize(360, 160)
            self.number = QComboBox()
            self.number.setEditable(True)
            self.number.setInsertPolicy(QComboBox.NoInsert)
            self.number.setCompleter(None)
            self.number.addItems([str(n) for n in numbers])
            self.fields.addRow("도면번호(&N)", self.number)
            self.note = QLabel()
            self.body.addWidget(self.note)
            def validate(text):
                valid = self.number.findText(text) >= 0
                self.ok.setEnabled(valid)
                self.note.setText("현재 설계판의 저장 번호" if valid else "저장된 번호를 선택하세요.")
            self.number.currentTextChanged.connect(validate)
            validate(self.number.currentText())
            self.number.setFocus()
            self.number.lineEdit().selectAll()
            return
        self.resize(410, 350)
        self.number = QSpinBox()
        self.number.setRange(1, 999)
        self.fields.addRow("저장할 번호(&N)\n1 ~ 999", self.number)
        self.body.addWidget(QLabel("이미 저장된 번호   ·   현재 설계판"))
        items = QListWidget()
        items.setStyleSheet("QListWidget {color:#12293c;background:white;font-size:16px;}")
        items.addItems([str(n) for n in numbers])
        self.body.addWidget(items)
        items.setSelectionMode(QListWidget.NoSelection)
        self.number.setValue(next((i for i in range(1, 1000) if i not in numbers), 1))
        self.number.valueChanged.connect(lambda n: self.ok.setEnabled(n not in numbers))
        self.ok.setEnabled(self.number.value() not in numbers)
        self.number.setFocus()
        self.number.selectAll()

    def selected_number(self):
        return self.number.value() if self.saving else int(self.number.currentText())

    def accept(self):
        if self.ok.isEnabled():
            super().accept()


class SheetNumbers(SheetDialog):
    def __init__(self, parent, adding):
        super().__init__(parent)
        self.setMinimumWidth(406)
        self.cfg = parent.cfg
        self.count = parent.plot.positions[-1]["page"]
        self.adding = adding
        if adding:
            self.offset = QSpinBox()
            self.offset.setRange(-999999, 999999)
            self.offset.setValue(self.cfg.number_offset)
            self.fields.addRow("도면번호에 더해주는 값", self.offset)
            if self.cfg.rp_start:
                self.body.addWidget(QLabel("자동출력은 양수 입력 시 그 번호부터 시작합니다."))
            self.offset.setFocus()
            self.offset.selectAll()
        else:
            self.group = QButtonGroup(self)
            self.fields.addRow(QLabel("도면번호 출력"))
            for i, mode in enumerate(NUMBER_MODES):
                choice = QRadioButton(mode+"(&"+"ABC"[i]+")")
                self.group.addButton(choice, i)
                self.fields.addRow(choice)
            self.manual = QLineEdit(self.cfg.manual_numbers)
            self.manual.setStyleSheet("background:white;color:#102a42;font-size:16px;padding:4px")
            self.manual.setPlaceholderText(f"{self.count}장 · 쉼표로 구분")
            self.fields.addRow("수동 번호", self.manual)
            self.manual.setEnabled(False)
            self.group.button(2).toggled.connect(self.manual.setEnabled)
            self.group.button(NUMBER_MODES.index(self.cfg.number_mode)).setChecked(True)
        self.note = QLabel()
        self.note.setWordWrap(True)
        self.note.setObjectName("alert")
        self.body.addWidget(self.note)

    def accept(self):
        if self.adding:
            cfg = replace(self.cfg, number_offset=self.offset.value())
        else:
            cfg = replace(self.cfg, number_mode=NUMBER_MODES[self.group.checkedId()],
                          manual_numbers=self.manual.text().strip())
        try:
            cfg.sheet_numbers(self.count)
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        self.cfg = cfg
        super().accept()


class Drawing(QDialog):
    def __init__(self, parent, source, output, kind, index, cfg, *, start_plan=False):
        super().__init__(parent)
        self.source, self.output, self.kind = source, output, kind
        self.cfg, self.index, self.folder = cfg, index, None
        self.setStyleSheet(LIGHT)
        self.resize(1180, 790)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 8)
        bar = QMenuBar(self)
        bar.setStyleSheet(MENU_STYLE)
        layout.setMenuBar(bar)
        file = bar.addMenu("파일(&F)")
        self.init_plan = file.addAction("단일도로 출력/초기화(&R)", self.initialize_plan)
        self.arrangements = Arrangements(source, output)
        self.store_slot = file.addAction("배치 저장(&S)...", lambda: self.arrange(True))
        self.store_slot.setShortcut("F2")
        self.load_slot = file.addAction("불러오기(&O)...", lambda: self.arrange(False))
        self.load_slot.setShortcut("F3")
        export = file.addMenu("출력(&P)")
        self.number_mode = export.addAction("도면번호 출력선택(&N)...", lambda: self.numbering(False))
        self.number_mode.setShortcut("Shift+F1")
        self.number_offset = export.addAction("도면번호 더하기(&A)...", lambda: self.numbering(True))
        self.number_offset.setShortcut("Shift+F2")
        self.number_rule = export.addSeparator()
        export.addAction("DXF 출력(&D)...", self.save).setShortcut("Alt+D")
        export.addAction("도면 일괄 출력...", lambda: self.save(True))
        file.addAction("토적표 확인", self.table)
        self.reference = file.addAction("RP 출력 참조...", self.import_reference)
        self.reset_reference = file.addAction("RP 참조 해제", self.clear_reference)
        self.preflight = file.addAction("횡단면도 출력 전 점검...", self.layout_review)
        file.addAction("발행 자료 확인...", self.review)
        file.addAction("닫기", self.reject)
        view = bar.addMenu("보기(&V)")
        self.move_station = view.addAction("측점 이동(&M)...", self.move_start)
        self.move_station.setShortcut("F4")
        self.find_sheet = view.addAction("도면번호로 측점 찾기...", lambda: self.table(True))
        self.canvas = Canvas()
        self.canvas.picked.connect(self.pick_cell)
        view.addAction("전체 보기", self.canvas.fit)
        view.addAction("선택 측점 확대", self.locate)
        placement = bar.addMenu("도면배치(&B)")  # Alt+D는 DXF 출력에 사용한다.
        self.basic = placement.addAction("기본자료...", self.change_columns)
        self.basic.setShortcut("F7")
        self.history = []
        self.future = []
        self.add_section = placement.addAction("한 단면 추가(&A)", lambda: self.transfer(1))
        self.add_section.setShortcut("F5")
        self.remove_section = placement.addAction("한 단면 삭제(&D)", lambda: self.transfer(-1))
        self.remove_section.setShortcut("F6")
        self.next_sheet = placement.addAction("다음장 도면 배치(&N)", lambda: self.turn_sheet(1))
        self.next_sheet.setShortcut("Ctrl+PgDown")
        self.previous_sheet = placement.addAction("이전장 도면 배치", lambda: self.turn_sheet(-1))
        self.previous_sheet.setShortcut("Ctrl+PgUp")
        self.prior_layout = None
        self.custom = placement.addAction("임의 횡단면 배치(&R)...", self.pick_sections)
        self.custom.setShortcut("Ctrl+F5")
        self.undo_layout = placement.addAction("배치 실행 취소", lambda: self.restore(False))
        self.undo_layout.setShortcut("Ctrl+Z")
        self.redo_layout = placement.addAction("배치 다시 실행", lambda: self.restore(True))
        self.redo_layout.setShortcut("Ctrl+Y")
        self.cad_mode = bar.addAction("계획평면/캐드 메뉴전환(&C)")
        self.cad_mode.setCheckable(True)
        self.cad_mode.setVisible(False)
        self.cad_mode.toggled.connect(self.note_mode)
        self.canvas.cancelled.connect(lambda: self.cad_mode.setChecked(False))
        self.canvas.moved.connect(self.move_note)
        toolbar = QHBoxLayout()
        self.stations = QComboBox()
        self.stations.setAccessibleName("도면 측점")
        self.stations.activated.connect(self.locate)
        toolbar.addWidget(self.stations)
        toolbar.addStretch()
        self.explore = QPushButton("저장 폴더")
        self.explore.setEnabled(False)
        self.explore.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder))))
        for name, fn in (("측점 확대", self.locate), ("전체 보기", self.canvas.fit), ("기본자료", self.change),
                         ("토적표 확인", self.table), ("발행 확인", self.review),
                         ("DXF 출력  Alt+D", self.save), ("도면 일괄 출력", lambda: self.save(True))):
            b = QPushButton(name)
            b.clicked.connect(fn)
            toolbar.addWidget(b)
        toolbar.addWidget(self.explore)
        back = QPushButton("편집 복귀")
        back.clicked.connect(self.accept)
        toolbar.addWidget(back)
        layout.addLayout(toolbar)
        self.strip = QWidget()
        strip = QHBoxLayout(self.strip)
        strip.setContentsMargins(0, 0, 0, 0)
        self.strip.setStyleSheet("""
            QToolButton {background:white; color:#12334e; padding:5px 8px;
                         border:1px solid #94a7b8; border-radius:3px; font-size:14px;}
            QToolButton:hover {background:#145b91;color:white;}
            QToolButton:disabled {background:#e8edf2;color:#636c77;}
        """)
        self.tools = {}
        for action, label in ((self.basic,"세로줄 수  F7"), (self.add_section,"한 단면 추가  F5"),
                              (self.remove_section,"한 단면 삭제  F6"), (self.undo_layout,"실행 취소"),
                              (self.redo_layout,"다시 실행"), (self.previous_sheet,"이전 장"),
                              (self.next_sheet,"다음 장")):
            button = QToolButton()
            button.setDefaultAction(action)
            action.setIconText(label)
            strip.addWidget(button)
            self.tools[action] = button
        self.guide = QLabel()
        self.pages = QComboBox()
        self.pages.setAccessibleName("쪽과 도면번호로 이동")
        self.pages.setMinimumContentsLength(14)
        self.pages.setMinimumWidth(186)
        self.guide.setWordWrap(True)
        self.pages.activated.connect(self.go_page)
        strip.addWidget(self.pages)
        self.stations.currentIndexChanged.connect(self.sync_page)
        self.guide.setStyleSheet("color:#124f75; font-weight:600;")
        strip.addWidget(self.guide, 1)
        layout.addWidget(self.strip)
        layout.addWidget(self.canvas, 1)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.info)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        if kind == "계획평면도" and start_plan:
            self.setWindowTitle(source.project["name"]+" - 계획평면도")
            self.strip.hide()
            self.info.setText("파일 → 단일도로 출력/초기화    ·    "+source.project["name"])
            self.pending_actions = [a for a in file.actions() if a not in (self.init_plan, file.actions()[-1])]
            self.pending_actions.extend((view.menuAction(), placement.menuAction()))
            for a in self.pending_actions:
                a.setVisible(False)
            self.pending_controls = [toolbar.itemAt(i).widget() for i in range(toolbar.count())
                                     if toolbar.itemAt(i).widget()]
            for widget in self.pending_controls:
                widget.hide()
            return
        self.refresh(cfg)

    def initialize_plan(self):
        if self.kind != "계획평면도":
            return
        for action in getattr(self, "pending_actions", ()):
            action.setVisible(True)
        try:
            self.cad_mode.setChecked(False)
            self.refresh(replace(defaults(self.kind), plan_marks=True),
                         index=self.stations.currentData() if hasattr(self, "plot") else self.index)
        except (ValueError, ArithmeticError, OSError) as exc:
            for action in getattr(self, "pending_actions", ()):
                action.setVisible(False)
            self.info.setText("단일도로 출력 보류    "+str(exc))
            return
        for widget in getattr(self, "pending_controls", ()):
            widget.show()
        self.pending_actions = []
        self.pending_controls = []
        self.canvas.fit_plan()

    def note_mode(self, checked):
        self.canvas.set_note_mode(checked)
        self.cad_mode.setText("계획평면으로 복귀(&C)" if checked else "계획평면/캐드 메뉴전환(&C)")
        self.info.setText("주석 이동    IP 표·문자·인출선을 끌어 놓으세요.    취소 Esc 또는 우클릭    실행 취소 Ctrl+Z"
                          if checked else self.plot_info)

    def move_note(self, key, dx, dy):
        if self.kind != "계획평면도" or key not in self.plot.annotations.values():
            return
        moves = dict(self.cfg.plan_moves or {})
        x, y = moves.get(key, (0, 0))
        moves[key] = [x+dx, y+dy]
        try:
            self.refresh(replace(self.cfg, plan_moves=moves), index=self.stations.currentData())
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText(str(exc))

    def pick_cell(self, i):
        self.canvas.selected = i if i >= 0 else None
        self.canvas.viewport().update()
        self.update_tools()
        if i < 0:
            self.info.setText("선택 해제   ·   배치할 세로줄의 단면을 클릭하세요.")
            return
        self.stations.setCurrentIndex(i)
        self.index = self.stations.currentData()
        self.sheet_status(self.plot.positions[i]["page"])

    def update_tools(self):
        i = self.canvas.selected
        self.guide.setText("단면이나 표를 클릭하세요.")
        for action in (self.add_section, self.remove_section):
            action.setEnabled(i is not None)
            action.setToolTip("먼저 단면을 선택하세요.")
        if i is None:
            return
        p = self.plot.positions[i]
        j = (p["page"]-1)*self.plot.columns+p["column"]-1
        sizes = self.plot.sizes
        end = sum(sizes[:j+1])
        neighbor = "다음 장" if p["column"] == self.plot.columns else "다음 줄"
        hints = []
        for direction, action, key, row, verb in (
                (1, self.add_section, "F5", end, "가져오기"),
                (-1, self.remove_section, "F6", end-1, "보내기")):
            try:
                self.shifted_sizes(j, direction)
            except ValueError as exc:
                action.setToolTip(str(exc))
            else:
                target = self.stations.itemText(row)
                hints.append(f"{key}  {target} {verb}")
                action.setToolTip(f"{neighbor} 맨 아래 {target} → 현재 줄 맨 위" if direction > 0 else
                                  f"{target} → {neighbor} 맨 아래")
        self.guide.setText("\n".join(hints) or "이동 제한 · 사유는 F5/F6")
        self.guide.setToolTip(self.add_section.toolTip()+"\n"+self.remove_section.toolTip())

    def shifted_sizes(self, j, direction):
        """목록 순서는 유지하고 이웃 줄의 경계 한 곳만 옮긴다."""
        sizes = self.plot.sizes.copy()
        cols = self.plot.columns
        edge = (j+1) % cols == 0
        if j+1 == len(sizes):
            if direction > 0 or not edge or sizes[j] == 1:
                raise ValueError("마지막 줄입니다. 이동할 단면이 없습니다.")
            sizes.append(0)
        sizes[j] += direction
        sizes[j+1] -= direction
        if edge and j+2 == len(sizes) and sizes[j+1] == 0:
            sizes.pop()
        if min(sizes) < 1 or max(sizes) > self.plot.capacity:
            raise ValueError(f"한 줄에는 1~{self.plot.capacity}단면을 배치할 수 있습니다.")
        self.cfg.sheet_numbers((len(sizes)+cols-1)//cols)
        return sizes

    def reject(self):
        if self.canvas.drag_note:
            self.canvas.cancel_move()
            return
        if self.cad_mode.isChecked():
            self.cad_mode.setChecked(False)
            return
        if self.canvas.selected is not None:
            self.pick_cell(-1)
            return
        super().reject()

    def transfer(self, direction):
        i = self.canvas.selected
        if i is None:
            self.info.setText("단면을 클릭한 뒤 F5로 다음 줄에서 가져오거나 F6으로 다음 줄에 보냅니다.")
            return
        pos = self.plot.positions[i]
        j = (pos["page"]-1)*self.plot.columns + pos["column"]-1
        boundary = sum(self.plot.sizes[:j+1])
        moved = self.stations.itemText(boundary if direction > 0 else boundary-1)
        anchor = min(i, boundary+direction-1)
        try:
            sizes = self.shifted_sizes(j, direction)
            cfg = replace(self.cfg, columns=self.plot.columns, column_counts=sizes)
            self.refresh(cfg, index=self.stations.itemData(anchor))
            self.show_sheet(pos["page"])
            self.pick_cell(anchor)
            self.info.setText(f"{moved} 이동   ·   "+self.info.text())
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText("배치 보류    "+str(exc))

    def restore(self, redo):
        stack, other = (self.future, self.history) if redo else (self.history, self.future)
        if stack:
            cfg, index, prior = stack[-1]
            now = self.cfg, self.stations.currentData(), self.prior_layout
            self.refresh(cfg, index=index, remember=False)
            self.prior_layout = prior
            other.append(now)
            stack.pop()
            self.update_history()
            if self.kind == "계획평면도":
                return
            self.show_sheet(self.plot.positions[self.stations.currentIndex()]["page"])
            self.pick_cell(self.stations.currentIndex())

    def update_history(self):
        self.undo_layout.setEnabled(bool(self.history))
        self.redo_layout.setEnabled(bool(self.future))

    def turn_sheet(self, step):
        current = self.stations.currentIndex()
        positions = self.plot.positions
        page = positions[current]["page"] + step
        target = next((i for i, pos in enumerate(positions) if pos["page"] == page), None)
        try:
            if page == 0 and self.prior_layout:
                cfg, index = self.prior_layout
                self.refresh(cfg, index=index)
                page = self.plot.positions[self.stations.currentIndex()]["page"]
            elif target is None:
                hint = "마지막 도면입니다." if step > 0 else "첫 도면입니다."
                if self.prior_layout:
                    hint += "   마지막 두 단면만 출력합니다.   Ctrl+PgUp으로 이전 배치 복원"
                self.info.setText(hint)
                return
            elif (step > 0 and self.cfg.column_counts is None and self.cfg.columns == self.cfg.per_column == 1
                  and len(positions)-target == 2 and self.cfg.number_mode == NUMBER_MODES[0]):
                # RP5 1행 1열의 마지막 두 단면은 한 장에 나란히 놓는다.
                # 임의 순서, 간격과 전후 구분은 기존 출력 목록에서 그대로 가져온다.
                order = [self.stations.itemData(i) for i in range(target, len(positions))]
                cfg = replace(self.cfg, first=0, last=None, interval=0, selection=order, columns=2,
                              column_counts=None)
                prior = self.cfg, self.stations.currentData()
                self.refresh(cfg, index=order[0])
                self.prior_layout = prior
                self.info.setText("다음장   ·   마지막 두 단면만 출력합니다.   Ctrl+PgUp으로 이전 배치 복원")
                return
            else:
                self.stations.setCurrentIndex(target)
                self.index = self.stations.currentData()
            self.show_sheet(page)
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText("도면 배치 보류    "+str(exc))

    def sync_page(self, index):
        if self.kind == "횡단면도" and index >= 0:
            self.pages.setCurrentIndex(self.plot.positions[index]["page"]-1)

    def go_page(self, index):
        if 0 <= index < self.pages.count():
            row = self.pages.itemData(index)
            if self.plot.positions[self.stations.currentIndex()]["page"] != index+1:
                self.stations.setCurrentIndex(row)
            self.index = self.stations.currentData()
            self.show_sheet(index+1)

    def show_sheet(self, page):
        self.canvas.selected = None
        self.update_tools()
        self.canvas.paper = QRectF(840*(page-1), -560, 800, 560)
        self.canvas.viewport().update()
        rect = self.canvas.paper.adjusted(-8, -10, 8, 10)
        self.canvas.setSceneRect(rect)
        self.canvas.fitInView(rect, Qt.KeepAspectRatio)
        self.sheet_status(page)

    def sheet_status(self, page):
        number = f"   도면번호 {self.plot.numbers[page-1]}" if self.plot.numbers else ""
        hint = "마지막 두 단면만 출력 · Ctrl+PgUp으로 복원" if self.prior_layout else "전체 보기로 모든 장 확인"
        pos = self.plot.positions[self.stations.currentIndex()]
        self.info.setText(f"{page}/{self.plot.positions[-1]['page']}쪽{number}   ·   {self.stations.currentText()}"
                          f"   {pos['column']}줄 {pos['level']}단   ·   배치 {len(self.plot.positions)}/{len(self.source.rows)}"
                          f"   ·   수평 1/{self.cfg.horizontal}   수직 1/{self.cfg.vertical}   ·   {hint}")

    def pick_sections(self):
        dialog = ArrangeSections(self)
        try:
            if dialog.exec():
                order = dialog.cfg.selection
                self.refresh(dialog.cfg, index=order[0] if order else self.stations.currentData())
                self.canvas.fit()
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText("임의 배치 보류    "+str(exc))
        finally:
            dialog.deleteLater()

    def move_start(self):
        dialog = StartStation(self)
        try:
            if dialog.exec():
                self.refresh(dialog.cfg, index=dialog.cfg.first)
                self.canvas.fit()
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText("측점 이동 보류    "+str(exc))
        finally:
            dialog.deleteLater()

    def numbering(self, adding):
        dialog = SheetNumbers(self, adding)
        try:
            if dialog.exec():
                self.index = self.stations.currentData()
                self.refresh(dialog.cfg)
                self.canvas.fit()
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText("도면번호 보류    "+str(exc))
        finally:
            dialog.deleteLater()

    def arrange(self, saving):
        try:
            numbers = self.arrangements.numbers()
            if not saving and not numbers:
                QMessageBox.information(self, "횡단면도", "저장된 도면이 없습니다.")
                return
            dialog = SheetSlot(self, numbers, saving)
            try:
                if not dialog.exec():
                    return
                number = dialog.selected_number()
            finally:
                dialog.deleteLater()
            if saving:
                self.arrangements.save(number, self.cfg, self.stations.currentData())
            else:
                cfg, index = self.arrangements.read(number)
                self.refresh(cfg, index=index)
                self.show_sheet(self.plot.positions[self.stations.currentIndex()]["page"])
                self.pick_cell(self.stations.currentIndex())
            action = "저장" if saving else "불러오기"
            page = self.plot.positions[self.stations.currentIndex()]["page"]
            code = f"    도면번호 {self.plot.numbers[page-1]}" if self.plot.numbers else ""
            self.info.setText(f"배치 {number}번 {action}   ·   {self.stations.currentText()}   ·   "
                              f"{len(self.plot.positions)}단면   ·   {self.cfg.form}   ·   {page}쪽{code}")
        except (OSError, ValueError, TypeError, KeyError, ArithmeticError) as exc:
            self.info.setText("도면배치 보류    "+str(exc))

    def import_reference(self):
        from .road_check import _read
        from .road_reference import read
        title = ("RP 계획평면도 한 장" if self.kind == "계획평면도" else "RP 횡단면도 전 장")
        names, _ = QFileDialog.getOpenFileNames(self, title+" · 동일 과업의 DXF 사본", "", "DXF (*.dxf)")
        if not names:
            return
        try:
            base = replace(self.cfg, detail_style=None, rp_detail=False)
            style = read(self.source.draw(self.kind, base), [_read(Path(p)) for p in names])
            self.refresh(replace(self.cfg, detail_style=style), index=self.stations.currentData())
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "RP 출력 참조", str(exc))

    def clear_reference(self):
        self.refresh(replace(self.cfg, detail_style=None), index=self.stations.currentData())

    def refresh(self, cfg, *, index=None, remember=True):
        plot = self.source.draw(self.kind, cfg)
        keys = {(r["station"], r.get("face")) for r in plot.positions}
        if index is not None:
            row = self.source.rows[index]
            face = None if self.kind == "종단면도" else row["face"]
            if (row["station_m"], face) not in keys:
                raise ValueError("저장된 측점이 배치에 없습니다.")
            self.index = index
        if not hasattr(self, "plot") or self.kind != self.plot.kind:
            self.history.clear()
            self.future.clear()
        elif remember and self.kind in ("횡단면도", "계획평면도") and self.cfg != cfg:
            self.history.append((self.cfg, self.stations.currentData(), self.prior_layout))
            del self.history[:-50]
            self.future.clear()
        self.update_history()
        self.basic.setText("세로줄 수 변경(&V)..." if self.kind == "횡단면도" else "기본자료...")
        self.init_plan.setVisible(self.kind == "계획평면도")
        self.move_station.setText("시작측점 변경(&S)..." if self.kind == "종단면도" else "측점 이동(&M)...")
        self.move_station.setVisible(self.kind in KINDS[:2])
        self.preflight.setEnabled(self.kind == "횡단면도")
        for action in (self.store_slot, self.load_slot, self.number_mode, self.number_offset, self.number_rule,
                       self.find_sheet, self.custom, self.next_sheet, self.previous_sheet,
                       self.add_section, self.remove_section, self.undo_layout, self.redo_layout):
            action.setVisible(self.kind == "횡단면도")
        plan = self.kind == "계획평면도"
        self.reference.setVisible("cross_detail" in self.source.project and (plan or self.kind == "횡단면도"))
        self.reference.setText("RP 측구 분할 읽기..." if plan else "RP 사면 도면층 읽기...")
        self.reset_reference.setVisible(cfg.detail_style is not None)
        self.cad_mode.setVisible(plan)
        self.undo_layout.setVisible(plan or self.kind == "횡단면도")
        self.redo_layout.setVisible(plan or self.kind == "횡단면도")
        self.setWindowTitle(self.kind+"   |   "+self.source.project["name"]+"   /   "+self.source.revision)
        if (self.kind != "횡단면도" or self.cfg.selection != cfg.selection
                or self.cfg.first != cfg.first or self.cfg.last != cfg.last):
            self.prior_layout = None
        self.cfg = cfg
        self.plot = plot
        center = self.canvas.mapToScene(self.canvas.viewport().rect().center())
        transform = self.canvas.transform()
        self.canvas.show_plot(plot)
        if self.canvas.edit_notes:
            self.canvas.setTransform(transform)
            self.canvas.centerOn(center)
        elif plan:
            self.canvas.fit_plan()
        self.strip.setVisible(self.kind == "횡단면도")
        self.update_tools()
        self.pages.clear()
        if self.kind == "횡단면도":
            start = 0
            for j in range(0, len(plot.sizes), plot.columns):
                page = j//plot.columns
                count = sum(plot.sizes[j:j+plot.columns])
                label = f"{page+1}쪽" + (f" · {plot.numbers[page]}번" if plot.numbers else "")
                self.pages.addItem(f"{label} · {count}단면", start)
                names = [r["label"] for r in plot.positions[start:start+count]]
                self.pages.setItemData(page, " · ".join(names), Qt.ToolTipRole)
                start += count
        self.stations.clear()
        for i in cfg.selection or range(len(self.source.rows)):
            row = self.source.rows[i]
            if (row["station_m"], row["face"]) in keys or (row["station_m"], None) in keys:
                self.stations.addItem(caption(row), i)
        self.stations.setCurrentIndex(max(0, self.stations.findData(self.index)))
        self.index = self.stations.currentData()
        self.folder = None
        self.explore.setEnabled(False)
        scale = (f"유효범위 800 x 560 mm     수평 SCALE {cfg.horizontal}     수직 SCALE {cfg.vertical}"
                 if self.kind in KINDS[:2] else "동·북 실좌표 (m)")
        if self.kind == "횡단면도":
            scale += f"    {plot.positions[-1]['page']}장    도면번호 {cfg.number_mode} ({cfg.number_offset:+d})"
            if cfg.selection:
                scale += "    임의 배치"
            if any("left_gap_mm" in p for p in plot.positions):
                scale += "    좌측 표시 간격 0.5 mm"
        elif self.kind == "종단면도":
            start, end = self.stations.itemText(0), self.stations.itemText(self.stations.count()-1)
            self.setWindowTitle(f"종단면도  [구간(STA.) {start} - {end}]   |   {self.source.project['name']}")
            scale += f'   첫 장 Pole 최저점 {plot.positions[0]["pole"]:.2f} m   ·   시작측점 변경 F4'
        if plot.layout == 15:
            scale += "   삽입 m"
        if plot.native_detail:
            scale += "   측구 간소화 검토" if plan else "   RP 장별 사면층 · 절성토 판정 별도"
        if cfg.detail_style is not None:
            scale += "   RP 측구 분할" if plan else "   RP 도면층 · 절성토 판정 별도"
        self.plot_info = f"{scale}     {len(plot.positions)}측점    "+(plot.issues[0] if plot.issues else self.source.warning)
        self.info.setText(self.plot_info)
        if self.canvas.edit_notes:
            self.note_mode(True)

    def showEvent(self, event):
        super().showEvent(event)
        if self.kind == "횡단면도":
            self.show_sheet(self.plot.positions[self.stations.currentIndex()]["page"])
        elif self.kind == "계획평면도" and hasattr(self, "plot"):
            self.canvas.fit_plan()
        else:
            self.canvas.fit()

    def locate(self):
        self.index = self.stations.currentData()
        row = self.source.rows[self.index]
        pos = next(r for r in self.plot.positions if r["station"] == row["station_m"]
                   and r.get("face", row["face"]) == row["face"])
        if self.kind == "횡단면도":
            self.canvas.selected = None
            self.update_tools()
            self.canvas.paper = QRectF(840*(pos["page"]-1), -560, 800, 560)
            self.canvas.setSceneRect(self.canvas.paper.adjusted(-8, -10, 8, 10))
            self.sheet_status(pos["page"])
            width = self.plot.pick_widths[self.stations.currentIndex()]
            rect = QRectF(pos["center_x"]-width/2, -pos["ground_y"]-28, width, 134)
        elif self.kind == "종단면도":
            rect = QRectF(pos["x"]-70, -pos["y"]-40, 140, pos["y"]+40)
        else:
            rect = QRectF(pos["x"]-20, -pos["y"]-14, 40, 28)
        self.canvas.fitInView(rect, Qt.KeepAspectRatio)

    def change_columns(self):
        if self.kind != "횡단면도":
            return self.change()
        dialog = ColumnDialog(self)
        try:
            if dialog.exec():
                self.refresh(dialog.cfg, index=self.stations.currentData())
                self.show_sheet(self.plot.positions[self.stations.currentIndex()]["page"])
        finally:
            dialog.deleteLater()

    def change(self):
        dialog = Basic(self, self.source, self.kind, self.stations.currentData(), self.cfg)
        try:
            if dialog.exec():
                self.index = self.stations.currentData()
                self.refresh(dialog.cfg)
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText(str(exc))
        finally:
            dialog.deleteLater()

    def table(self, search=False):
        dialog = CheckTable(self)
        if search:
            dialog.query.setFocus()
        try:
            if dialog.exec():
                self.locate()
        finally:
            dialog.deleteLater()

    def review(self):
        dialog = Review(self)
        try:
            if dialog.exec():
                self.kind = dialog.kind
                self.index = dialog.combo.currentData()
                self.refresh(dialog.cfg)
                self.folder = dialog.result.folder
                self.explore.setEnabled(True)
                self.locate()
        finally:
            dialog.deleteLater()

    def layout_review(self, checked=False, *, cfg=None):
        plot = self.plot if cfg is None else self.source.draw("횡단면도", cfg)
        if cfg is not None and not any(r["notes"] for r in plot.layout_checks):
            return True
        dialog = LayoutReview(self, plot, cfg is not None)
        try:
            answer = dialog.exec()
            if answer == 2:
                i = dialog.table.currentRow()
                if i < 0 or dialog.table.isRowHidden(i):
                    return False
                target = plot.positions[i]
                current = next((j for j,p in enumerate(self.plot.positions)
                                if self.kind == "횡단면도" and p["station"] == target["station"]
                                and p["face"] == target["face"]), None)
                if current is None:
                    self.kind = "횡단면도"
                    self.refresh(cfg)
                    current = i
                self.stations.setCurrentIndex(current)
                self.locate()
            return answer == QDialog.Accepted
        finally:
            dialog.deleteLater()

    def save(self, batch=False):
        settings = {k: defaults(k) for k in KINDS} if batch else {}
        settings[self.kind] = self.cfg
        dialog = OutputName(self, batch)
        form = None
        try:
            if not dialog.exec():
                return
            if "횡단면도" in settings:
                cfg = settings["횡단면도"]
                if dialog.only.isChecked():
                    settings["횡단면도"] = self.source.single_sheet(cfg, self.plot, self.pages.currentIndex()+1)
                else:
                    form = OutputForm(self, cfg.form)
                    if not form.exec():
                        return
                    settings["횡단면도"] = replace(cfg, form=FORMS[form.group.checkedId()])
                if not self.layout_review(cfg=settings["횡단면도"]):
                    return
            folder, report = self.source.publish(dialog.folder, settings, name=dialog.filename,
                                                 include_table=dialog.table.isChecked())
            from .road_navigation import remember_publication
            remember_publication(self.source, folder)
            self.folder = folder
            self.output = dialog.folder
            self.explore.setEnabled(True)
            extra = len(report.get("table", {}).get("files", {}))
            printed = " · "+settings["횡단면도"].form if "횡단면도" in settings else ""
            if dialog.only.isChecked():
                printed += " · "+self.pages.currentText()+"만"
            self.info.setText(f'DXF {len(settings)}개{printed} · 표 {extra}개 저장   {folder}')
        except (ValueError, ArithmeticError, OSError) as exc:
            self.info.setText("출력 보류    "+str(exc))
        finally:
            if form is not None:
                form.deleteLater()
            dialog.deleteLater()


def show_drawing(editor, kind):
    """작도 중에는 저장판을 바꾸지 않고 명시적인 편집 복귀 때만 행을 옮긴다."""
    if hasattr(editor, "_commit_focus"):
        editor._commit_focus()
    if hasattr(editor, "ready"):
        if not editor.ready() or not editor.table.currentIndex().isValid():
            return
    elif not editor.book.isEnabled():
        return
    try:
        if hasattr(editor, "verify_source"):
            editor.verify_source()
        path = getattr(editor, "source_file", editor.saved_folder/"history.json")
        output = editor.saved_folder.parent
        outside(output, editor.saved_folder)
        source = Source(path, editor.saved_digest, editor.saved_report["revision"])
        cfg = defaults(kind)
        if kind != "계획평면도":
            dialog = Basic(editor, source, kind, editor.index, cfg)
            try:
                if not dialog.exec():
                    return
                cfg = dialog.cfg
            finally:
                dialog.deleteLater()
        window = Drawing(editor, source, output, kind, editor.index, cfg, start_plan=kind == "계획평면도")
        try:
            if window.exec():
                index = window.stations.currentData()
                if hasattr(editor, "adjusting"):
                    if editor.adjusting():
                        editor.panel.jump(index)
                    else:
                        editor.search(editor.find.text(), index)
                else:
                    editor.select(index)
        finally:
            window.deleteLater()
    except (ValueError, OSError, KeyError, TypeError, ArithmeticError) as exc:
        QMessageBox.warning(editor, kind+" 작성 보류", str(exc))
