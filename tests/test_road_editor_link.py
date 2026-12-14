"""편집기에서 같은 측점을 도서·검산·복원까지 전달한다."""
from copy import deepcopy
import json
import shutil
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")
import ezdxf
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QMessageBox

from kpg.design_editor import DesignEditor
from kpg.design_section import with_edit
from kpg.road_link import match_index, outside
from kpg.road_sheets_dialog import RoadSheetsDialog
from kpg.sheet_dialog import SheetDialog
from kpg.report import sha256

SOURCE = Path(__file__).resolve().parents[1] / "examples/design/road_edit.json"


def wait(view):
    deadline = time.monotonic()+90
    while view.job or (isinstance(view, DesignEditor) and (view.timer.isActive() or view.pending)):
        assert time.monotonic() < deadline
        QApplication.processEvents()
        time.sleep(.01)
    QApplication.processEvents()


@pytest.fixture
def editor(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setattr("kpg.design_backup.location", lambda: tmp_path/"자동 사본")
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.Yes)
    app = QApplication.instance() or QApplication([])
    v = DesignEditor()
    v.show()
    v.load(SOURCE)
    wait(v)
    yield v
    for dlg in v.findChildren(SheetDialog) + v.findChildren(RoadSheetsDialog) + [v]:
        wait(dlg)
        dlg.close()
    v.deleteLater()
    app.sendPostedEvents(v, QEvent.Type.DeferredDelete)


def make_book(editor, dest):
    editor.save_to(dest)
    wait(editor)
    assert editor.book.isEnabled(), editor.notice.text()
    book = RoadSheetsDialog(editor)
    book.connect_editor(editor)
    book.show()
    assert Path(book.source.text()) == editor.saved_folder/"history.json"
    assert Path(book.output.text()) == dest
    book.generate.click()
    wait(book)
    assert book.report, book.status.text()
    assert book._station()["face"] == "after" and book._station()["station_m"] == 120
    assert book.edition.read() == book.report
    return book


def test_roundtrip(editor, tmp_path):
    v = editor
    dest = tmp_path/"설계 작업"
    i = next(j for j, r in enumerate(v.model.rows) if r["station_m"] == 120 and r["face"] == "after")
    v.select(i)
    assert not v.book.isEnabled()
    first = make_book(v, dest)
    previous = first.edition
    first.reject()
    v._change(with_edit(v.state, v.model.rows[i], {"right_width_m": 4.75}))
    wait(v)
    assert not v.book.isEnabled() and "-1.2491" in v.impact.text()
    v.views.overlay_mode.setCurrentIndex(1)
    assert v.views.profile_reference[i][0] == v.model.rows[i]["ground_z_m"]
    assert v.views._row["face"] == "after"
    v.back.click()
    wait(v)
    assert v.book.isEnabled() and "-1.2491" not in v.impact.text()
    v.forward.click()
    wait(v)
    book = make_book(v, dest)
    assert Path(book.previous.text()) == previous.path
    assert book.report["previous_sha256"] == previous.digest
    for j in (1, 2, 0):
        book.tabs.setCurrentIndex(j)
        assert book.page.currentData() in book._matches(book._station())
    assert [r["status"] for r in book.report["changes"]]
    # 도서에서 골랐던 단면과 동일한 단면으로 되돌아간다.
    book.table.selectRow(i-1)
    book.back.click()
    assert book.return_index == i-1
    reopened = RoadSheetsDialog(v)
    reopened.connect_editor(v)
    assert reopened._station()["face"] == "after"
    from kpg.road_review_page import publish
    from pypdf import PdfReader
    from PIL import Image
    page = publish(dest, v, i, reopened._active())
    assert len(PdfReader(page / "review.pdf").pages) == 1
    with Image.open(page / "review.png") as image:
        assert image.size == (1200, 1697)
    different = dict(reopened.report, revision="other")
    with pytest.raises(ValueError, match="판번호"):
        publish(dest, v, i, different)
    different = deepcopy(reopened.report)
    different["stations"][i]["fill_m2"] += 1
    with pytest.raises(ValueError, match="수량"):
        publish(dest, v, i, different)
    check = SheetDialog(reopened)
    check.connect_book(reopened, reopened._station())
    check.show()
    orig = Path(check.drawing.text())
    digest = sha256(orig)
    meta = json.loads(Path(check.manifest.text()).read_bytes())
    dxf = ezdxf.readfile(orig)
    entry = meta["sections"][i]
    line = dxf.entitydb[entry["entities"]["design"][0]]
    with line.points("xy") as coords:
        n = min(range(len(coords)), key=lambda j: abs(coords[j][0]-entry["origin"][0]))
        x, y = coords[n]
        coords[n] = x, y+1
    changed = dest/"횡단 수정 사본.dxf"
    dxf.saveas(changed)
    check.drawing.setText(str(changed))
    check.generate.click()
    wait(check)
    assert check.report, check.status.text()
    assert check.report["rows"][i]["status"] == "changed"
    assert check.report["rows"][i+1]["interval_status"] == "changed"
    assert check.table.currentIndex().row() == i
    check.filter.setCurrentIndex(1)
    assert check.model.rows[check.table.currentIndex().row()]["id"] == entry["id"]
    check.back.click()
    assert match_index(v.model.rows, check.return_station) == i
    assert sha256(orig) == digest
    move = tmp_path/"다른 위치"/"수정 판"
    shutil.copytree(v.saved_folder, move)
    before = v.record["fill_m3"]
    v.load(move/"history.json")
    wait(v)
    assert v.saved_folder == move and v.record["fill_m3"] == before
    assert v.edition is None and v.book.isEnabled()
    v.select(i)
    assert "-1.2491" in v.impact.text()
    (move/"history.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="이력"):
        RoadSheetsDialog(v).connect_editor(v)


def test_no_nearest_station_or_output_inside_original(tmp_path):
    row = dict(station_m=10, station_id="A", face="before", axis_station_m=20, e_m=1, n_m=2)
    for other in (dict(row, station_m=10.00001), dict(row, face="after"), dict(row, n_m=2.1)):
        with pytest.raises(ValueError):
            match_index([row], other)
    with pytest.raises(ValueError):
        outside(tmp_path/"저장"/"도면", tmp_path/"저장")
