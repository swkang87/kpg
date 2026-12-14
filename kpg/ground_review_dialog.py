"""편집기 측선에서 지면 출처와 현황도·독립 횡단을 함께 확인한다."""
from itertools import pairwise
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (QDialog, QFileDialog, QHBoxLayout, QInputDialog, QMessageBox,
                               QVBoxLayout, QWidget)

from . import ground_review as review
from .desktop_widgets import button, label
from .design_start import read_surface

COLORS = {"관측 격자 기반": "#5adcca", "보간 칸 영향": "#ffac57", "보완 실측 영향": "#eb96d8",
          "절점 편집": "#ccadfd", "관측 미확인": "#aec7d0", "혼합 경계": "#ffac57",
          "현황 DXF": "#86afff", "토공선": "#ffe080", "실측 횡단": "#ffffff", "계산 지반": "#f196a6",
          "측선 위 절점": "#a6d5e8", "보완점": "#eb96d8"}


def number(x):
    return "—" if x is None else f"{x:,.3f}"


class GroundChart(QWidget):
    data = None

    def paintEvent(self, event):
        if self.data is None:
            return
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.fillRect(self.rect(), QColor("#12212b"))
            parts = self.data["tin"]+self.data["dxf"]
            parts += [(a, b, "토공선") for a, b in pairwise(self.row["design"])]
            if self.row.get("feature_ids"):
                parts += [(a, b, "계산 지반") for a, b in pairwise(self.row["ground"])]
            points = [(r["offset_m"], r["survey_m"]) for r in self.data["samples"]]
            lo, hi = self.row["design"][0][0], self.row["design"][-1][0]
            zz = [pt[1] for a, b, _ in parts for pt in (a, b)]+[z for _, z in points]
            low, high = min(zz)-.05, max(zz)+.05
            w, h = self.width()-122, self.height()-125

            def xy(x, z):
                return QPointF(94+w*(x-lo)/(hi-lo), 60+h*(high-z)/(high-low))

            p.setPen(QColor("#abbfce"))
            for i in range(6):
                z = low+(high-low)*i/5
                p.setPen(QColor("#304554"))
                p.drawLine(xy(lo, z), xy(hi, z))
                p.setPen(QColor("#abbfce"))
                p.drawText(QPointF(10, xy(lo, z).y()+4), number(z))
            for i in range(7):
                x = lo+(hi-lo)*i/6
                p.drawText(xy(x, low)+QPointF(-18, 40), f"{x:.2f}")
            p.drawText(QPointF(10, 28), "표고 m")
            p.drawText(QPointF(10, self.height()-25), "횡거리 m")
            p.setPen(QPen(QColor("#7692a2"), 1, Qt.DashLine))
            p.drawLine(xy(0, low), xy(0, high))
            p.fillRect(QRectF(94, h+70, w, 6), QColor("#d25855"))
            kinds = set()
            for a, b, kind in parts:
                kinds.add(kind)
                color = QColor(COLORS[kind])
                p.setPen(QPen(color, 2.4, Qt.DashLine if kind == "현황 DXF" else Qt.SolidLine))
                p.drawLine(xy(*a), xy(*b))
                if kind not in ("현황 DXF", "토공선", "계산 지반"):
                    p.fillRect(QRectF(xy(*a).x(), h+70, (b[0]-a[0])*w/(hi-lo), 6), color)
            for x, z, kind in self.data["nodes"]:
                kinds.add(kind)
                p.setBrush(QColor(COLORS[kind]))
                p.setPen(QPen(QColor("#152434"), 1))
                p.drawEllipse(xy(x, z), 4., 4.)
            if points:
                kinds.add("실측 횡단")
                p.setPen(QPen(QColor("#14222b"), 1.5))
                p.setBrush(QColor("white"))
                for point in points:
                    p.drawEllipse(xy(*point), 5., 5.)
            x, y = 94, 23
            for kind in COLORS:
                if kind in kinds:
                    width = p.fontMetrics().horizontalAdvance(kind)+40
                    if x+width > self.width():
                        x, y = 94, y+21
                    p.setPen(QColor(COLORS[kind]))
                    p.drawText(QPointF(x, y), "●  "+kind)
                    x += width


class GroundDialog(QDialog):
    job = ref = None
    points = ()

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.setWindowTitle("지반선 확인   |   KPG")
        self.resize(1040, 650)
        self.rows = editor.model.rows
        self.index = editor.index
        self.engine = review.GroundReview(editor.doc.terrain)
        info = editor.record["terrain_review"]
        project = editor.state.project
        layout = QVBoxLayout(self)
        nav = QHBoxLayout()
        layout.addLayout(nav)
        self.station = label("", "title")
        nav.addWidget(self.station)
        self.prev = button("이전", "chevron-left", lambda: self.move(-1))
        self.next = button("다음", "chevron-right", lambda: self.move(1))
        nav.addWidget(self.prev)
        nav.addWidget(self.next)
        nav.addStretch()
        nav.addWidget(button("현황 지형선 대조", "vector-line", self.compare))
        nav.addWidget(button("실측 횡단 CSV", "folder-outline", self.survey))
        self.csv = button("대조표 저장", "download", self.save)
        nav.addWidget(self.csv)
        layout.addWidget(label(f'{info["source"]}    /    {project["horizontal_crs"]}    /    '
                               f'{project["vertical_datum"]}    /    m     ·     삼각망 절단선과 지면 출처   '
                               '빨간 띠는 결측', "muted"))
        self.source = label("현황도·실측 대조는 검토용입니다. 설계 지형과 토적표는 유지됩니다.", "muted")
        layout.addWidget(self.source)
        self.chart = GroundChart()
        self.chart.setMinimumSize(690, 240)
        layout.addWidget(self.chart, 1)
        self.widths, self.amounts, self.stats = label(), label(), label()
        for w in (self.widths, self.amounts, self.stats):
            w.setWordWrap(True)
            layout.addWidget(w)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.note = label("지면점이 드문 곳은 원자료와 보완측량으로 확인하세요.", "muted")
        footer.addWidget(self.note, 1)
        footer.addWidget(button("이 단면으로 돌아가기", "arrow-right", self.accept, "primary"))
        self.move(0)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_PageUp, Qt.Key_PageDown):
            self.move(1 if event.key() == Qt.Key_PageDown else -1)
        else:
            super().keyPressEvent(event)

    def move(self, step):
        i = self.index+step
        if not 0 <= i < len(self.rows):
            return
        row = self.rows[i]
        try:
            data = self.engine.inspect(row, i, self.ref, self.points)
        except ValueError as exc:
            QMessageBox.warning(self, "지반선 확인", str(exc))
            return
        self.index = i
        self.prev.setEnabled(i > 0)
        self.next.setEnabled(i+1 < len(self.rows))
        self.csv.setEnabled(bool(data["samples"]))
        face = {"before": "직전", "after": "직후"}.get(row["face"], "")
        self.station.setText(f'{row["station_m"]:g} m  {face}   ·   {i+1} / {len(self.rows)}')
        self.chart.row, self.chart.data = row, data
        self.chart.update()
        gap = f'결측 폭    삼각망 {number(data["tin_gap_m"])} m'
        if self.ref:
            gap += f'    /    현황 {number(data["dxf_gap_m"])} m    ·    공통 폭 {number(data["common_m"])} m'
        if data["gaps"]:
            a, b = data["gaps"][0]
            gap += f'    ·    지형 보완 {a:+.3f} ~ {b:+.3f} m 등 {len(data["gaps"])}곳'
        self.widths.setText(gap+("    ·    앞 구간 미산정 · 지형 보완 필요" if data["blocked"] else
                                 "    ·    "+row["issue"] if row["issue"] else ""))
        amounts = []
        for name, r in (("삼각망", row), ("현황", data["other"])):
            if r:
                amounts.append(f'{name}   절토 {number(r["cut_m3"])}   성토 {number(r["fill_m3"])}')
        self.amounts.setText("직전 측선부터 (㎥)     "+"     /     ".join(amounts))
        text = [f'{g["surface"]} {g["count"]}점   {number(g["tin_mae_m"])} / {number(g["dxf_mae_m"])}'
                for g in data["stats"]]
        self.stats.setText(f'실측 {len(data["samples"])}점    '+("공통점 평균 절대오차 (m)   삼각망 / 현황     "+"    ·    ".join(text)
                           if text else "두 지면과 실측이 모두 있는 점에서 오차를 비교합니다."))

    def confirmed(self):
        return QMessageBox.question(self, "대조 조건 확인", "같은 시기·좌표계·표고 기준의 미터 자료이며, "
                                    "실측 대조점은 지형 생성·보완에 쓰지 않았습니까?",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes

    def compare(self):
        from .desktop import Job
        doc = self.editor.doc
        path = getattr(doc, "background", None) or doc.files.get("alignment")
        if not path or path.suffix.lower() != ".dxf" or QMessageBox.question(
                self, "현황도", "설계에 사용한 현황도를 그대로 대조하시겠습니까?\n"+path.name) != QMessageBox.Yes:
            chosen = QFileDialog.getOpenFileName(self, "지형선 현황도", "", "DXF (*.dxf)")[0]
            if not chosen:
                return
            path = Path(chosen)
        try:
            source = read_surface(path)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, "현황도", str(exc))
            return
        layer, ok = QInputDialog.getItem(self, "현황도", "지형선 레이어", list(source.layers), 0, False)
        if not ok:
            return
        gap, ok = QInputDialog.getDouble(self, "현황도", "지형선 교점 최대 간격 (m)", 0., 0., 1e6, 3)
        if ok and not gap:
            QMessageBox.warning(self, "간격 확인", "지형선 최대 간격을 양수로 입력하세요.")
            return
        if not ok or not self.confirmed():
            return
        state = self.editor.state
        self.pending = f"현황   {path.name}   /   {layer}   /   교점 최대 간격 {gap:g} m"
        self.note.setText("같은 측선과 계획으로 재계산 중…")
        self.setEnabled(False)
        self.job = Job(lambda job: review.reference(doc, state, path, layer, gap), self)
        self.job.finished.connect(self._finish)
        self.job.start()

    def _finish(self):
        job, self.job = self.job, None
        job.deleteLater()
        self.setEnabled(True)
        self.note.setText("대조 중 · 원본과 지형 사용 이력은 별도 확인하세요.")
        if job.error:
            QMessageBox.warning(self, "현황도 대조 실패", str(job.error))
            return
        self.ref = job.result
        self.source.setText(self.pending)
        self.move(0)

    def survey(self):
        path = QFileDialog.getOpenFileName(self, "독립 횡단 실측점", "", "CSV (*.csv)")[0]
        if path and self.confirmed():
            try:
                self.points, excluded = review.independent(Path(path), self.editor.doc.terrain.mesh)
                self.note.setText(f"{Path(path).name}   ·   {len(self.points)}점 중 현재 측선만 표시   ·   제외 {excluded}점")
                self.move(0)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "실측 횡단", str(exc))

    def save(self):
        path = QFileDialog.getSaveFileName(self, "선택 측선의 대조표", "지반선 대조.csv", "CSV (*.csv)")[0]
        if path:
            try:
                if Path(path).exists():
                    raise ValueError("원자료 보존을 위해 새 파일명을 지정하세요.")
                review.export(Path(path), self.rows[self.index], self.chart.data)
                self.note.setText("선택 측선 대조표 저장 완료    "+Path(path).name)
            except (ValueError, OSError) as exc:
                QMessageBox.warning(self, "지반선 대조", str(exc))

    def done(self, result):
        if not self.job:
            super().done(result)
