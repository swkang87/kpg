"""측점 목록의 한 단면 이동과 도서별 선택 복원. 계산판에는 기록하지 않는다."""
from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtWidgets import QLineEdit, QTableView

_STEP = {Qt.Key_PageUp: -1, Qt.Key_PageDown: 1}
_ENTER = (Qt.Key_Return, Qt.Key_Enter)


class StationField(QLineEdit):
    advance = Signal()
    step = Signal(int)
    composing = False

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        key = event.key()
        if self.composing and key in (*_ENTER, *_STEP, Qt.Key_Escape):
            # 조합 중 확정·취소는 IME에만 맡긴다.
            event.accept()
        elif key in _ENTER:
            if not event.isAutoRepeat():
                self.advance.emit()
            event.accept()
        elif key in _STEP:
            self.step.emit(_STEP[key])
            event.accept()
        else:
            super().keyPressEvent(event)


class StationTable(QTableView):
    enter = Signal()

    def step(self, direction):
        model = self.model()
        current = self.currentIndex()
        if current.isValid():
            i = current.row() + direction
            while 0 <= i < model.rowCount():
                if not self.isRowHidden(i):
                    self.selectRow(i)
                    return
                i += direction

    def keyPressEvent(self, event):
        key = event.key()
        if key in _STEP:
            self.step(_STEP[key])
        elif key in _ENTER:
            if self.currentIndex().isValid() and not event.isAutoRepeat():
                self.enter.emit()
        else:
            super().keyPressEvent(event)


def _settings():
    return QSettings(QSettings.Format.IniFormat, QSettings.Scope.UserScope, "Gwanbo", "KPG")


def remember(edition, station):
    """같은 발행본을 다른 폴더에 풀어도 찾도록 지문과 단면 번호만 한 건 저장한다."""
    settings = _settings()
    settings.setValue("road/lastSection", [edition.digest, station["sheet_id"]])
    settings.sync()


def recalled(edition, report):
    last = _settings().value("road/lastSection")
    if not isinstance(last, list) or len(last) != 2 or last[0] != edition.digest:
        return None
    rows = [r for r in report["stations"] if r["sheet_id"] == last[1]]
    return rows[0] if len(rows) == 1 else None
