"""대장 경로는 보관자 창에서만 입력한다. 프로젝트·최근 경로·공유 작업 기록에 저장하지 않는다."""
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
                               QLineEdit, QTabWidget, QVBoxLayout, QWidget)

from .desktop_widgets import button, label
from .evidence import read_record
from .trial_view import Review

# 표시 순서와 필수 입력을 같은 목록으로 관리한다.
ACTIONS = {
    "rehearse": ("합성 단지 예행연습", "output"),
    "road-demo": ("합성 도로 두 단계 예행연습", "output"),
    "repeat": ("단지 원표 재현판 재계산", "intake settings output"),
    "points": ("조정점과 원측량표 대조", "settings output"),
    "prepare": ("신규 도로 1단계 · 과업 조건 고정", "registry settings"),
    "amend": ("기존 과업에서 조정 시험 만들기", "registry trial settings reason"),
    "candidate": ("도로 설계안 계산 및 등록", "registry trial settings output"),
    "history": ("설계안과 접수 순번 확인", "registry trial"),
    "lock": ("신규 도로 2단계 · 설계 선정 및 재계산", "registry trial number reason output"),
    "read": ("개봉 결과 다시 보기", "result"),
    "init": ("보관 대장 만들기", "registry settings"),
    "bundle": ("관측 묶음 발급", "registry origin"),
    "ground": ("기준점 대조 및 관측 접수", "registry bundle settings output"),
    "audit": ("대장과 접수증 확인", "registry"),
    "handoff": ("인계용 현황 DXF 준비", "drawing settings output"),
    "preview": ("인계 직전 파일 확인", "holder"),
    "deliver": ("입력자에게 전달할 폴더 만들기", "holder output"),
    "freeze": ("대상 및 기준 고정", "registry settings"),
    "submit": ("설계 결과 접수", "registry trial design"),
    "open": ("최초판 개봉", "registry trial ticket output"),
    "open_adjusted": ("독립 자격 포기 후 조정용 개봉", "registry trial output"),
    "adjust": ("제외 근거로 조정판 대조", "registry trial adjustments ticket output"),
    "review": ("단지 재현 검토 기록", "registry trial reviewer reason"),
}
LABELS = dict(intake="단지 검토 intake.json", number="선정안 전체 순번", registry="보관 대장", settings="설정 JSON", trial="시험 ID", bundle="관측 묶음 ID",
              result="개봉한 trial.json", output="저장 폴더", origin="관측 출처", drawing="원도 DXF",
              holder="보관자 holder.json", design="제출 결과 JSON", adjustments="조정 JSON",
              reviewer="검토자", reason="검토 근거", ticket="입력자 접수증 (독립 필수)")
TEXT = {"number", "trial", "bundle", "origin", "reviewer", "reason"}


def _work(action, values, expected=None):
    from . import trial_protocol as protocol, trial_register, trial_handoff, trial_receipts
    args = {k: v if k in TEXT else Path(v) for k, v in values.items()}
    db, key, out = (args.get(k) for k in ("registry", "trial", "output"))
    if action == "road-demo":
        from .trial_road_example import rehearse
        return rehearse(out)
    if action == "repeat":
        from .site_intake import repeat
        folder, result = repeat(args["intake"], args["settings"], out)
        return folder, "단지 재계산 일치 · 현장 승인 전" if result["matched"] else "재계산 불일치 · 보류"
    if action == "points":
        from .trial_points import run
        folder, report = run(args["settings"], out)
        return folder, f'실제 사용 {report["used"]}점    /    '+(" · ".join(report["holds"][:3]) or "점 대응 일치 · 처리 근거 검토 필요")
    if action in ("prepare", "amend", "candidate", "lock", "history"):
        from . import trial_stages
        if action == "history":
            data = trial_stages.describe(db, key)
            return None, "   /   ".join(f'{r["number"]}번 {r["revision"]}' for r in data if r["action"] == "candidate") or "등록한 설계안이 없습니다."
        if action in ("prepare", "amend"):
            event = trial_stages.prepare(db, args["settings"], key, args.get("reason"))
            return None, "과업 고정   /   시험 ID  "+event["stream"]
        event = (trial_stages.candidate(db, key, args["settings"], out) if action == "candidate" else
                 trial_stages.lock(db, key, int(args["number"]), args["reason"], out))
        path = Path(event["data"]["files"]["result"]["path"])
        return path.parent, f'전체 순번 {event["number"]}    /    {path}'
    if action == "rehearse":
        from .trial_rehearsal import rehearse
        return rehearse(out)
    if action == "read":
        return args["result"].parent, read_record(args["result"], 256*1024**2)
    if action in ("open", "adjust", "open_adjusted"):
        return protocol.unseal(db, key, out, adjustments=args.get("adjustments"),
                               receipts=[args["ticket"]] if args.get("ticket") else [],
                               adjusted_only=action == "open_adjusted")
    if action == "audit":
        return None, f'대장과 별도 기록·제출자 접수증 일치   /   전체 순번 {trial_receipts.inspect(db)["number"]}'
    if action == "init":
        trial_register.initialize(db, read_record(args["settings"]))
        return None, "보관 대장이 생성되었습니다."
    if action == "ground":
        from .design_ground import run
        folder, result = run(args["settings"], out, registry=db, bundle=args["bundle"])
        return folder, result["independence"]+"   /   "+result["assessment"]
    if action == "handoff":
        folder, info = trial_handoff.handoff(args["drawing"], args["settings"], out)
        return folder, ("인계 전 파일을 확인하세요." if info["ready"] else "미승인·미분류 도형이 있어 발행 보류")
    if action in ("preview", "deliver"):
        path = args["holder"]
        folder, meta = (None, trial_handoff.preview(path)) if action == "preview" else trial_handoff.deliver(path, out, expected=expected)
        if action == "preview":
            return None, meta
        return folder, (f'수신 파일 1개   /   {meta["name"]}   /   {meta["size"]:,} bytes   /   '
                        f'승인 도형 {meta["approved"]}개\nSHA-256    {meta["sha256"]}')
    if action == "bundle":
        with trial_register.transaction(db) as book:
            row = book.bundle(args["origin"])
    elif action == "freeze":
        row = protocol.freeze(db, args["settings"])
    elif action == "submit":
        row = protocol.submit(db, key, args["design"])
    else:
        row = protocol.review_site(db, key, args["reviewer"], args["reason"])
    return None, f'접수 {row["number"]}   /   {row["stream"]}   {row["data"].get("edition", row["data"].get("mode", ""))}'


def _pick(owner, field, edit, save=False):
    if field == "output":
        value = QFileDialog.getExistingDirectory(owner, LABELS[field])
    else:
        select = QFileDialog.getSaveFileName if save else QFileDialog.getOpenFileName
        value = select(owner, LABELS[field])[0]
    if value:
        edit.setText(value)


class TrialDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.job = self.folder = None
        self.confirmed = None
        self.setWindowTitle("KPG   |   설계 독립 검산   ·   보관자")
        self.resize(1080, 780)
        layout = QVBoxLayout(self)
        self.setStyleSheet("""
            QLineEdit, QComboBox {background:#11212a; color:#e5f1f4; border:1px solid #40586a; padding:5px;}
            QTabWidget::pane { border: 1px solid #384e5c; background: #1c2831; }
            QTabBar::tab { padding: 9px 20px; background: #253440; color: #aec2d0; }
            QTabBar::tab:selected { background: #124d50; color: #90f4e2; border-top: 2px solid #58dfc8; }
            QTabBar::tab:disabled { color: #889ba7; }
            QTableView { background: #17252f; alternate-background-color: #1c2c38;
                         selection-background-color: #175856; selection-color: #f2fffe;
                         gridline-color: #304552; color: #edf6fc; border: 1px solid #384e5c; }
            QHeaderView::section { background: #293d4b; color: #c4dce8; border: 0px; padding: 6px; }
            QTableView::item { padding: 0px 5px; }
            QTableView::item:selected { background: #175856; color: #f2fffe; }
            """)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        setup = QWidget()
        body = QVBoxLayout(setup)
        body.setContentsMargins(24, 22, 24, 22)
        body.setSpacing(14)
        self.tabs.addTab(setup, "보관자 작업")
        self.view = Review()
        self.tabs.addTab(self.view, "토적표 및 횡단 검토")
        self.tabs.setTabEnabled(1, False)
        body.addWidget(label("설계 독립 검산", "hero"))
        body.addWidget(label("보관자 전용  ·  입력자에게는 승인한 전달 폴더만 건네세요. 실제 권한은 사내 계정에서 분리합니다."))
        self.action = QComboBox()
        for k, (title, _) in ACTIONS.items():
            self.action.addItem(title, k)
        body.addWidget(self.action)
        self.form = QFormLayout()
        self.fields = {}
        self.rows = {}
        for k, title in LABELS.items():
            self.fields[k] = edit = QLineEdit()
            self.rows[k] = row = QWidget()
            line = QHBoxLayout(row)
            line.setContentsMargins(0, 0, 0, 0)
            line.addWidget(edit)
            if k not in TEXT:
                line.addWidget(button("찾기", None, lambda _, f=k: _pick(self, f, self.fields[f],
                                      f=="registry" and self.action.currentData()=="init")))
            self.form.addRow(title, row)
        body.addLayout(self.form)
        self.tip = label()
        self.tip.setWordWrap(True)
        body.addWidget(self.tip)
        self.ready = QCheckBox("미리보기·최근 파일·점프 목록·동기화·자동 저장·백업·공유 권한과 수신 파일 명세 확인")
        body.addWidget(self.ready)
        self.start = button("실행", "play", self._run, "primary")
        body.addWidget(self.start)
        self.status = label()
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.status.setWordWrap(True)
        body.addWidget(self.status)
        body.addStretch()
        bar = QHBoxLayout()
        bar.addStretch()
        self.open_folder = button("결과 폴더", "folder-open", self._open)
        self.open_folder.setEnabled(False)
        bar.addWidget(self.open_folder)
        bar.addWidget(button("닫기", None, self.reject))
        layout.addLayout(bar)
        self.action.currentIndexChanged.connect(self._action)
        self._action()

    def _action(self):
        key = self.action.currentData()
        for field, widget in self.rows.items():
            self.form.setRowVisible(widget, field in ACTIONS[key][1].split())
        self.tip.setText({
            "rehearse": "공개 합성 자료로 현황 전달, 기준점 검증, 단지 계산, 최초판 접수와 개봉, 조정판 비교까지 실행합니다.",
            "road-demo": "두 설계안을 기록하고 선정판을 재계산합니다. 합성 철거량의 5% 차이를 보류하는 시험입니다.",
            "repeat": "단지 원표 재현 결과의 intake.json과 원래 설계 입력 JSON을 지정하세요.",
            "points": "조정점 목록과 원측량표·사용 기록이 연결된 controls.json을 지정하세요.",
            "candidate": "입력자가 작성한 도로 설계 JSON을 지정하세요. 계산한 판은 전체 순번으로 식별합니다.",
            "lock": "등록한 설계안의 전체 순번과 사유를 입력하세요. 재계산한 결과만 제출할 수 있습니다.",
            "read": "개봉한 결과만 선택하세요. 최초 접수 전 중간 결과는 열람하지 않습니다.",
            "deliver": "상위 폴더에는 제외 레이어명이 남습니다. 현황 DXF만 새 폴더로 복사하고 지문은 별도로 전달합니다.",
            "open_adjusted": "주의! 이 시험은 이후에도 독립 시험 후보로 복귀할 수 없습니다.",
            "open": "보관자 대장과 양쪽 증거, 최초 제출물 및 근거 파일의 지문을 확인한 뒤 개봉합니다.",
        }.get(key, "입력자와 분리된 보관자 계정에서 실행하세요. 경로는 최근 프로젝트에 남기지 않습니다."))
        if key == "deliver" and self.confirmed:
            self.tip.setText(self._manifest(self.confirmed))
        self.ready.setVisible(key == "deliver")
        self.ready.setChecked(False)
        self.status.clear()
        self.open_folder.setEnabled(False)

    @staticmethod
    def _manifest(meta):
        return (f'수신 파일 1개  /  {meta["name"]}  /  {meta["size"]:,} bytes  /  승인 도형 {meta["approved"]}개'
                f'\nSHA-256    {meta["sha256"]}')

    def _run(self):
        from .desktop import Job
        key = self.action.currentData()
        values = {k: self.fields[k].text().strip() for k in ACTIONS[key][1].split()}
        if not values.get("ticket"):
            values.pop("ticket", None)
        if not all(values.values()):
            self.status.setText("표시된 항목을 모두 입력하세요.")
            return
        if key == "deliver" and (not self.ready.isChecked() or not self.confirmed):
            self.status.setText("먼저 ‘인계 직전 파일 확인’에서 수신 명세를 확인한 뒤 자료 분리 항목을 체크하세요.")
            return
        self.status.setText("작업 중입니다.")
        self.tabs.setTabEnabled(1, False)
        self.tabs.setEnabled(False)
        self.open_folder.setEnabled(False)
        expected = self.confirmed["sha256"] if key == "deliver" else None
        if key in ("deliver", "preview"):
            self.confirmed = None
        self.job = Job(lambda job: _work(key, values, expected), self)
        self.job.finished.connect(self._done)
        self.job.start()

    def _done(self):
        job, self.job = self.job, None
        self.tabs.setEnabled(True)
        try:
            if job.error:
                raise job.error
            self.folder, value = job.result
            if self.action.currentData() == "preview":
                self.confirmed = value
                value = self._manifest(value)
            elif isinstance(value, dict):
                self.view.load(value)
                self.tabs.setTabEnabled(1, True)
                self.tabs.setCurrentIndex(1)
                value = "개봉 결과를 확인하세요."
            self.status.setText(value)
            self.open_folder.setEnabled(bool(self.folder))
        except Exception as exc:
            self.status.setText(f"보류   /   {exc}")
        job.deleteLater()

    def _open(self):
        if self.folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.folder)))

    def done(self, result):
        if not self.job:
            super().done(result)


def receive(parent):
    """입력자 화면에는 현황 파일과 별도 전달받은 지문 외의 입력란이 없다."""
    from .trial_handoff import verify_delivery
    dialog = QDialog(parent)
    dialog.setWindowTitle("KPG   |   입력자 현황 수신")
    dialog.resize(670, 240)
    layout = QVBoxLayout(dialog)
    path, digest = QLineEdit(), QLineEdit()
    layout.addWidget(label("인계받은 폴더와 별도로 전달받은 SHA-256을 확인하세요.", "hero"))
    layout.addWidget(button("수신 폴더 선택", None, lambda: _pick(dialog, "output", path)))
    layout.addWidget(path)
    digest.setPlaceholderText("SHA-256")
    layout.addWidget(digest)
    status = label()

    def check():
        try:
            verify_delivery(Path(path.text()), digest.text().strip())
            status.setText("현황 DXF 1개와 지문이 일치합니다.")
        except (OSError, ValueError) as exc:
            status.setText(f"수신 보류   /   {exc}")
    layout.addWidget(button("수신 확인", None, check, "primary"))
    layout.addWidget(status)
    dialog.exec()
    dialog.deleteLater()
