"""합성 도로의 실제 횡단 결과에서 화면 선택·정정·재개와 원본 보호를 검사한다."""
from concurrent.futures import CancelledError
from shutil import copytree
from time import monotonic, sleep

import ezdxf
import pytest

pytest.importorskip("PySide6")
pytest.importorskip("qtawesome")
pytest.importorskip("rasterio")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from examples.civil_demo import generate
from kpg import evidence, feature_dialog, field_tasks, road_features
from kpg.feature_dialog_chart import SectionChart


@pytest.fixture(scope="module")
def cad(tmp_path_factory):
    root = tmp_path_factory.mktemp("road-demo")
    files = generate(root / "합성 도로")
    return field_tasks.execute("cad-sheets", root, inputs={"source": files / "도로.yaml"}, options={})


@pytest.fixture
def inputs(cad, tmp_path):
    source = copytree(cad, tmp_path / "종횡단 도면")
    result = field_tasks.execute("road-features", tmp_path, inputs={"source": source}, options={})
    return source, result


def wait(d):
    deadline = monotonic()+60
    while d.job:
        QApplication.processEvents()
        sleep(.01)
        assert monotonic() < deadline
    QApplication.processEvents()


@pytest.fixture
def open_dialog(monkeypatch):
    app = QApplication.instance() or QApplication([])
    errors, windows = [], []
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: errors.append(args[2]))
    monkeypatch.setattr(QMessageBox, "question", lambda *args: QMessageBox.Yes)

    def start(folder, *, success=True):
        d = feature_dialog.FeatureDialog(None, folder)
        windows.append(d)
        d.show()
        d.activateWindow()
        wait(d)
        if success:
            assert d.session and not errors and d.isVisible()
        return d, errors

    yield start
    for d in windows:
        wait(d)
        d.close()
        d.deleteLater()
    app.processEvents()


def choose(d, side, kind):
    index = next(i for i, row in enumerate(d.rows) if row["side"] == side and row["kind"] == kind)
    d.chart.repaint()
    badge = next(pos for i, pos, point in d.chart.markers if i == index)
    QTest.mouseClick(d.chart, Qt.LeftButton, pos=badge.toPoint())
    assert d.table.currentRow() == d.index == index
    return d.rows[index]


def test_review_real_section_click_save_resume(inputs, open_dialog, tmp_path, monkeypatch):
    source, folder = inputs
    original = evidence.verify_result(folder)
    survey = evidence.verify_result(source)
    d, errors = open_dialog(folder)
    assert not d.save.isEnabled()
    top = choose(d, "L", "curb_top")
    d.approve.click()
    assert d.edits[top["id"]]["decision"] == "approve"
    assert not d.session.edits
    bottom = choose(d, "L", "curb_bottom")
    d.exclude.click()
    edge = choose(d, "L", "edge")
    assert bottom["offset_m"] == edge["offset_m"] and d.reset.isEnabled() is False
    d.correct.click()
    assert not d.navigation.isEnabled() and not d.save.isEnabled()
    z = round(edge["elevation_m"]+.07, 3)
    d.elevation.setText(str(z))
    d.commit.click()
    assert d.edits[edge["id"]]["elevation_m"] == z
    assert d.table.item(d.index, 5).text() == "정정 승인"
    d.next_unreviewed.click()
    assert d.rows[d.index]["id"] not in d.edits
    d.following.click()
    following = choose(d, "L", "curb_top")
    d.approve.click()
    d.undo.click()
    QTest.keyClick(d, Qt.Key_Z, Qt.ControlModifier)
    assert d.rows[d.index] == edge and edge["id"] not in d.edits
    QTest.keyClick(d, Qt.Key_Y, Qt.ControlModifier)
    d.redo.click()
    assert d.rows[d.index] == following
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    d.save.click()
    wait(d)
    assert not errors and d.output and d.output.parent == tmp_path and d.output != folder
    doc = ezdxf.readfile(d.output / "feature_approved.dxf")
    assert not doc.audit().errors
    assert len(doc.modelspace().query("POINT")) == 3
    assert len(doc.modelspace().query("POLYLINE")) == 1
    assert any(point.dxf.location.z == z for point in doc.modelspace().query("POINT"))
    again, _ = open_dialog(d.output)
    assert again.edits == d.edits and not again.save.isEnabled()
    choose(again, "L", "edge")
    assert float(again.elevation.text()) == z
    again.reset.click()
    assert again.save.isEnabled() and edge["id"] not in again.edits
    again.undo.click()
    assert not again.save.isEnabled()
    assert evidence.verify_result(folder) == original
    assert evidence.verify_result(source) == survey


def test_correction_limits_and_snap(inputs, open_dialog):
    _, folder = inputs
    d, errors = open_dialog(folder)
    row = choose(d, "R", "ditch")
    d.correct.click()
    for offset in ("nan", "inf", "숫자 아님", str(row["offset_m"]+2), str(-row["offset_m"])):
        d.offset.setText(offset)
        d.commit.click()
        assert d.correct.isChecked() and not d.edits
    QTest.keyClick(d.offset, Qt.Key_Escape)
    assert not d.correct.isChecked() and d.isVisible()
    assert float(d.offset.text()) == row["offset_m"]
    d.correct.click()
    profile = d.session.profiles[row["station"]]
    point = next(p for p in profile if .03 < p[0]-row["offset_m"] < .25)
    QTest.mouseClick(d.chart, Qt.LeftButton, pos=d.chart.screen(*point).toPoint())
    assert (float(d.offset.text()), float(d.elevation.text())) == point
    d.commit.click()
    assert not errors and d.edits[row["id"]] == dict(decision="correct", offset_m=point[0], elevation_m=point[1])
    d.approve.click()
    assert d.edits[row["id"]] == {"decision": "approve"}


def test_moved_input_and_save_exclusion_only(inputs, open_dialog, tmp_path, monkeypatch):
    source, result = inputs
    moved = source.rename(tmp_path / "새 위치")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(moved))
    d, errors = open_dialog(result)
    assert d.session.source == moved.resolve()
    d.exclude.click()
    d.save.click()
    assert d.output is None and "바깥" in d.note.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    d.save.click()
    wait(d)
    assert not errors and d.output and (d.output / "feature_review.csv").exists()
    assert not (d.output / "feature_approved.dxf").exists()
    assert road_features.open_result(d.output).edits == d.edits


@pytest.mark.parametrize("source_changed", [False, True])
def test_tampered_data_blocks_save_and_preserves_decisions(inputs, open_dialog, monkeypatch, tmp_path, source_changed):
    source, result = inputs
    d, errors = open_dialog(result)
    d.approve.click()
    path = source / "section_profile.csv" if source_changed else result / "feature_review.csv"
    path.write_bytes(b"tampered")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(tmp_path))
    d.save.click()
    wait(d)
    assert errors and d.output is None and d.edits and d.save.isEnabled()
    assert set(tmp_path.iterdir()) == {source, result}


def test_cancel_keeps_decisions(inputs, open_dialog, monkeypatch, tmp_path):
    def cancelled(*args, cancel):
        assert cancel.wait(10)
        raise CancelledError()

    d, errors = open_dialog(inputs[1])
    monkeypatch.setattr(road_features, "rebuild", cancelled)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a: str(tmp_path))
    d.approve.click()
    d.save.click()
    d.stop.click()
    wait(d)
    assert not errors and d.edits and d.isVisible() and d.output is None and d.save.isEnabled()


def test_no_candidates_and_gap_display(cad, tmp_path, open_dialog):
    result = field_tasks.execute("road-features", tmp_path, inputs={"source": cad}, options={"start": 1000})
    d, _ = open_dialog(result)
    assert not d.approve.isEnabled() and not d.next_unreviewed.isEnabled() and not d.save.isEnabled()
    assert not d.rows and d.chart.profile.size
    chart = SectionChart()
    chart.resize(800, 300)
    chart.set_section([(-2., 4.), (-1.9, 4.), (1., 4.), (1.1, 4.)], .2, [], {})
    assert chart.breaks.tolist() == [2]
    chart.grab()
    assert chart._nearest(chart.screen(-.7, 4.)) is None
    chart.set_section([], .2, [], {})
    assert not chart.grab().isNull()
    chart.close()


def test_step_reselects_same_feature_and_refuses_inverted_curb(inputs, open_dialog):
    d, errors = open_dialog(inputs[1])
    choose(d, "L", "curb_top")
    QTest.keyClick(d.table, Qt.Key_PageDown)
    assert d.station.currentIndex() == 1
    current = d.rows[d.index]
    assert current["kind"] == "curb_top" and current["side"] == "L"
    d.approve.click()
    bottom = choose(d, "L", "curb_bottom")
    d.correct.click()
    d.elevation.setText(str(current["elevation_m"]+.05))
    assert d.chart.draft[1] == current["elevation_m"]+.05
    assert not d.chart.grab().isNull()
    d.commit.click()
    assert not errors and "상단" in d.note.text() and bottom["id"] not in d.edits
    d.discard.click()
    assert d.chart.draft is None and d.rows[d.index] == bottom


def test_missing_source_cancel_or_reject_wrong_folder(inputs, tmp_path, monkeypatch, open_dialog):
    source, folder = inputs
    source.rename(tmp_path / "이동")
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: "")
    d, errors = open_dialog(folder, success=False)
    assert not errors and not d.isVisible() and d.output is None
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *args: str(folder))
    other, errors = open_dialog(folder, success=False)
    assert errors and not other.isVisible() and other.output is None
