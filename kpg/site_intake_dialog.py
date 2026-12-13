"""원표 대응 설정을 화면에서 편집하고 차이 행과 구간 양끝 단면을 찾는다."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QDialog, QFileDialog, QGridLayout, QHBoxLayout, QHeaderView, QLineEdit,
                               QTableWidget, QTableWidgetItem, QTabWidget, QScrollArea, QVBoxLayout, QWidget)

from .desktop_widgets import label, button
from .site_intake import REQUIRED, run
from .trial_view import Profile, _table

COLUMNS = dict(line="블록", item="공종", sheet="시트", first="시작 행", last="끝 행", station="측점",
               face="전후", area="면적", length="거리", volume="수량", reverse="방향")
PROOF = dict(cell="시트!셀", value="하류 반영값", reviewer="검토자", reason="제출 근거 위치")
PATHS = dict(ledger="원표", recalculated="재계산 XLSX", result="설계 결과 site.json", conversion="XLS 승인 변환 폴더",
             **REQUIRED, submitted="제출·내역 근거")


def _editor(layout, columns, heading):
    table = QTableWidget(0, len(columns))
    table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    table.setHorizontalHeaderLabels(list(columns.values()))
    table.setMinimumHeight(116)
    bar = QHBoxLayout()
    bar.addWidget(label(heading, "title"))
    bar.addStretch()
    bar.addWidget(button("행 추가", "plus", lambda: table.insertRow(table.rowCount())))
    bar.addWidget(button("선택 행 삭제", None, lambda: table.removeRow(table.currentRow())))
    layout.addLayout(bar)
    layout.addWidget(table)
    return table


def _fill(table, columns, rows):
    table.setRowCount(0)
    for i, row in enumerate(rows):
        table.insertRow(i)
        for j, k in enumerate(columns):
            value = row.get(k, "")
            if k == "reverse":
                value = "역방향" if value else "정방향"
            if k == "item":
                value = {"cut": "절토", "fill": "성토"}.get(value, value)
            table.setItem(i, j, QTableWidgetItem(str(value)))


def _rows(table, columns):
    for i in range(table.rowCount()):
        row = {key: cell.text().strip() for j, key in enumerate(columns)
               if (cell := table.item(i, j)) and cell.text().strip()}
        if row:
            yield row


def _row_key(r):
    return r["alignment_id"], r["station_m"], r["face"], r["item"]


def matching_rows(rows):
    """동일 블록, 측점, 전후, 공종이 하나로 정해질 때만 후보를 표시한다."""
    found = {}
    for row in rows:
        key = _row_key(row)
        found[key] = None if key in found else (row["source_cell"], row["volume_m3"])
    return found


class SiteIntakeDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = None
        self.synthetic = False
        self.setWindowTitle("KPG   |   단지 원표 재현")
        self.resize(1170, 790)
        self.setStyleSheet("""
            QLineEdit {background:#11212a; color:#e5f1f4; border:1px solid #40586a; border-radius:3px; padding:5px;}
            QLineEdit:focus {border:1px solid #60ceba;}
            QTabWidget::pane {background:#192630; border:1px solid #334654;}
            QTabBar::tab {padding:9px 21px; color:#bed0dc; background:#263744;}
            QTabBar::tab:selected {background:#134c50; color:#81f2da; border-top:2px solid #5de2c5;}
            QTableView {background:#17252f; alternate-background-color:#1d2c38; color:#f1f7fa;
              border:1px solid #374d5c; gridline-color:#344956; selection-background-color:#175953;}
            QHeaderView::section {background:#2c414f; color:#cbe2ec; border:0; padding:6px;}
            QTableView::item {padding:0 6px;}
            QTableView::item:selected {background:#175953; color:white;}
            """)
        outer = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(label("단지 원표 재현", "hero"))
        self.badge = label("블록별 기입 근거와 KPG 계산량 대조", "accent")
        top.addWidget(self.badge)
        top.addStretch()
        self.example = button("합성 단지 열기", "table", lambda: self.start(True))
        top.addWidget(self.example)
        outer.addLayout(top)
        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        setup, page = QWidget(), QWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(setup)
        scroll.setStyleSheet("QScrollArea {border:0; background:#192630;}")
        setup.setStyleSheet("QWidget#entry {background:#192630;}")
        setup.setObjectName("entry")
        self.tabs.addTab(scroll, "01   입력과 열 지정")
        self.tabs.addTab(page, "02   원표 · 구간 · 횡단")
        self.tabs.setTabEnabled(1, False)
        layout = QVBoxLayout(setup)
        layout.setSpacing(5)
        fields = QGridLayout()
        self.edits = {}
        for i, (key, title) in enumerate({**PATHS, "revision": "원표 판", "drawing_revision": "원도 판"}.items()):
            row, col = i//2, i%2*3
            fields.addWidget(label(title), row, col)
            self.edits[key] = edit = QLineEdit()
            fields.addWidget(edit, row, col+1)
            if key in PATHS:
                fields.addWidget(button("찾기", None, lambda _, k=key: self.choose(k)), row, col+2)
        self.edits["correspondence"] = QLineEdit()
        self.edits["correspondence"].setPlaceholderText("원도와 원표 판이 다를 때 대응 근거를 기록하세요.")
        fields.addWidget(label("판 대응 근거"), 6, 0)
        fields.addWidget(self.edits["correspondence"], 6, 1, 1, 5)
        self.edits["limits"] = QLineEdit()
        self.edits["limits"].setPlaceholderText("측선 끝점 m, 방향각 도, 표고 m, 단차 m, 면적 ㎡ 순서로 쉼표 구분. 공란은 미검토")
        fields.addWidget(label("횡단 허용값"), 7, 0)
        fields.addWidget(self.edits["limits"], 7, 1, 1, 5)
        layout.addLayout(fields)
        self.blocks = _editor(layout, COLUMNS, "시트와 열 지정   ·   절토 / 성토, 열 문자 A, B, …, 전후 구분이 없으면 공란")
        _fill(self.blocks, COLUMNS, [dict(line="블록1", item="절토", sheet="Sheet1", first=2, last=3,
                                              station="A", area="B", length="C", volume="D")])
        self.proof = _editor(layout, PROOF, "저장값이 다르면 제출 근거 파일과 해당 셀의 반영값을 함께 지정하세요.")
        body = QVBoxLayout(page)
        self.summary = label("", "reading")
        controls = QHBoxLayout()
        controls.addWidget(self.summary, 1)
        self.prior_button = button("이전 판 비교", "folder-outline", self.prior_folder)
        self.big_volume = button("최대 물량차", None, lambda: self.jump("delta_m3"))
        self.big_height = button("최대 표고차", None, lambda: self.jump("dz"))
        for item in (self.prior_button, self.big_volume, self.big_height):
            controls.addWidget(item)
        body.addLayout(controls)
        self.prior_text = label("", "accent")
        self.prior_text.setWordWrap(True)
        body.addWidget(self.prior_text)
        self.table = _table(self, 5)
        body.addWidget(self.table, 2)
        self.detail = label("", "title")
        self.detail.setWordWrap(True)
        self.detail.setTextInteractionFlags(Qt.TextSelectableByMouse)
        body.addWidget(self.detail)
        self.formula = label("", "muted")
        self.formula.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.formula.setWordWrap(True)
        body.addWidget(self.formula)
        graphs = QHBoxLayout()
        self.panels = []
        for title in ("구간 시점", "구간 종점"):
            column = QVBoxLayout()
            caption = label(title, "accent")
            profile = Profile()
            column.addWidget(caption)
            column.addWidget(profile)
            graphs.addLayout(column)
            self.panels.append((title, caption, profile))
        body.addLayout(graphs, 2)
        self.table.selectionModel().currentRowChanged.connect(self.select)
        self.status = label("원표와 설계 결과를 선택하거나 합성 단지로 시작하세요.")
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        outer.addWidget(self.status)
        bar = QHBoxLayout()
        bar.addWidget(label("저장 위치"))
        self.edits["output"] = QLineEdit()
        bar.addWidget(self.edits["output"])
        bar.addWidget(button("찾기", None, lambda: self.choose("output")))
        self.execute = button("원표 대조", "play", lambda: self.start(False), "primary")
        bar.addWidget(self.execute)
        self.show_folder = button("결과 폴더", "folder-open", self.open_folder)
        self.show_folder.setEnabled(False)
        bar.addWidget(self.show_folder)
        bar.addWidget(button("닫기", None, self.reject))
        outer.addLayout(bar)

    def choose(self, key):
        if key in ("output", "conversion"):
            path = QFileDialog.getExistingDirectory(self, "폴더 선택")
        else:
            path = QFileDialog.getOpenFileName(self, PATHS[key])[0]
        if path:
            self.edits[key].setText(path)

    def spec(self):
        values = {k: e.text().strip() for k, e in self.edits.items() if k != "output" and e.text().strip()}
        proof = {k: values.pop(k) for k in (*REQUIRED, "submitted") if k in values}
        if limits := values.pop("limits", None):
            values["section_limits"] = dict(zip("endpoint_m direction_deg height_m step_m area_m2".split(),
                                                 map(float, limits.split(",")), strict=True))
        blocks, decisions = [], {}
        for r in _rows(self.blocks, COLUMNS):
            if r.get("reverse", "정방향") not in ("정방향", "역방향"):
                raise ValueError("방향에 정방향 또는 역방향을 입력하세요")
            r["item"] = {"절토": "cut", "성토": "fill"}.get(r["item"], r["item"])
            r.update(reverse=r.get("reverse") == "역방향", first=int(r["first"]), last=int(r["last"]))
            blocks.append(r)
        for row in _rows(self.proof, PROOF):
            key = row.pop("cell")
            if key in decisions:
                raise ValueError("같은 셀의 결정이 두 개입니다")
            row["value"] = float(row["value"])
            decisions[key] = row
        return dict(values, blocks=blocks, decisions=decisions, evidence=proof, synthetic=self.synthetic)

    def start(self, sample):
        from .desktop import Job
        from .site_example import make
        if self.job:
            return
        if not self.edits["output"].text().strip():
            self.choose("output")
            if not self.edits["output"].text().strip():
                return
        output = Path(self.edits["output"].text().strip())
        try:
            spec = None if sample else self.spec()
        except (KeyError, ValueError) as exc:
            self.status.setText("열과 행·제출값을 확인하세요. "+str(exc))
            return

        def execute(job):
            if sample:
                root, config = make(output)
                return run(config, root, root)
            return run(spec, output)

        self.tabs.setEnabled(False)
        self.tabs.setTabEnabled(1, False)
        for b in (self.example, self.execute, self.show_folder):
            b.setEnabled(False)
        self.status.setText("원표 셀과 설계 단면을 대조하고 있습니다.")
        self.job = Job(execute, self)
        self.job.finished.connect(self.done_job)
        self.job.start()

    def done_job(self):
        job, self.job = self.job, None
        self.tabs.setEnabled(True)
        self.execute.setEnabled(True)
        self.example.setEnabled(True)
        try:
            if job.error:
                raise job.error
            self.folder, report = job.result
            self.show_folder.setEnabled(True)
            if report["spec"].get("synthetic") and report["spec"]["ledger"] == "saved.xlsx":
                self.synthetic = True
                spec = report["spec"]
                for k, edit in self.edits.items():
                    if k in PATHS:
                        edit.setText(report["files"].get(k, {}).get("path", ""))
                    elif k == "limits":
                        edit.setText(", ".join(map(str, spec["section_limits"].values())))
                    elif k != "output":
                        edit.setText(spec.get(k, ""))
                _fill(self.blocks, COLUMNS, spec["blocks"])
                _fill(self.proof, PROOF, [])
            self.load(report)
        except Exception as exc:
            self.status.setText("검토 보류   /   "+str(exc))
        job.deleteLater()

    def prior_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "이전 원표 검토 결과 폴더")
        if not folder:
            return
        try:
            from .evidence import read_record
            data = read_record(Path(folder)/"intake.json", 192*1024**2)
            if data["format"] != "KPG-site-intake/1":
                raise ValueError("단지 원표 검토 폴더를 선택하세요.")
            self.previous = matching_rows(data["rows"])
            self.select(self.table.currentIndex())
        except (OSError, TypeError, KeyError, ValueError) as exc:
            self.previous = None
            self.prior_text.setText("이전 판을 확인하세요. "+str(exc))

    def jump(self, key):
        items = [(abs(r[key]), i) for i, r in enumerate(self.table.model().rows) if r.get(key) is not None]
        if items:
            _, i = max(items, key=lambda pair: pair[0])
            self.table.selectRow(i)
            self.table.scrollTo(self.table.model().index(i, 0))

    def load(self, report):
        self.previous = None
        self.prior_text.clear()
        self.sections = {(s["line"], s["station_m"], s["face"]): s for s in report["sections"]}
        rows = []
        for r in report["rows"]:
            section = self.sections.get(_row_key(r)[:3], {})
            peak = max((section[k]["max_abs_dz_m"] for k in ("ground", "design", "stripped")
                        if "max_abs_dz_m" in section.get(k, {})), default=None)
            rows.append(dict(r, dz=peak, saved=r["fields"]["volume"]["saved"],
                             recalculated=r["fields"]["volume"]["recalculated"],
                             work={"cut": "절토", "fill": "성토"}[r["item"]], issue=" / ".join(r["holds"])))
        held = [i for i, r in enumerate(rows) if r["issue"]]
        self.big_volume.setEnabled(any(r.get("delta_m3") is not None for r in rows))
        self.big_height.setEnabled(any(r["dz"] is not None for r in rows))
        self.badge.setText(("합성 자료    /    " if report["spec"].get("synthetic") else "")+"현장 승인 전")
        self.summary.setText(f'단면 {len(self.sections)}개    ·    공종별 {len(rows)}행    ·    보류 {len(held)}행'
                             +"     /     "+(" · ".join(report["settings"]["notes"]) or "계산 설정 확인"))
        self.status.setText("  /  ".join(report["holds"]) or "대조 완료    /    담당자 검토 대기")
        self.tabs.setTabEnabled(1, True)
        self.tabs.setCurrentIndex(1)
        for r in rows:
            r["reason"] = "제출 근거 확인" if any(v["holds"] for v in r["fields"].values()) else r["issue"]
        self.table.model().reset(dict(alignment_id="블록", work="공종", station_m="측점 m", face="전후",
                 source_cell="원표 근거", area_m2="면적 ㎡", length_m="거리 m", saved="저장 ㎥",
                 recalculated="재계산 ㎥", kpg_m3="KPG ㎥", delta_m3="차이 ㎥", dz="표고차 m", reason="확인 사항"), rows)
        self.table.selectRow(held[0] if held else next((i for i, r in enumerate(rows) if r["length_m"]), 0))

    def select(self, index):
        if not index.isValid():
            return
        rows = self.table.model().rows
        row = rows[index.row()]
        field = next((f for f in row["fields"].values() if f["alerts"]), row["fields"]["volume"])
        def show(v):
            return "공란" if v is None else f"{v:g}" if type(v) in (int, float) else str(v)

        if self.previous is not None:
            prior = self.previous.get(_row_key(row))
            def amount(v):
                return f"{v:g} ㎥" if v is not None else "공란"
            self.prior_text.setText(
                f'이전 판 후보   {prior[0]}   {amount(prior[1])}     /     현재   {row["source_cell"]}   '
                f'{amount(row["volume_m3"])}     ·    값은 자동 반영되지 않습니다.'
                if prior else "같은 블록·측점·전후·공종의 단일 후보가 없습니다.")
        self.detail.setText(f'{field["cell"]}    /    {field["basis"] if not field["holds"] else "제출 근거 확인 필요"}'
                            +f'    ·    저장 {show(field["saved"])}    ·    재계산 {show(field["recalculated"])}')
        self.formula.setText("원수식    "+(field["formula"] or "직접 기입")+"     /     "+
                             (" · ".join(field["alerts"]) or "수식 차이 없음"))
        for (title, caption, graph), r in zip(self.panels, (rows[index.row()-1] if index.row() else None, row)):
            same = r and (r["item"], r["alignment_id"]) == (row["item"], row["alignment_id"])
            s = self.sections.get((r["alignment_id"], r["station_m"], r["face"])) if same else None
            caption.setText(title + (f'    {r["station_m"]:g} m' if same else "    첫 단면"))
            graph.section = s or {}
        bounds = [point for _, _, graph in self.panels for role in ("computed", "reference")
                  for line in graph.section.get(role, {}).values() for point in line]
        for _, _, graph in self.panels:
            graph.shared_points = bounds
            graph.update()

    def open_folder(self):
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def done(self, code):
        if not self.job:
            super().done(code)
