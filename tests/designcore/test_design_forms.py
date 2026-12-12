"""도로 입력 표의 반영 시점, 원본 보존과 오류 수정 흐름."""
import json
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
from PySide6.QtCore import QEvent, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit

from kpg.design_forms import RoadForms
from kpg.desktop_style import apply_style


@pytest.fixture
def form(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication([])
    apply_style(app)
    view = RoadForms()
    view.resize(365, 390)
    view.show()
    app.processEvents()
    yield view
    view.close()
    view.deleteLater()
    app.sendPostedEvents(view, QEvent.Type.DeferredDelete)


def sample(name="road"):
    base = Path(__file__).resolve().parents[2] / "examples" / "design"
    project = json.loads((base / (name + ".json")).read_text(encoding="utf8"))
    axis = json.loads((base / project["alignment"]["path"]).read_text(encoding="utf8"))
    return project, axis


@pytest.mark.parametrize("name", ["road", "road_detail", "road_edit"])
def test_roundtrip_and_selection_do_not_edit(form, name):
    project, axis = sample(name)
    events = []
    form.edited.connect(lambda: events.append(True))
    form.set_data(project, axis)
    for key in project["templates"]:
        form.select({"template": key})
        assert form.selector.currentText() == key
    result = form.values()
    raw = json.dumps((project, axis), sort_keys=True)
    assert json.dumps(result, sort_keys=True) == raw
    result[0]["terrain"].clear()
    result[1]["ips"].clear()
    assert form.values() == (project, axis)
    project["templates"].clear()
    axis["ips"].clear()
    assert json.dumps(form.values(), sort_keys=True) == raw
    assert not events
    assert form.minimumSizeHint().width() <= 365
    assert form.minimumSizeHint().height() <= 390


def test_dxf_read_only_keeps_paths(form):
    project, _ = sample()
    project["alignment"] = dict(path="중심선.dxf", layer="CL", reverse=True,
                                start_sta_m=0, station_interval_m=12)
    project["pavement_boundary"] = dict(path="포장경계.dxf", layer="포장", max_width_m=7)
    form.set_data(project, None)
    assert "DXF" in form.plan_note.text()
    assert not form.ips.isEnabled()
    assert form.start.isReadOnly() and form.interval.isReadOnly()
    assert form.values() == (project, None)
    form.set_data(*sample())
    assert form.ips.isEnabled() and not form.start.isReadOnly()


def test_edited_after_commit_and_preserve_invalid(form):
    form.set_data(*sample())
    seen = []
    form.edited.connect(lambda: seen.append(form.interval.text()))
    form.interval.setFocus()
    form.interval.selectAll()
    QTest.keyClicks(form.interval, "10")
    assert not seen
    QTest.keyClick(form.interval, Qt.Key.Key_Return)
    assert seen == ["10"] and form.values()[1]["station_interval_m"] == 10
    form.setCurrentIndex(1)
    table = form.profile.table
    table.setFocus()
    table.setCurrentCell(1, 2)
    table.editItem(table.item(1, 2))
    field = table.findChild(QLineEdit)
    field.selectAll()
    QTest.keyClicks(field, "bad")
    assert seen == ["10"]
    QTest.keyClick(field, Qt.Key.Key_Return)
    QApplication.processEvents()
    form.setCurrentIndex(0)
    assert seen == ["10", "10"]
    with pytest.raises(ValueError, match="2행 VCL"):
        form.values()
    table.item(1, 2).setText("")
    table.item(1, 1).setText("50.75")
    assert form.values()[0]["profile"][1] == {"station_m": 60, "elevation_m": 50.75}


def test_ip_insert_delete_and_geometry(form):
    form.set_data(*sample())
    ips = form.ips
    ips.table.setCurrentCell(0, 0)
    ips.add()
    with pytest.raises(ValueError, match="2행"):
        form.values()
    ips.table.item(1, 0).setText("60")
    ips.table.item(1, 1).setText("2")
    with pytest.raises(ValueError, match="반지름"):
        form.values()
    ips.table.item(1, 2).setText("12")
    assert form.values()[1]["ips"][1] == dict(e_m=60, n_m=2, radius_m=12)
    ips.remove()
    assert form.values() == sample()


def test_clone_paths_slopes_and_invalid_draft(form, monkeypatch):
    project, axis = sample("road_detail")
    form.set_data(project, axis)
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("두 번째", True))
    form._create(True)
    page = form.stack.currentWidget()
    page.slopes["left"][0].setChecked(False)
    page.slopes["right"][1]["fill_hv"].setText("2")
    page.removal.setChecked(False)
    page.fields["right"]["slope_pct"].setText("nan")
    form.select({"template": project["template"]})
    with pytest.raises(ValueError, match="두 번째.*우측"):
        form.values()
    form.select({"template": "두 번째"})
    assert page.fields["right"]["slope_pct"].text() == "nan"
    page.fields["right"]["slope_pct"].setText("-1.8")
    page.fields["left"]["extension_m"].clear()
    result = form.values()[0]
    clone = result["templates"]["두 번째"]
    original = project["templates"][project["template"]]
    assert result["templates"][project["template"]] == original
    assert clone["edges"]["left"] == {"path": original["edges"]["left"]["path"]}
    assert clone["edges"]["right"]["slope"]["fill_hv"] == 2
    assert "removal" not in clone and "extension_m" not in clone["left"]
    assert result["ground_features"] == project["ground_features"]


def test_new_template_and_schedule(form, monkeypatch):
    form.set_data(*sample())
    monkeypatch.setattr(QInputDialog, "getText", lambda *args: ("신설", True))
    form._create(False)
    with pytest.raises(ValueError, match="신설"):
        form.values()
    page = form.stack.currentWidget()
    for fields in page.fields.values():
        fields["width_m"].setText("2")
        fields["slope_pct"].setText("-1.5")
    page.pavement.setText("0.2")
    form.default.setCurrentText("신설")
    form.overrides.add()
    table = form.overrides.table
    table.item(0, 0).setText("60")
    with pytest.raises(ValueError, match="선택"):
        form.values()
    table.item(0, 1).setText("확폭")
    with pytest.raises(ValueError, match="중복"):
        form.values()
    form.changes.table.setCurrentCell(0, 0)
    form.changes.remove()
    result = form.values()[0]
    assert result["template"] == "신설" and not result["changes"]
    assert result["overrides"] == [dict(station_m=60, template="확폭")]
    form.overrides.remove()
    assert "overrides" not in form.values()[0]


@pytest.mark.parametrize("text", ["-1", "0", "1e309", "1e-4000", "nan", "1,2", "1_2", ""])
def test_bad_interval(form, text):
    form.set_data(*sample())
    form.interval.setText(text)
    with pytest.raises(ValueError, match="간격"):
        form.values()


def test_schedule_delegate_and_guard(form):
    project, axis = sample()
    project["stations"] = [0, 40, 60, 120]
    form.set_data(project, axis)
    form.setCurrentIndex(3)
    table = form.changes.table
    table.editItem(table.item(0, 1))
    editor = table.indexWidget(table.model().index(0, 1))
    assert editor.currentText() == "확폭"
    editor.setCurrentText("일반")
    editor.activated.emit(editor.currentIndex())
    assert form.values()[0]["changes"][0]["template"] == "일반"
    table.item(0, 0).setText("0")
    with pytest.raises(ValueError, match="시점"):
        form.values()
    table.item(0, 0).setText("50")
    with pytest.raises(ValueError, match="목록"):
        form.values()


def test_active_cell_preserved_on_tab_switch_and_reset(form):
    form.set_data(*sample())
    seen = []
    form.edited.connect(lambda: seen.append(True))
    table = form.ips.table
    table.setFocus()
    table.setCurrentCell(0, 0)
    table.editItem(table.item(0, 0))
    field = table.findChild(QLineEdit)
    field.selectAll()
    QTest.keyClicks(field, "-")
    form.setCurrentIndex(2)
    QApplication.processEvents()
    with pytest.raises(ValueError, match="1행"):
        form.values()
    form.set_data(*sample())
    assert seen == [True]
    assert form.values() == sample()


def test_preview_uses_changed_station_only_once(form):
    pytest.importorskip("scipy")
    pytest.importorskip("rasterio")
    from kpg.design_document import Document, State

    doc = Document(Path(__file__).resolve().parents[2] / "examples" / "design" / "road_edit.json")
    form.set_data(doc.initial.project, doc.initial.alignment)
    form.ips.table.item(1, 2).setText("155")
    form.profile.table.item(1, 2).setText("95")
    form.interval.setText("13")
    form.overrides.add()
    form.overrides.table.item(0, 0).setText("152")
    form.overrides.table.item(0, 1).setText("기본")
    preview = doc.preview(State(*form.values()))
    assert preview["quantity_complete"]
    actual = [(r["station_m"], r["face"], r["template"]) for r in preview["sections"]
              if r["station_m"] in (120, 152, 156)]
    assert actual == [(120, "before", "기본"), (120, "after", "확폭"),
                      (152, "single", "기본"), (156, "single", "확폭")]
