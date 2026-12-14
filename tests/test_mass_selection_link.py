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


def _check_dialog(case, gui, tmp_path):
    from kpg.sheet_dialog import SheetDialog
    app, _, book = gui
    d = SheetDialog(book)
    d.connect_book(book, None, selection=mass_selection.link(book.edition, case[1]))
    cad = tmp_path/"사본.dxf"
    cad.write_bytes(case[3].read_bytes())
    d.drawing.setText(str(cad))
    d.start()
    finish(app, d)
    d.filter.setCurrentIndex(1)
    d.overlay.click()
    d.show()
    app.processEvents()
    return d, cad


def test_preview_and_follow_up(case, gui, tmp_path):
    d, _ = _check_dialog(case, gui, tmp_path)
    p = d.panel
    assert p.isVisible() and p.row["face"] == "after" and p.plot.detail
    assert not p.before.isEnabled()
    assert p.plot.trace.role == "design"
    assert p.plot.trace.original[1][1]-p.plot.trace.edited[1][1] == pytest.approx(.02)
    assert p.plot.frame and p.plot.frame.sx > 0
    width = p.plot.frame.sx
    p.detail.click()
    d.grab()
    assert p.plot.frame.sx < width
    p.original.click()
    assert not p.plot.original and p.plot.edited and not p.edited.isEnabled()
    p.original.click()
    p.edited.click()
    assert p.plot.original and not p.plot.edited
    p.edited.click()
    d.table.selectRow(1)
    assert p.isVisible() and p.row["station_m"] == 50 and p.before.isEnabled()
    assert not p.plot.trace.changed
    p.before.click()
    assert p.row["id"] == "S0002" and d.table.currentIndex().row() == 0
    d.filter.setCurrentIndex(2)
    assert p.plot.trace is None and not d.back.isEnabled()
    d.filter.setCurrentIndex(1)
    d.edit_selected()
    assert d.return_station["sheet_id"] == "S0006"
    d.close()


def test_changed_copy_clears_overlay(case, gui, tmp_path):
    d, cad = _check_dialog(case, gui, tmp_path)
    assert d.panel.plot.trace is not None
    cad.write_bytes(b"")
    d._validate_files()
    assert not d.report and d.panel.plot.trace is None and not d.back.isEnabled()
    assert "다시 검산" in d.status.text()
    d.close()


def test_picking_and_typing_offsets_keeps_station(case, gui, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    d, _ = _check_dialog(case, gui, tmp_path)
    p = d.panel
    assert p.plot.reading.delta == pytest.approx(-.02)
    p.right.click()
    assert p.plot.reading.delta == pytest.approx(0)
    p.left.click()
    assert p.plot.reading.delta == pytest.approx(-.02)
    pt = p.plot.frame.box.center().toPoint()
    QTest.mouseClick(p.plot, Qt.LeftButton, pos=pt)
    assert p.plot.reading.offset == pytest.approx(p.plot.frame.offset(pt.x()))
    for x in ("nan", "-100", "-4.1"):
        p.offset.setText(x)
        QTest.keyClick(p.offset, Qt.Key_Return)
        if x == "nan":
            assert not p.plot.reading and not p.old.text()
        elif x == "-100":
            assert "범위 밖" in p.diff.text()
        else:
            assert p.plot.reading.offset == -4.1 and p.plot.reading.delta < 0
        assert d.return_station is None and d.target_id == "S0002"
    p.role.setCurrentIndex(1)
    assert p.plot.trace.role == "stripped" and not p.plot.detail
    d.close()


def test_interval_panel_keeps_original_neighbours(case, gui, tmp_path):
    d, _ = _check_dialog(case, gui, tmp_path)
    p = d.panel
    q = p.amounts
    assert q.kind.currentData() == "fill"
    assert q.interval.text() == "앞 구간 없음" and q.cells[2][1].text() == "-"
    assert "폐합 1.656122" in q.extra.text() and "채택 0.000000" in q.extra.text()
    p.after.click()
    assert not p.after.isEnabled() and d.target_id == "S0003"
    assert "40 직후" in q.interval.text() and "10 m" in q.interval.text()
    assert [line[-1].text() for line in q.cells] == ["-0.012875", "0.000000", "-0.064375"]
    assert q.cells[2][2].text() == "8.216234"
    q.kind.setCurrentIndex(0)
    assert q.cells[2][-1].text() == "0.000000"
    assert q.cells[1][1].text() == "4.105325"
    d.filter.setCurrentIndex(0)
    d.table.selectRow(3)
    assert not p.before.isEnabled() and not p.after.isEnabled()
    assert "없음" in q.interval.text()
    d.close()


def test_zero_length_can_go_both_ways(case, gui, tmp_path):
    from kpg.sheet_dialog import SheetDialog
    app, _, book = gui
    d = SheetDialog(book)
    d.connect_book(book, None, selection=mass_selection.link(book.edition, case[2]))
    d.drawing.setText(str(case[2]/"sheets.dxf"))
    d.start()
    finish(app, d)
    d.overlay.click()
    p = d.panel
    assert p.row["face"] == "before"
    p.after.click()
    assert p.row["face"] == "after"
    assert p.amounts.interval.text().endswith("/   0 m")
    assert [cell.text() for cell in p.amounts.cells[2][1:]] == ["0.000000"]*3
    p.before.click()
    assert p.row["face"] == "before"
    d.close()


def test_review_exports_all_affected_pages_with_independent_scales(case, gui, tmp_path):
    from pypdf import PdfReader
    from PIL import Image
    d, _ = _check_dialog(case, gui, tmp_path)
    d.scope.setCurrentIndex(1)
    d.save_review.click()
    finish(gui[0], d)
    batch = d.published
    assert batch, d.status.text()
    assert sorted(p.name for p in batch.iterdir()) == ["S0002.png", "S0003.png", "review.pdf"]
    reader = PdfReader(batch/"review.pdf")
    assert len(reader.pages) == 2
    for i, page in enumerate(reader.pages):
        points = []

        def visit(text, matrix, text_matrix, font, size):
            if "KPG" in text:
                x, y = text_matrix[4:6]
                points.append(x*matrix[1] + y*matrix[3] + matrix[5])

        txt = page.extract_text(visitor_text=visit)
        # 두 번째 장부터 앞 장의 배율이 누적되면 바닥글이 용지 밖으로 밀린다.
        assert any(5 < y < 50 for y in points)
        assert any(790 < y < 842 for y in points)
        assert ("-0.020000" if i == 0 else "-0.064375") in txt
        assert "S000" + str(i+6) in txt
        with Image.open(batch/f"S000{i+2}.png") as im:
            assert im.size == (1200, 1697)
            im.verify()
    d.scope.setCurrentIndex(0)
    d.table.selectRow(1)
    d.panel.inspect(-1.25)
    d.save_review.click()
    finish(gui[0], d)
    assert d.published != batch and (batch/"review.pdf").is_file()
    assert sorted(p.name for p in d.published.iterdir()) == ["S0003.png", "review.pdf"]
    assert "-1.250000" in PdfReader(d.published/"review.pdf").pages[0].extract_text()
    d.close()


def test_standalone_and_hold_do_not_print_a_previous_plot(case, gui, tmp_path):
    from kpg.sheet_dialog import SheetDialog
    from pypdf import PdfReader
    dialog = SheetDialog()
    dialog.tabs.setCurrentIndex(1)
    dialog.manifest.setText(str(case[1]/"sheets.json"))
    dialog.drawing.setText(str(case[3]))
    dialog.output.setText(str(tmp_path))
    dialog.start()
    finish(gui[0], dialog)
    dialog.overlay.click()
    assert dialog.panel.plot.trace and dialog.panel.plot.trace.changed
    doc = ezdxf.readfile(case[3])
    line(doc).discard_xdata("KPG_XS")
    doc.saveas(tmp_path/"검산 보류.dxf")
    dialog.drawing.setText(str(tmp_path/"검산 보류.dxf"))
    assert not dialog.report and dialog.panel.plot.trace is None
    dialog.start()
    finish(gui[0], dialog)
    dialog.overlay.click()
    assert dialog.panel.row["status"] == "hold" and dialog.panel.plot.trace is None
    dialog.save_review.click()
    finish(gui[0], dialog)
    assert dialog.published, dialog.status.text()
    txt = PdfReader(dialog.published/"review.pdf").pages[0].extract_text()
    assert "S0002" in txt and "-0.020000" not in txt
    dialog.close()


def test_no_change_has_no_group_and_failed_export_keeps_no_partial_files(case, gui, tmp_path, monkeypatch):
    import kpg.sheet_review_page as pages
    d, _ = _check_dialog(case, gui, tmp_path)
    d.drawing.setText(str(case[1]/"sheets.dxf"))
    d.start()
    finish(gui[0], d)
    d.overlay.click()
    d.scope.setCurrentIndex(1)
    d.save_review.click()
    finish(gui[0], d)
    assert d.published is None and "현재 단면" in d.status.text()
    d.scope.setCurrentIndex(0)

    def fail(*args):
        raise OSError("검토서 쓰기 실패")

    monkeypatch.setattr(pages, "_draw", fail)
    d.save_review.click()
    finish(gui[0], d)
    assert "쓰기 실패" in d.status.text() and not d.published
    assert not list(d.folder.glob("review-*")) and d.report
    d.close()



def test_recheck_restore_and_return_to_unchanged(case, gui, tmp_path):
    d, cad = _check_dialog(case, gui, tmp_path)
    try:
        first = d.folder
        p = d.panel
        p.detail.click()
        p.amounts.kind.setCurrentIndex(0)
        p.inspect(-4.0)
        d.tools.pin.click()
        assert "S0002" in d.tools.picks
        doc = ezdxf.readfile(cad)
        obj = line(doc)
        obj[1] = (obj[1][0], obj[1][1]+.1)
        new = tmp_path/"CAD 임시.dxf"
        doc.saveas(new)
        new.replace(cad)
        assert not d._validate_files()
        assert not d.report and not d.tools.picks and not d.back.isEnabled()
        assert cad.name in d.status.text() and d.generate.text() == "다시 검산"
        d.generate.click()
        finish(gui[0], d)
        assert d.folder != first and (first/"comparison.json").is_file()
        assert p.row["id"] == "S0002" and "S0006" in d.origin.text()
        assert p.plot.reading.offset == -4 and not p.detail.isChecked()
        assert p.amounts.kind.currentData() == "cut" and d.filter.currentIndex() == 1
        assert p.row["delta_fill_m2"] == pytest.approx(-.0064375)
        assert d.by_id["S0003"]["delta_fill_m3"] == pytest.approx(-.0321875)
        cad.write_bytes((case[1]/"sheets.dxf").read_bytes())
        d.start()
        finish(gui[0], d)
        assert d.filter.currentIndex() == 0 and p.row["id"] == "S0002"
        assert p.plot.reading.delta == 0 and "원판과 일치" in d.status.text()
        assert not d.tools.following.isEnabled()
        d.edit_selected()
        assert d.return_station["sheet_id"] == "S0006"
    finally:
        d.close()


def test_recheck_preserves_role_and_outside_offset(case, gui, tmp_path):
    d, _ = _check_dialog(case, gui, tmp_path)
    try:
        p = d.panel
        p.role.setCurrentIndex(1)
        p.inspect(-120.)
        d.start()
        finish(gui[0], d)
        assert p.plot.trace.role == "stripped"
        assert p.plot.reading.offset == -120 and "범위 밖" in p.diff.text()
        p.restore_line(("fill", "없어진 폐합선"), -4)
        assert p.plot.trace is None and not p.plot.reading and "다시 선택" in p.plot.message
        d.tools.pin.click()
        assert not d.tools.picks and not d.tools.pin.isChecked()
        d.save_review.click()
        assert not d.job and "선택" in d.status.text()
    finally:
        d.close()


def test_retry_after_missing_file_and_reject_other_edition(case, gui, tmp_path):
    d, cad = _check_dialog(case, gui, tmp_path)
    try:
        d.panel.after.click()
        cad.unlink()
        d.start()
        assert not d.job and not d.report
        cad.write_bytes((case[2]/"sheets.dxf").read_bytes())
        d.start()
        finish(gui[0], d)
        assert not d.report and not d.back.isEnabled() and d.panel.plot.trace is None
        cad.write_bytes(case[3].read_bytes())
        d.start()
        finish(gui[0], d)
        assert d.panel.row["id"] == "S0003" and "앞 구간 영향" in d.status.text()
    finally:
        d.close()


def test_standalone_manifest_changed_or_drawing_replaced_in_job(case, gui, tmp_path, monkeypatch):
    from kpg import sheet_dialog
    folder = copytree(case[1], tmp_path/"도면")
    drawing = tmp_path/"편집.dxf"
    drawing.write_bytes(case[3].read_bytes())
    d = sheet_dialog.SheetDialog()
    d.tabs.setCurrentIndex(1)
    d.manifest.setText(str(folder/"sheets.json"))
    d.drawing.setText(str(drawing))
    d.output.setText(str(tmp_path))
    try:
        d.start()
        finish(gui[0], d)
        d.overlay.click()
        d.table.selectRow(2)
        run = sheet_dialog._run

        def replace(*args):
            result = run(*args)
            drawing.write_bytes(b"")
            return result

        monkeypatch.setattr(sheet_dialog, "_run", replace)
        d.start()
        finish(gui[0], d)
        assert not d.report and not d.published and not d.panel.plot.trace
        drawing.write_bytes(case[3].read_bytes())
        (folder/"sheets.json").write_bytes((case[2]/"sheets.json").read_bytes())
        d.start()
        assert not d.job and not d.report and "발행 기록" in d.status.text()
    finally:
        d.close()


def test_find_source_or_edited_and_cycle(case, gui, tmp_path):
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    d, _ = _check_dialog(case, gui, tmp_path)
    try:
        t = d.tools
        for query, target in (("80", "S0004"), ("원 S0006", "S0002"), ("S0003", "S0003"),
                              ("40 직후", "S0002"), ("40 직전", "S0002")):
            t.find.setText(query)
            QTest.keyClick(t.find, Qt.Key_Return)
            assert d.panel.row["id"] == target and d.return_station is None
        assert "없습니다" in d.status.text()
        t.following.click()
        assert d.panel.row["id"] == "S0003"
        t.following.click()
        assert d.panel.row["id"] == "S0002"
        t.previous.click()
        assert d.panel.row["id"] == "S0003" and d.filter.currentIndex() == 0
    finally:
        d.close()


def test_find_same_station_opposite_faces(case, gui, tmp_path):
    from kpg.sheet_dialog import SheetDialog
    d = SheetDialog(gui[2])
    d.connect_book(gui[2], None, selection=mass_selection.link(gui[2].edition, case[2]))
    d.drawing.setText(str(case[2]/"sheets.dxf"))
    try:
        d.start()
        finish(gui[0], d)
        d.overlay.click()
        for query, face in (("40 직후", "after"), ("40", "after"), ("40.0 직전", "before")):
            d.tools.find.setText(query)
            d.tools.search()
            assert d.panel.row["face"] == face
            if query == "40":
                assert "2건" in d.status.text()
            d.start()
            finish(gui[0], d)
            assert d.panel.row["face"] == face
    finally:
        d.close()


def test_bookmarked_pdf_uses_chosen_offsets_in_station_order(case, gui, tmp_path):
    from pypdf import PdfReader
    d, _ = _check_dialog(case, gui, tmp_path)
    try:
        t, p = d.tools, d.panel
        d.scope.setCurrentIndex(2)
        d.save_review.click()
        assert not d.job and "담기" in d.status.text()
        p.after.click()
        p.inspect(-1.25)
        t.pin.click()
        p.before.click()
        p.inspect(-4.1)
        t.pin.click()
        assert t.saved.itemData(1) == "S0002" and t.pin.isChecked()
        p.inspect(-3)
        t.saved.activated.emit(1)
        assert p.plot.reading.offset == -4.1
        t.saved.activated.emit(2)
        assert p.row["id"] == "S0003" and p.plot.reading.offset == -1.25
        d.save_review.click()
        finish(gui[0], d)
        out = d.published
        pages = PdfReader(out/"review.pdf").pages
        assert len(pages) == 2
        for i, point in enumerate(("-4.100000", "-1.250000")):
            text = pages[i].extract_text()
            assert point in text and "S000"+str(i+6) in text
        t.pin.click()
        assert list(t.picks) == ["S0002"]
        d.save_review.click()
        finish(gui[0], d)
        assert d.published != out and (out/"review.pdf").exists()
        assert not (d.published/"S0003.png").exists()
    finally:
        d.close()


def test_bookmark_hold_excludes_old_geometry(case, gui, tmp_path):
    from pypdf import PdfReader
    d, cad = _check_dialog(case, gui, tmp_path)
    try:
        d.tools.pin.click()
        doc = ezdxf.readfile(cad)
        line(doc).discard_xdata("KPG_XS")
        doc.saveas(cad)
        d.start()
        finish(gui[0], d)
        assert d.panel.row["status"] == "hold" and not d.panel.plot.trace and not d.tools.picks
        d.tools.pin.click()
        d.save_review.click()
        finish(gui[0], d)
        text = PdfReader(d.published/"review.pdf").pages[0].extract_text()
        assert "S0002" in text and "-0.020000" not in text and not d.back.isEnabled()
    finally:
        d.close()
