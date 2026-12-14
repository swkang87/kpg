"""토공량조정의 편집 사본, 구간 도구와 기존 직접 입력의 대조."""
from copy import deepcopy

from openpyxl import load_workbook
import pytest

from kpg import design_road, mass_adjust, mass_exchange
from kpg.road_mass_example import example
from kpg.report import sha256

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    root = tmp_path_factory.mktemp("편집용 엑셀")
    original = example(root)
    _, result = design_road.run(original, root)
    return original, result


@pytest.fixture
def book(source, tmp_path):
    _, result = source
    data, rows = result["input"], result["sections"]
    path = mass_exchange.export(tmp_path, data, rows, "subgrade")
    return data, rows, path


def edited(path, **cells):
    copy = path.with_name("직원 수정.xlsx")
    w = load_workbook(path)
    for address, value in cells.items():
        w.active[address] = value
    w.save(copy)
    w.close()
    return copy


def test_excel_roundtrip(book, tmp_path):
    data, rows, path = book
    before = deepcopy(rows)
    assert mass_exchange.read(path, data, rows)[1] == {}
    work = edited(path, I9=0)
    key, changes, inputs = mass_exchange.read(work, data, rows)
    assert (key, changes, inputs) == ("subgrade", {5:{"subgrade":0}}, {work:sha256(work)})
    selected, total = mass_adjust.preview(data, rows, changes)
    assert rows == before and selected[4] == rows[4]
    assert selected[5]["area_m2"]["subgrade"] == 0
    assert selected[5]["raw_m2"] == rows[5]["raw_m2"]
    assert selected[6]["fill_m3"] == 0
    assert selected[6]["cumulative_m3"] == pytest.approx(rows[6]["cumulative_m3"]+8.3)
    assert selected[-1]["cumulative_m3"] == total["cumulative_m3"]
    new = mass_adjust.apply_edits(deepcopy(data), rows, changes, "측구 구간 확인")
    another = mass_exchange.export(tmp_path, new, selected, key)
    assert not mass_exchange.read(another, new, selected)[1]
    restored = mass_exchange.read(edited(another, J9="복원"), new, selected)[1]
    assert restored == {5:{"subgrade": None}}
    result, _ = mass_adjust.preview(new, selected, restored)
    for row, ref in zip(result, rows):
        for k in ("manual_m2", "area_m2", "volume_m3", "cumulative_m3"):
            assert row[k] == ref[k]


@pytest.mark.parametrize("cell, value", [
    ("I9", True), ("I9", -0.1), ("I9", "2 ㎡"), ("I9", "=0"), ("I9", "#REF!"),
    ("J9", "자동"), ("A9", "S40.5"), ("B9", 0), ("C9", "직전"), ("D9", "토사"),
    ("F9", 3), ("G9", 0), ("I3", "면적"), ("K9", 1), ("A16", 0),
    ("B1", "다른 노선"), ("C1", "soil"), ("D1", "이전 판")])
def test_bad_cell_has_address(book, cell, value):
    data, rows, path = book
    with pytest.raises(ValueError, match=cell):
        mass_exchange.read(edited(path, **{cell:value}), data, rows)


def test_missing_or_repeated_or_conflicting(book):
    data, rows, path = book
    with pytest.raises(ValueError, match="I9.*J9"):
        mass_exchange.read(edited(path, I9=0, J9="복원"), data, rows)
    with pytest.raises(ValueError, match="계산판"):
        mass_exchange.read(path, dict(data, survey_half_m=123), rows)
    w = load_workbook(path)
    w.active.delete_rows(15)
    p = path.with_name("누락.xlsx")
    w.save(p)
    with pytest.raises(ValueError, match="A15"):
        mass_exchange.read(p, data, rows)
    w.active.insert_rows(8)
    w.save(p)
    with pytest.raises(ValueError, match="A8"):
        mass_exchange.read(p, data, rows)
    p.write_bytes(b"broken")
    with pytest.raises(ValueError, match="엑셀"):
        mass_exchange.read(p, data, rows)


def test_adjacent_rows_and_missing_factors(book):
    data, rows, path = book
    chosen = mass_exchange.read(edited(path, I9=0, I10=2), data, rows)[1]
    revised, _ = mass_adjust.preview(data, rows, chosen)
    assert revised[6]["fill_m3"] == 10 and revised[7]["fill_m3"] == 10
    assert revised[5]["length_m"] == 0 and revised[5]["fill_m3"] == 0
    test = deepcopy(data)
    for name in ("factors", "loose_factors"):
        test["policy"].pop(name, None)
    revised, total = mass_adjust.preview(test, rows, chosen)
    assert total["cumulative_m3"] is None and revised[6]["cumulative_m3"] is None


@pytest.fixture
def editor(source, tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from kpg.road_mass_dialog import MassDialog
    from kpg.mass_adjust_dialog import Adjustment
    app = QApplication.instance() or QApplication([])
    path, result = source
    q = MassDialog(None, path, tmp_path, result)
    q.section.setCurrentIndex(5)
    d = Adjustment(q)
    d.show()
    app.processEvents()
    yield d
    d.close()
    q.close()
    app.processEvents()


def test_excel_gui_save_and_compare(editor, book, tmp_path):
    from PySide6.QtCore import Qt
    d = editor
    data, rows, path = book
    d.load(edited(path, I9=0, I10=2))
    assert d.keys == [5,6] and not d.chosen and not d.apply.isEnabled()
    assert "-8.300" in d.detail.text()
    d.check_all(True)
    assert d.after[6]["fill_m3"] == 10
    d.table.item(1,0).setCheckState(Qt.Unchecked)
    assert d.after[6]["fill_m3"] == 0
    d.apply.click()
    assert not d.editor.saved and "사유" in d.status.text()
    d.note.setText("직후 노상 검산")
    d.apply.click()
    assert d.result() and d.editor.saved
    _, result = design_road.run(d.editor.saved, tmp_path)
    assert result["sections"][5]["note"] == "직후 노상 검산"
    for new, actual in zip(d.after, result["sections"], strict=True):
        for k in ("volume_m3", "cumulative_m3", "manual_m2", "area_m2"):
            assert new[k] == actual[k]


def test_stale_excel_and_cancel(editor, book):
    d = editor
    data, rows, path = book
    work = edited(path, I9=0)
    d.load(work)
    d.check_all(True)
    d.note.setText("사본 변경 시험")
    work.write_bytes(path.read_bytes())
    d.apply.click()
    assert not d.editor.saved and "원본" in d.status.text()
    d.load(edited(path, I9="=0"))
    assert "I9" in d.status.text() and not d.apply.isEnabled() and not d.keys
    d.load(edited(path, I9=0))
    d.check_all(True)
    d.reject()
    assert not d.editor.saved and d.editor.rows[5]["manual_m2"] == {}


def test_dialog_workflow(editor, book, monkeypatch):
    d = editor
    q = d.editor
    work = edited(book[2], I10=0)
    def finish(other):
        other.load(work)
        other.check_all(True)
        other.note.setText("검토 완료")
        other.save()
        return other.result()
    monkeypatch.setattr(type(d), "exec", finish)
    q.adjust()
    assert q.saved and q.saved_index == 5 and q.result()


def test_ranges_before_after_and_restore(book):
    data, rows, _ = book
    change = mass_adjust.range_changes(rows, 4, 5, "zero", "subgrade")
    assert change == {4:{"subgrade":0}, 5:{"subgrade":0}}
    new, _ = mass_adjust.preview(data, rows, change)
    assert rows[4]["fill_m3"]-new[4]["fill_m3"] == pytest.approx(7.75)
    assert new[5]["fill_m3"] == 0 and new[6]["fill_m3"] == 0
    recover = mass_adjust.range_changes(new, 5, 6, "clear", "subgrade")
    assert recover == {5:{"subgrade":None}}
    after, _ = mass_adjust.preview(data, new, recover)
    assert after[4]["manual_m2"]["subgrade"] == 0 and after[6]["fill_m3"] == 8.3
    assert not mass_adjust.range_changes(new, 4, 5, "zero", "subgrade")
    with pytest.raises(ValueError, match="순서"):
        mass_adjust.range_changes(rows, 5, 4, "swap", "soil", "subgrade")


def test_material_operations(book):
    data, rows, _ = book
    swapped = mass_adjust.range_changes(rows, 6, 7, "swap", "soil", "ripping")
    assert swapped[6] == {"soil":0, "ripping":4.11}
    revised, _ = mass_adjust.preview(data, rows, swapped)
    assert revised[7]["area_m2"]["soil"] == .56
    assert revised[7]["cut_m3"] == rows[7]["cut_m3"]
    assert revised[7]["converted_m3"] != rows[7]["converted_m3"]
    for op, val in [("add",10.39), ("subtract",9.27)]:
        patch = mass_adjust.range_changes(rows, 7, 7, op, "soil", "ripping", "blasting")
        assert patch == {7:{"blasting":val}}
    with pytest.raises(ValueError, match="STA 50"):
        mass_adjust.range_changes(rows, 5, 7, "subtract", "ripping", "soil", "blasting")
    with pytest.raises(ValueError, match="서로 다른"):
        mass_adjust.range_changes(rows, 7, 7, "add", "soil", "ripping", "soil")


def test_group_gui(editor):
    d = editor
    d.tabs.setCurrentIndex(1)
    d.first.setCurrentIndex(d.first.findData("subgrade"))
    d.start.setCurrentIndex(4)
    d.propose()
    assert d.keys == [4,5] and not d.apply.isEnabled()
    d.check_all(True)
    assert d.apply.isEnabled()
    d.end.setCurrentIndex(4)
    assert not d.apply.isEnabled() and not d.keys
    d.propose()
    d.check_all(True)
    assert d.after[4]["area_m2"]["subgrade"] == 0
    assert d.after[5]["area_m2"]["subgrade"] == 1.66
    d.tabs.setCurrentIndex(0)
    assert not d.keys and not d.apply.isEnabled()
