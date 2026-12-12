"""횡단 비교의 방향, 경계, 단차와 편집 화면의 정렬을 합성 입력으로 검사한다."""
from copy import deepcopy
import csv

import ezdxf
import pytest

from designcore.fieldbook import COLUMNS
from kpg.design_overlay import Comparison, draw_comparison, load_reference, signed_value
from kpg.report import write_csv


def row(at, ground=None, design=None):
    return dict(station_m=at, face="single", e_m=at, n_m=0, station_id=f"S{at}",
                ground=[[-2, 1], [3, 1]] if ground is None else ground,
                design=[[-2, 0], [3, 0]] if design is None else design)


def reference(path, rows):
    write_csv(path, COLUMNS, (
        dict(alignment_id="본선", station_id=s["station_id"], station_m=s["station_m"],
             face=s["face"], station_label="합성", line_role=role, point_seq=j+1,
             offset_m=x, elevation_m=z)
        for s in rows for role in ("ground", "design") for j, (x, z) in enumerate(s[role])))


def test_signed_step_peak_and_common_interval_in_file_and_screen(tmp_path):
    old = row(10, [[-3, 2], [1, 2], [1, 2.2], [3, 2.2]])
    new = row(10, [[-2, 2], [1, 2], [1, 1.7], [1.5, 2.2], [2, 2.2]])
    path = tmp_path / "비교.csv"
    reference(path, [old])
    compare = Comparison({"sections": [old]}, load_reference(path))
    prior, _ = compare.at(new, "본선", "before")
    data, paths = compare.at(new, "본선", "reference")
    assert prior == data
    assert data["ground_step_count"] == 1
    assert data["ground_step_offset_m"] == 1
    assert data["ground_ref_step_m"] == .2
    assert data["ground_road_step_m"] == -.3
    assert data["ground_delta_step_m"] == -.5
    assert data["ground_peak_side"] == "우측" and data["ground_peak_dz_m"] == -.5
    assert data["ground_peak_road_z_m"] == 1.7 and data["ground_peak_ref_z_m"] == 2.2
    assert data["ground_ref_left_m"] == -3 and data["ground_ref_right_m"] == 3
    assert data["area_left_m"] == -2 and data["area_right_m"] == 2
    assert paths["ground"][1:3] == [(1, 2), (1, 1.7)]
    draw_comparison(tmp_path, path, "본선", [new])
    with (tmp_path / "overlay.csv").open(encoding="utf-8-sig") as stream:
        csv_row, = csv.DictReader(stream)
    assert float(csv_row["ground_delta_step_m"]) == -.5
    doc = ezdxf.readfile(tmp_path / "overlay.dxf")
    mark, = doc.modelspace().query('LINE[layer=="최대표고차"]')
    assert mark.dxf.end.y-mark.dxf.start.y == pytest.approx(-.5)
    assert not doc.audit().errors


def test_boundary_steps_not_compared_as_interior_steps_and_missing_not_zero():
    old = row(0)
    new = row(0, [[-2, 4], [-2, 1], [3, 1], [3, -1]], [])
    new["n_m"] += .1
    comp = Comparison({"sections": [old]}, load_reference(None))
    data, paths = comp.at(new, "본선", "before")
    assert data["axis_changed"]
    assert data["ground_step_count"] == 0 and "ground_delta_step_m" not in data
    assert data["ground_peak_dz_m"] == 0
    assert "delta_cut_m2" not in data and set(paths) == {"ground", "ref_ground"}
    data, paths = comp.at(row(1), "본선", "before")
    assert not paths and "같은 측점" in data["status"]
    assert signed_value(-1e-13) == "약 0"
    assert signed_value(0.) == "+0.0000"


def test_editor_overlay_sort_and_jump(tmp_path, monkeypatch):
    pytest.importorskip("PySide6")
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from kpg.design_views import DesignViews
    from kpg.design_overlay_dialog import DifferenceDialog

    app = QApplication.instance() or QApplication([])
    view = DesignViews()
    view.resize(620, 560)
    initial = {"sections": [row(0), row(10), row(20)]}
    current = deepcopy(initial)
    current["sections"][1]["ground"] = [[-2, .6], [3, .6]]
    current["sections"][2]["design"] = []
    path = tmp_path / "기준.csv"
    reference(path, initial["sections"])
    try:
        view.set_comparison(initial)
        view.set_data(current, None, {"alignment_id": "본선"}, 0)
        view.show()
        app.processEvents()
        assert view.overlay_mode.count() == 2 and not view.ranking.isEnabled()
        view.set_comparison(initial, load_reference(path))
        view.overlay_mode.setCurrentIndex(2)
        assert view.ranking.isEnabled()
        assert len(view._cross) == 4 and not view.grab().isNull()
        d = DifferenceDialog(view._comparison, view._rows, "본선", "reference", view)
        while d.timer.isActive():
            d._read()
        assert d.model.order[0] == 1
        assert d.model.data(d.model.index(0, 2)) == "-0.4000"
        d.sorter.setCurrentIndex(d.sorter.findData(1))
        assert d.model.order[0] == 2
        d.reject()
        picked = []
        view.stationSelected.connect(picked.append)

        def choose():
            active = app.activeModalWidget()
            while active.timer.isActive():
                active._read()
            active.go.click()

        QTimer.singleShot(0, choose)
        view.ranking.click()
        assert picked == [1] and view._overlay["ground_peak_dz_m"] == -.4
        view.overlay_mode.setCurrentIndex(0)
        assert not view._overlay and not view.ranking.isEnabled()
    finally:
        view.close()
        view.deleteLater()
        app.processEvents()
