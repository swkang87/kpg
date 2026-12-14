"""현재 검산 창의 측점 이동과 검토서에 담을 단면. 새 검산에는 도형을 넘기지 않는다."""
from dataclasses import dataclass
import re

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QWidget

from .desktop_widgets import button
from .road_navigation import StationField
from .sheet_review_page import needs_review


@dataclass(frozen=True)
class ReturnPoint:
    manifest: str
    drawing_id: str
    section: tuple | None
    filter_index: int
    overlay: bool
    line: tuple | None
    offset: float | None
    detail: bool
    kind: str


def matches(query, row, source):
    q = "".join(query.upper().split())
    sid = row["id"]
    if q.startswith("원"):
        return q[1:] == (source["sheet_id"] if source else sid)
    if q.startswith("S") and not q.startswith("STA"):
        return q == sid
    m = re.fullmatch(r"(?:STA)?([+-]?(?:\d+(?:\.\d*)?|\.\d+))M?(직전|직후)?", q)
    if m:
        face = {"직전": "before", "직후": "after"}.get(m[2])
        return float(m[1]) == row["station_m"] and (not face or face == row["face"])
    return bool(q) and q in "".join(row["label"].upper().split())


class ReviewTools(QWidget):
    jump = Signal(str)
    notice = Signal(str)
    mark = Signal()

    def __init__(self):
        super().__init__()
        bar = QHBoxLayout(self)
        bar.setContentsMargins(0, 0, 0, 0)
        self.find = StationField()
        self.find.setObjectName("fieldValue")
        self.find.setAccessibleName("검산 단면 찾기")
        self.find.setPlaceholderText("40 직후 · S0002 · 원 S0006")
        self.find.setToolTip("측점, 단면 번호 또는 원 단면 번호를 입력하고 Enter  (Ctrl+F)")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(208)
        self.find.advance.connect(self.search)
        self.previous = button("이전 변경", "chevron-left", lambda: self.move(-1), "tool", "Shift+F3")
        self.following = button("다음 변경", "chevron-right", lambda: self.move(1), "tool", "F3")
        self.pin = button("담기", "bookmark-outline", lambda: self.mark.emit(), "tool",
                          "현재 선과 횡거리를 검토서에 담거나 목록에서 뺍니다. 다시 검산하면 비웁니다.")
        self.pin.setCheckable(True)
        self.saved = QComboBox()
        self.saved.setAccessibleName("검토서에 담은 단면")
        self.saved.setFixedWidth(124)
        self.saved.setMinimumContentsLength(9)
        self.saved.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.saved.activated.connect(self._recall)
        for widget in (self.find, self.previous, self.following, self.pin, self.saved):
            bar.addWidget(widget)
        self.reset({}, {})

    def reset(self, rows, sources):
        self.rows, self.sources = rows, sources
        self.picks = {}
        self.find.clear()
        self.order = list(rows)
        self.changes = [sid for sid in rows if needs_review(rows[sid])]
        self.select(None)
        self._list()

    def select(self, row):
        self.current = row["id"] if row else None
        self.pin.setEnabled(bool(row))
        self.pin.setChecked(self.current in self.picks)
        self.pin.setText("빼기" if self.current in self.picks else "담기")
        for b in (self.previous, self.following):
            b.setEnabled(bool(self.changes))

    def search(self):
        ids = [sid for sid, r in self.rows.items() if matches(self.find.text(), r, self.sources.get(sid))]
        if len(ids) == 1:
            self.jump.emit(ids[0])
        elif ids:
            self.notice.emit(f"{len(ids)}건입니다. 직전·직후 또는 단면 번호로 좁히세요.  " + " · ".join(ids[:4]))
        else:
            self.notice.emit("일치하는 단면이 없습니다. 측점 또는 단면 번호를 확인하세요.")

    def move(self, step):
        if not self.changes:
            self.notice.emit("변경·보류 및 영향 구간이 없습니다.")
            return
        ids = self.order[::step]
        start = ids.index(self.current)+1 if self.current in ids else 0
        changed = set(self.changes)
        self.jump.emit(next(sid for sid in ids[start:]+ids[:start] if sid in changed))

    def toggle(self, sid, picked):
        if sid in self.picks:
            del self.picks[sid]
        else:
            self.picks[sid] = picked
        self._list()
        self.select(self.rows[sid])

    def _list(self):
        self.saved.clear()
        self.saved.addItem(f"담은 단면 {len(self.picks)}")
        for sid in self.order:
            if sid in self.picks:
                picked = self.picks[sid]
                note = f"{picked[0].name}   {picked[1].offset:g} m" if picked else "검산 보류"
                self.saved.addItem(f'{self.rows[sid]["label"]}  ·  {sid}  ·  {note}', sid)
        self.saved.setEnabled(bool(self.picks))

    def _recall(self, i):
        sid = self.saved.itemData(i)
        self.saved.setCurrentIndex(0)
        if sid:
            self.jump.emit(sid)
