"""오프스크린 단지 설계 위젯. 합성 자료만 사용하며 창 바깥의 실행 취소·저장과 분리한다."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton

from kpg.design_site import preview
from kpg.design_site_widgets import SiteForms, SiteViews


PATH = Path(__file__).resolve().parents[2] / "examples/design/site.json"


@pytest.fixture(scope="module")
def app():
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("QT_QPA_PLATFORM", "offscreen")
        yield QApplication.instance() or QApplication([])


@pytest.fixture
def project():
    data = json.loads(PATH.read_bytes())
    data["blocks"][1].pop("slope", None)
    return data


def click(form, text):
    next(b for b in form.findChildren(QPushButton) if b.text() == text).click()


@pytest.fixture
def form(app, project):
    editor = SiteForms()
    editor.set_data(project)
    editor.resize(360, 420)
    editor.show()
    app.processEvents()
    yield editor
    editor.close()


def test_loading_and_selection_are_not_edits(form, project):
    edits, selected = [], []
    form.edited.connect(lambda: edits.append(1))
    form.blockSelected.connect(selected.append)
    project["blocks"][0].pop("grade_n_pct")
    form.set_data(project)
    assert form.values() == project
    returned = form.values()
    returned["blocks"][0]["boundary"][0][0] = -10
    assert form.values() == project
    form.select({"block_id": "B2"})
    assert not form.slope.isChecked() and not selected
    assert float(form.fields["elevation_m"].text()) == 51.2
    form.blocks.setCurrentIndex(0)
    assert selected == ["B1"] and form.slope.isChecked()
    assert form.values() == project and not edits
    assert form.width() == 360 and form.tabs.widget(0).horizontalScrollBar().maximum() == 0


def test_axis_elevation_grade_slope_and_table_keep_data_by_block(form, project):
    edits = []
    form.edited.connect(lambda: edits.append(form.values()))
    field = form.fields["elevation_m"]
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "50.875")
    QTest.keyClick(field, Qt.Key.Key_Return)
    assert len(edits) == 1
    assert edits[-1]["blocks"][0]["elevation_m"] == 50.875
    form.select({"block_id": "B2"})
    form.fields["grade_n_pct"].setText("1.23")
    form.fields["grade_n_pct"].editingFinished.emit()
    form.vertices.item(0, 0).setText("15.125")
    form.slope.setChecked(True)
    form.fields["cut_hv"].setText("1.25")
    form.fields["start_n"].setText("0.1")
    form.fields["left_m"].setText("29")
    form.fields["interval_m"].setText("5")
    form.select({"block_id": "B1"})
    data = form.values()
    assert data["blocks"][1]["boundary"][0][0] == 15.125
    assert data["blocks"][1]["grade_n_pct"] == 1.23
    assert data["blocks"][1]["slope"]["cut_hv"] == 1.25
    assert data["axis"] == {**project["axis"], "start": [0, .1], "left_m": 29, "interval_m": 5}
    assert project["blocks"][0]["elevation_m"] == 49 and "slope" not in project["blocks"][1]


def test_invalid_numeric_does_not_get_lost_when_switching_block(form):
    for value in ("", "nan", "1e900", "34층"):
        form.vertices.item(0, 0).setText(value)
        form.blocks.setCurrentIndex(1)
        with pytest.raises(ValueError, match="B1"):
            form.values()
        form.blocks.setCurrentIndex(0)
        assert form.vertices.item(0, 0).text() == value
    form.vertices.item(0, 0).setText("12.345678912345")
    assert form.values()["blocks"][0]["boundary"][0][0] == 12.345678912345


def test_block_operations_and_vertex_limits(form, project):
    click(form, "추가")
    data = form.values()
    assert len(data["blocks"]) == 3
    assert data["blocks"][2]["id"] == "B3"
    preview(PATH, data)
    click(form, "삭제")
    assert form.values() == project
    click(form, "삭제")
    click(form, "삭제")
    assert len(form.values()["blocks"]) == 1
    click(form, "복제")
    clone = form.values()["blocks"][-1]
    assert clone["slope"] == project["blocks"][0]["slope"]
    assert clone["boundary"] != project["blocks"][0]["boundary"]
    assert clone["id"] != "B1"
    form.vertices.setCurrentCell(0, 0)
    click(form, "점 삽입")
    assert form.vertices.rowCount() == 5
    click(form, "점 삭제")
    assert form.values()["blocks"][-1] == clone
    click(form, "점 삭제")
    click(form, "점 삭제")
    assert form.vertices.rowCount() == 3


@pytest.fixture
def view(app, project):
    graph = SiteViews()
    graph.resize(630, 560)
    graph.set_data(preview(PATH, project), project, 3)
    graph.show()
    app.processEvents()
    yield graph
    graph.close()


def test_graph_station_selection_drag_and_clear(app, view, project):
    selected, moved = [], []
    original = deepcopy(project)
    view.stationSelected.connect(selected.append)
    view.vertexMoved.connect(lambda *v: moved.append(v))
    left = Qt.MouseButton.LeftButton
    i = 11
    a, b = view._lines[i]
    QTest.mouseClick(view, left, pos=((a+b)/2).toPoint())
    assert selected == [i]
    name, index, pos, e, n = view._vertices[0]
    start = pos.toPoint()
    end = start + QPoint(12, -4)
    for cancel in (True, False):
        QTest.mousePress(view, left, pos=start)
        QTest.mouseMove(view, end)
        app.processEvents()
        assert not moved and view._drag
        if cancel:
            QTest.keyClick(view, Qt.Key.Key_Escape)
        QTest.mouseRelease(view, left, pos=end)
        assert len(moved) == int(not cancel)
    block, point, x, y = moved[0]
    assert (block, point) == (name, index) == ("B1", 0)
    assert (x, y) == pytest.approx((e+12/view._scale, n+4/view._scale))
    assert original == project
    view.clear()
    QTest.mouseClick(view, left, pos=start)
    assert not view._vertices and not view._lines and not view._drag
    assert not view.grab().isNull()


def test_view_renders_distinct_cut_fill_and_empty_station(view, project):
    def image():
        return view.grab().toImage()

    cut = image()
    view.select(11)
    fill = image()
    assert cut != fill
    record = preview(PATH, project)
    record["rows"][0].update(issue="관측 지반 결측", ground=[], cut_m2=None, fill_m2=None)
    view.set_data(record, project, 0)
    assert image() != cut
    view.select(-1)
    assert not image().isNull()


def test_explicit_closing_point_remains_synchronized(form, project):
    block = project["blocks"][0]
    block["boundary"].append(block["boundary"][0].copy())
    form.set_data(project)
    assert form.values() == project and form.vertices.rowCount() == 4
    form.vertices.item(0, 0).setText("9.75")
    points = form.values()["blocks"][0]["boundary"]
    assert len(points) == 5 and points[-1] == points[0] == [9.75, 6]


def test_partial_height_and_scientific_notation_are_not_reset_to_zero(form):
    for text in ("3e-989", "1_00", "  ", "NaN"):
        form.fields["elevation_m"].setText(text)
        with pytest.raises(ValueError, match="계획고"):
            form.values()
    form.fields["elevation_m"].setText("1e-2")
    assert form.values()["blocks"][0]["elevation_m"] == .01


def test_coincident_sections_cycle_and_point_click_does_not_drag(view, project):
    record = preview(PATH, project)
    record["rows"] = [record["rows"][1], deepcopy(record["rows"][1])]
    view.set_data(record, project, 0)
    view.grab()
    chosen, moved = [], []
    view.stationSelected.connect(chosen.append)
    view.vertexMoved.connect(lambda *v: moved.append(v))
    a, b = view._lines[0]
    for _ in range(2):
        QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=((a+b)/2).toPoint())
    assert chosen == [1, 0]
    QTest.mouseClick(view, Qt.MouseButton.LeftButton, pos=view._vertices[0][2].toPoint())
    assert not moved
