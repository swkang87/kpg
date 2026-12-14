"""선택 도면의 발췌 번호를 원 도서의 측점·직전·직후에 연결한다."""
import json
from shutil import copytree

import ezdxf
import pytest

from kpg import design_road, design_sheets, mass_selection, road_sheets
from kpg.design_task import _save
from kpg.report import sha256
from kpg.road_link import Edition
from kpg.road_mass_example import example

pytestmark = pytest.mark.unit


def line(drawing):
    return next(obj for obj in drawing.modelspace().query("LWPOLYLINE") if obj.has_xdata("KPG_XS")
                and [t.value for t in obj.get_xdata("KPG_XS")][1:] == ["S0002", "design"])


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    root = tmp_path_factory.mktemp("발췌 검산")
    path = example(root)
    data = json.loads(path.read_bytes())
    data["edits"] = [dict(station_m=40, face="after", manual_m2={"subgrade":0}, note="노상 수동 검산")]
    _save(path, data)
    folder, report = road_sheets.run(path, root)
    edition = Edition.capture(folder, report)
    subset, _ = mass_selection.publish(edition, ["S0004","S0006","S0007","S0010"], root)
    both, _ = mass_selection.publish(edition, ["S0005","S0006"], root)
    drawing = ezdxf.readfile(subset/"sheets.dxf")
    panel = line(drawing)
    panel[1] = (panel[1][0], panel[1][1]-.2)
    cad = root/"직후 토공선 수정.dxf"
    drawing.saveas(cad)
    return edition, subset, both, cad


def test_moved_books_and_geometry(case, tmp_path):
    edition, subset, _, cad = case
    folder = copytree(edition.path.parent, tmp_path/"이동한 도서")
    selection = copytree(subset, tmp_path/"이동한 발췌")
    (selection/"selection.csv").write_text("표시용", encoding="utf-8")
    moved = Edition.capture(folder, edition.read())
    link = mass_selection.link(moved, selection)
    assert [s["sheet_id"] for s in link.stations.values()] == ["S0004","S0006","S0007","S0010"]
    assert link.stations["S0002"]["face"] == "after"
    _, checked = design_sheets.check(link.path, cad, tmp_path)
    rows = checked["rows"]
    assert [r["status"] for r in rows] == ["same","changed","same","same"]
    assert [r["interval_status"] for r in rows] == ["start","start","changed","start"]
    assert rows[1]["delta_fill_m2"] == pytest.approx(-1.2875*.02/2, abs=1e-9)
    assert rows[2]["delta_fill_m3"] == pytest.approx(-.064375, abs=1e-9)
    assert rows[1]["adopted_fill_m2"] == 0 and "불일치" in rows[1]["issue"]
    moved.read()


@pytest.mark.parametrize("problem", ["source_sha256","source_drawing","face","station_id","station_m",
                                     "page","duplicate","missing","section","full"])
def test_wrong_selection_is_not_linked(case, tmp_path, problem):
    edition, subset, _, _ = case
    if problem == "full":
        with pytest.raises(ValueError, match="발췌"):
            mass_selection.link(edition, edition.path.parent/"sections")
        return
    folder = copytree(subset, tmp_path/"다른 자료")
    p = folder/"sheets.json"
    data = json.loads(p.read_bytes())
    mapping = data["selection"]
    rows = mapping["stations"]
    if problem in ("source_drawing","source_sha256"):
        mapping[problem] = "0"*len(mapping[problem])
    elif problem == "duplicate":
        rows[2] = rows[1]
    elif problem == "missing":
        rows.pop()
    elif problem == "section":
        data["sections"][1]["face"] = "before"
    else:
        rows[1][problem] = rows[0][problem]
    _save(p, data)
    (folder/"sheets.sha256").write_text(sha256(p), encoding="ascii")
    with pytest.raises(ValueError, match="발췌|원 측점"):
        mass_selection.link(edition, folder)


def test_wrong_cad_or_missing_identity(case, tmp_path):
    edition, subset, both, _ = case
    link = mass_selection.link(edition, subset)
    with pytest.raises(ValueError, match="다른 발행본"):
        design_sheets.check(link.path, both/"sheets.dxf", tmp_path)
    doc = ezdxf.readfile(subset/"sheets.dxf")
    for obj in doc.modelspace():
        obj.discard_xdata("KPG_XS")
    doc.saveas(tmp_path/"식별 누락.dxf")
    with pytest.raises(ValueError, match="식별"):
        design_sheets.check(link.path, tmp_path/"식별 누락.dxf", tmp_path)


@pytest.fixture
def gui(case, tmp_path, monkeypatch):
    pytest.importorskip("qtawesome")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from kpg.road_mass_review import MassReview
    from kpg.road_sheets_dialog import RoadSheetsDialog
    app = QApplication.instance() or QApplication([])
    edition = case[0]
    folder, record = design_road.run(edition.path.parent/"input/project.json", tmp_path)
    view = MassReview(None, folder, record, record["sections"][0], edition)
    book = RoadSheetsDialog(view)
    book.connect_editor(view)
    yield app, view, book
    book.close()
    view.close()
    app.processEvents()


def finish(app, dialog):
    assert dialog.job and dialog.job.wait(60000)
    app.processEvents()
    assert not dialog.job, dialog.status.text()


@pytest.mark.parametrize("number,expected", [(0,5),(1,6)])
def test_return_from_menu_and_cancel(case, gui, monkeypatch, number, expected):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFileDialog
    from kpg.mass_selection_dialog import SelectionDialog
    from kpg.road_mass_dialog import MassDialog
    from kpg.road_sheets_dialog import RoadSheetsDialog
    from kpg.sheet_dialog import SheetDialog

    edition, subset, _, cad = case
    app, view, _ = gui
    original = sha256(view.source_file), sha256(subset/"sheets.json"), sha256(subset/"sheets.dxf")
    view.find.setText("30")
    seen = []

    def choose(d):
        d.reopen.click()
        assert d.audit.isEnabled() and d.ids == ["S0004","S0006","S0007","S0010"]
        d.verify_copy()

    def check(d):
        finish(app, d)
        assert d.original == (subset/"sheets.json").resolve()
        d.filter.setCurrentIndex(1)
        assert [r["state"] for r in d.model.rows] == ["변경", "구간 영향"]
        d.table.selectRow(number)
        assert ("원 단면 S0006" if number == 0 else "원 단면 S0007") in d.origin.text()
        if number:
            d.back.click()
        else:
            QTest.keyClick(d.table, Qt.Key_Return)
        assert d.return_station["face"] == ("single" if number else "after")

    def cancel(editor):
        seen.append(editor.section.currentIndex())
        if not number:
            assert float(editor.manual["subgrade"][2].text()) == 0
            assert editor.note.text() == "노상 수동 검산"
        editor.reject()
        return False

    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(subset))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a: (str(cad),""))
    monkeypatch.setattr(RoadSheetsDialog, "exec", lambda d:d.choose_sections())
    monkeypatch.setattr(SelectionDialog, "exec", choose)
    monkeypatch.setattr(SheetDialog, "exec", check)
    monkeypatch.setattr(MassDialog, "exec", cancel)
    view.open_book()
    assert seen == [expected] and view.index == expected
    assert view.find.text() == "30" and not view.table.isRowHidden(expected)
    assert not view.saved and original == (sha256(view.source_file), sha256(subset/"sheets.json"),
                                           sha256(subset/"sheets.dxf"))
    assert edition.read()["stations"][5]["ledger"]["note"] == "노상 수동 검산"


def test_publish_then_select_before_or_after(case, gui):
    from kpg.mass_selection_dialog import SelectionDialog
    from kpg.sheet_dialog import SheetDialog
    app, _, book = gui
    s = SelectionDialog(book, book.edition, book._active(), "S0006")
    s.select_ids({"S0005","S0006"})
    s.apply.click()
    finish(app, s)
    assert s.link and s.audit.isEnabled()
    for i,face in enumerate(("before","after")):
        d = SheetDialog(s)
        d.connect_book(book, None, selection=s.link)
        d.drawing.setText(str(s.output/"sheets.dxf"))
        d.start()
        finish(app, d)
        assert d.report["rows"][1]["length_m"] == d.report["rows"][1]["fill_m3"] == 0
        d.table.selectRow(i)
        d.edit_selected()
        assert d.return_station["face"] == face and d.return_station["station_m"] == 40
        d.close()
    s.select_ids({"S0006"})
    assert not s.audit.isEnabled() and s.link is None
    s.load_folder(case[1])
    s.load_folder(book.folder/"sections")
    assert not s.audit.isEnabled() and "연결 보류" in s.status.text()
    s.close()


@pytest.mark.parametrize("missing", ["tag","stamp","drawing","subset","output"])
def test_hold_instead_of_return(case, gui, tmp_path, missing):
    from kpg.sheet_dialog import SheetDialog
    app, _, book = gui
    subset = copytree(case[1], tmp_path/"검산 원본")
    d = SheetDialog(book)
    d.connect_book(book, None, selection=mass_selection.link(book.edition, subset))
    cad = tmp_path/"사본.dxf"
    drawing = ezdxf.readfile(case[3])
    if missing == "tag":
        line(drawing).discard_xdata("KPG_XS")
    drawing.saveas(cad)
    d.drawing.setText(str(cad))
    if missing == "output":
        d.output.setText(str(subset/"도면 안"))
        d.start()
        assert d.job is None and "바깥" in d.status.text()
    else:
        d.start()
        finish(app, d)
        d.table.selectRow(1)
        if missing == "tag":
            assert not d.back.isEnabled() and "보류" in d.origin.text()
        elif missing == "stamp":
            (subset/"sheets.sha256").write_text("0"*64)
        elif missing == "drawing":
            cad.write_bytes(b"")
        else:
            (subset/"sheets.json").write_text("{}")
        d.edit_selected()
        assert d.return_station is None and ("보류" in d.status.text() or "바뀌" in d.status.text())
    d.close()
