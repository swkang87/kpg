"""64차 토적표, 실좌표·종횡단 도서, 다음 날 사본 대조와 편집 복귀."""
import json
from pathlib import Path
from shutil import copytree

import ezdxf
from openpyxl import load_workbook
import pytest

from designcore.alignment import build_road_alignment
from designcore.road_plan import geometry
from kpg import design_road, design_sheets, road_sheets, sheet_template
from kpg.design_task import _save
from kpg.report import sha256
from kpg.road_drawing_changes import _read
from kpg.road_mass_example import example
from kpg.road_profile_sheets import _radius

pytestmark = pytest.mark.unit


def read(p):
    return json.loads(p.read_bytes())


@pytest.fixture(scope="module")
def case(tmp_path_factory):
    pytest.importorskip("PySide6")
    root = tmp_path_factory.mktemp("공종별 도로")
    original = example(root)
    folder, result = design_road.run(original, root)
    book, report = road_sheets.run(folder/"input/project.json", root)
    return folder, result, book, report


def test_station_index(case, tmp_path):
    _, result, book, report = case
    assert not report["issues"]
    assert _read(book/"road_sheets.json") == read(book/"road_sheets.json")
    rows = report["stations"]
    before, after = rows[4:6]
    assert before["section_page"] == after["section_page"]
    assert before["section_box"] != after["section_box"]
    assert before["right_edge_m"] == 3.5 and after["right_edge_m"] == 4.5
    assert after["left_toe_n_m"] > 0 > after["right_toe_n_m"]
    assert after["ledger"]["geometry_fill_m2"] == pytest.approx(1.656121709532)
    assert after["fill_m2"] == 1.66 and after["length_m"] == after["fill_m3"] == 0
    assert all(r["plan_pages"] and r["profile_pages"] and r["section_page"] for r in rows)
    d = book/"sections"
    section = read(d/"sheets.json")
    assert {"bottom", "ripping", "blasting", "ground", "stripped", "design"} <= set(section["sections"][5]["entities"])
    output, check = design_sheets.check(d/"sheets.json", d/"sheets.dxf", tmp_path)
    assert not check["issues"] and all(r["status"] == "same" for r in check["rows"])
    assert check["rows"][1]["adopted_fill_m3"] == result["sections"][1]["fill_m3"]
    assert check["rows"][1]["fill_m3"] != check["rows"][1]["adopted_fill_m3"]
    assert "원판 공종 채택" in (output/"comparison.csv").read_text(encoding="utf-8-sig")
    x = load_workbook(book/"earthwork.xlsx", data_only=True)
    assert x["단면적"]["A9"].value == 40 and x["단면적"]["A9"].hyperlink
    assert x["도면 찾기"]["B9"].value == after["sheet_label"]
    assert x["도면 찾기"]["H9"].value == 1.66
    assert x["도면 찾기"]["D9"].value.endswith("횡단 003")
    x.close()


@pytest.fixture(scope="module")
def flat(tmp_path_factory):
    pytest.importorskip("PySide6")
    root = tmp_path_factory.mktemp("직선 검산")
    p = example(root)
    data = read(p)
    for template in data["templates"].values():
        for side in ("left", "right"):
            for band in template[side]["bands"]:
                band["slope_pct"] = 0
    for r in data["stations"]:
        r.pop("deduction", None)
        r.pop("removal", None)
        r.pop("rock_lines", None)
    terrain = p.with_name("terrain.json")
    mesh = read(terrain)
    for point in mesh["xyz"]:
        point[2] = 101
    _save(terrain, mesh)
    _save(p, data)
    cfg = sheet_template.load()
    cfg.update(scale_x=125, scale_y=80, company="합성 도면")
    cfg["layers"].update(sheet_template.MASS_LAYERS)
    cfg["layers"]["bottom"] = dict(cfg["layers"]["bottom"], name="검산_하단")
    _save(root/"외부.json", cfg)
    book, _ = road_sheets.run(p, root, section_template=root/"외부.json")
    return book/"sections"


def change_line(source, dest, index, action):
    entry = read(source/"sheets.json")["sections"][index]
    doc = ezdxf.readfile(source/"sheets.dxf")
    shape = doc.entitydb[entry["entities"]["design"][0]]
    points = list(shape.get_points("xy"))
    if action == "lower":
        x0 = entry["origin"][0]
        mid = next(i for i, (x, _) in enumerate(points) if x == pytest.approx(x0))
        z = points[mid][1]
        # 가로 1:125, 세로 1:80에서 폭 2 m만 10 cm 낮추고 두 끝은 수직으로 닫는다.
        points[mid:mid+1] = [(x0-8, z), (x0-8, z-1.25), (x0+8, z-1.25), (x0+8, z)]
        shape.set_points(points, format="xy")
    elif action == "missing":
        shape.discard_xdata("KPG_XS")
    elif action == "handle":
        doc.modelspace().add_entity(shape.copy())
        doc.modelspace().delete_entity(shape)
    elif action == "short":
        layer = doc.entitydb[entry["entities"]["ground"][0]]
        layer.set_points([(x0, z) for x0, z in points[1:-1]], format="xy")
    doc.saveas(dest)


@pytest.mark.parametrize("index,expected", [(3, [3, 4]), (5, [6])])
def test_dxf_edited_cut(tmp_path, flat, index, expected):
    original = sha256(flat/"sheets.dxf")
    path = tmp_path/"토공선 수정.dxf"
    change_line(flat, path, index, "lower")
    saved = sha256(path)
    _, check = design_sheets.check(flat/"sheets.json", path, tmp_path)
    rows = check["rows"]
    assert [i for i, r in enumerate(rows) if r["status"] != "same"] == [index]
    assert rows[index]["delta_cut_m2"] == pytest.approx(.2)
    assert rows[index]["delta_fill_m2"] == pytest.approx(0)
    assert [i for i, r in enumerate(rows) if r["interval_status"] == "changed"] == expected
    assert all(rows[i]["delta_cut_m3"] == pytest.approx(1.) for i in expected)
    assert original == sha256(flat/"sheets.dxf") and saved == sha256(path)


@pytest.mark.parametrize("action,why", [("missing", "식별"), ("handle", "핸들"), ("short", "전체 폭")])
def test_dxf_hold(tmp_path, flat, action, why):
    path = tmp_path/"복사.dxf"
    change_line(flat, path, 5, action)
    _, check = design_sheets.check(flat/"sheets.json", path, tmp_path)
    r = check["rows"][5]
    assert r["status"] == "hold" and why in r["issue"]
    assert r["delta_cut_m2"] is None and check["rows"][6]["interval_status"] == "hold"


@pytest.mark.parametrize("side", [1, -1])
def test_spiral_cad(side):
    ips = [dict(e_m=0, n_m=0), dict(e_m=80, n_m=0, radius_m=40, spiral_a_m=20),
           dict(e_m=80, n_m=80*side)]
    line = build_road_alignment(ips, 0)
    c, = line.curves
    rows = []
    for n, s in enumerate((0., line.end_sta_m)):
        pos = line.at(s)
        rows.append(dict(sheet_id=str(n), sheet_label=str(n), face="single", axis_station_m=s,
                         e_m=pos.e_m, n_m=pos.n_m, right_e=pos.right_e, right_n=pos.right_n,
                         issue="", template="T", left_width_m=3., right_width_m=4.))
    data = geometry(rows, line, {"T": {}})
    axis = data["axis_cad"]
    assert sum(p[2] != 0 for p in axis) == 1
    assert _radius(line, c.ts_m+5) == "완화"
    for a, b in [(c.ts_m, c.bc_m), (c.ec_m, c.st_m)]:
        from shapely import LineString, Point
        curve = LineString([p[:2] for p in axis])
        for i in range(41):
            pos = line.at(a+(b-a)*i/40)
            assert curve.distance(Point(pos.e_m, pos.n_m)) <= .001


def test_no_shrink_and_layers(case, tmp_path):
    _, _, book, _ = case
    cfg = read(book/"sections/template.json")
    cfg.update(scale_x=10)
    path = tmp_path/"대축척.json"
    _save(path, cfg)
    with pytest.raises(ValueError, match="도곽"):
        road_sheets.run(book/"input/project.json", tmp_path, section_template=path)
    assert not list(tmp_path.glob("design-drawings-*"))
    cfg["layers"]["ripping"]["name"] = cfg["layers"]["design"]["name"]
    with pytest.raises(ValueError, match="중복"):
        sheet_template.validate(cfg)


def test_reopen_tampered_book(case, tmp_path):
    _, _, book, _ = case
    copy = copytree(book, tmp_path/"사본")
    path = copy/"road_sheets.sha256"
    digest = path.read_bytes()
    path.write_bytes(b"".join(line for line in digest.splitlines(True) if not line.endswith(b"earthwork.xlsx\n")))
    with pytest.raises(ValueError, match="토적표"):
        _read(copy/"road_sheets.json")
    path.write_bytes(digest)
    with (copy/"input/terrain.json").open("ab") as stream:
        stream.write(b" ")
    with pytest.raises(ValueError, match="지문"):
        _read(copy/"road_sheets.json")


def test_mass_resume_to_editor(case, tmp_path, monkeypatch):
    pytest.importorskip("qtawesome")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from kpg.mass_review_page import publish
    from kpg.road_mass_review import MassReview
    from kpg.road_sheets_dialog import RoadSheetsDialog
    from kpg.sheet_dialog import SheetDialog

    app = QApplication.instance() or QApplication([])
    _, _, book, _ = case
    copy = copytree(book, tmp_path/"도서 재개방")
    folder, record = design_road.run(copy/"input/project.json", tmp_path)
    station = record["sections"][5]
    view = MassReview(None, folder, record, station)
    view.find.setText("40")
    assert view.index == 5 and view.table.isRowHidden(6)
    book_a = RoadSheetsDialog(view)
    book_a.connect_editor(view)
    book_a.reopen(copy)
    assert book_a.tabs.currentIndex() == 2 and book_a._station()["face"] == "after"
    audit = SheetDialog(book_a)
    audit.connect_book(book_a, book_a._station())
    dxf = tmp_path/"수정 사본.dxf"
    cad = ezdxf.readfile(audit.original.with_suffix(".dxf"))
    handle, = read(audit.original)["sections"][5]["entities"]["ripping"]
    cad.entitydb[handle].translate(0, .1, 0)
    cad.saveas(dxf)
    audit.drawing.setText(str(dxf))
    audit.results[1] = design_sheets.check(audit.original, dxf, tmp_path)
    audit._display()
    audit.filter.setCurrentIndex(1)
    assert audit.model.rowCount() == 1
    assert audit.report["rows"][5]["changed_roles"] == ["ripping"]
    audit.edit_selected()
    assert audit.return_station == book_a._station()
    book_a.return_to_editor()
    assert book_a.return_index == view.index == 5
    edit = view.editor()
    assert edit.section.currentIndex() == 5
    edit.manual["subgrade"][2].setText("0")
    edit.note.setText("노상 수동 보정")
    edit.save()
    new_folder, new = design_road.run(edit.saved, tmp_path)
    second = MassReview(None, new_folder, new, station, view.edition)
    book_b = RoadSheetsDialog(second)
    book_b.connect_editor(second)
    with pytest.raises(ValueError, match="판번호"):
        book_b.reopen(copy)
    assert book_b.report is None
    assert Path(book_b.previous.text()) == copy/"road_sheets.json"
    dest, report = road_sheets.run(second.source_file, tmp_path, previous=Path(book_b.previous.text()))
    book_b.reopen(dest)
    current = book_b._active()
    assert [(r["status"], r["sheet_label"]) for r in current["changes"]] == [
        ("변경", "STA 40 직후"), ("구간 영향", "STA 50")]
    assert report["changes"][1]["delta_fill_m3"] == pytest.approx(-8.3)
    assert [r["delta_cumulative_m3"] for r in report["stations"]] == pytest.approx([0]*6 + [8.3]*6)
    assert new["sections"][5]["area_m2"]["subgrade"] == 0
    assert report["stations"][5]["design"] == station["design"]
    assert current["stations"][5]["previous"]["fill_m2"] == 1.66
    with pytest.raises(ValueError, match="다른 발행본"):
        design_sheets.check(dest/"sections/sheets.json", dxf, tmp_path)
    page = publish(tmp_path, second, 5, current)
    assert (page/"review.pdf").stat().st_size > 1000 and (page/"review.png").is_file()
    reset = second.editor()
    reset.manual["subgrade"][2].clear()
    reset.note.setText("자동값 복원")
    reset.save()
    _, restored = design_road.run(reset.saved, tmp_path)
    assert restored["summaries"] == record["summaries"]
    for w in (reset, book_b, second, edit, audit, book_a, view):
        w.close()
    app.processEvents()


def test_missing_factors_and_empty_manual(case, tmp_path, monkeypatch):
    pytest.importorskip("qtawesome")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from kpg.mass_review_page import publish
    from kpg.road_mass_review import MassReview
    from kpg.road_link import Edition
    app = QApplication.instance() or QApplication([])
    _, _, first, _ = case
    p = example(tmp_path)
    data = read(p)
    data["policy"].update(factors=None, loose_factors=None)
    data["edits"] = [dict(station_m=40, face="after", manual_m2={"subgrade": None})]
    _save(p, data)
    folder, record = design_road.run(p, tmp_path)
    book, report = road_sheets.run(p, tmp_path, previous=first/"road_sheets.json")
    assert all(r["cumulative_m3"] is None and r["delta_cumulative_m3"] is None for r in report["stations"])
    assert report["stations"][5]["station_id"] == "S40.0"
    assert report["stations"][5]["ledger"]["manual_m2"] == {}
    assert report["stations"][5]["fill_m2"] == 1.66
    view = MassReview(None, folder, record, record["sections"][5], Edition.capture(book, report))
    assert view.book and "미검토" in view.balance.text()
    assert (publish(tmp_path, view, 5, view.book)/"review.pdf").stat().st_size > 1000
    view.close()
    app.processEvents()


def test_open_from_home_without_reselecting_terrain(case, tmp_path, monkeypatch):
    import time
    pytest.importorskip("qtawesome")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from kpg.design_road_dialog import RoadDialog
    app = QApplication.instance() or QApplication([])
    _, _, first, _ = case
    opened = []
    window = RoadDialog()
    monkeypatch.setattr(window, "review", lambda: opened.append(window.edition.read()["section_id"]))
    moved = copytree(first, tmp_path/"이어 열기")
    window.resume_book(moved)
    deadline = time.monotonic()+60
    while window.job or not opened:
        assert time.monotonic() < deadline, window.notice.text()
        app.processEvents()
        time.sleep(.01)
    assert opened == [read(first/"road_sheets.json")["section_id"]]
    assert not window.ledger.isHidden() and window.folder.parent == tmp_path
    assert Path(window.project.text()) == moved/"input/project.json"
    window.close()
