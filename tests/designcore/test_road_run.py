"""새로 생성한 종횡단을 도면, 야장 재실행, 해석해와 대조한다."""
import csv
import json
from pathlib import Path
import shutil

import ezdxf
import pytest

from kpg import design_road, design_task


EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "design"


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture
def source(tmp_path):
    work = tmp_path / "설계 원본"
    work.mkdir()
    for path in EXAMPLE.glob("road*"):
        shutil.copy(path, work)
    return work / "road.json"


def update(path, **fields):
    path.write_text(json.dumps(read(path) | fields), encoding="utf-8-sig")


def test_road_replay(source, tmp_path):
    folder, record = design_road.run(source, tmp_path)
    assert record == read(folder / "road.json")
    assert record["quantity_complete"]
    points = record["sections"]
    assert len(points) == 10
    a, b = points[4:6]
    assert a["station_m"] == b["station_m"] == 60
    assert (a["face"], b["face"], b["length_m"], b["cut_m3"], b["fill_m3"]) == ("before", "after", 0, 0, 0)
    assert a["design_z_m"] == pytest.approx(50.6625)
    assert (a["design"][-1][0], b["design"][-1][0]) == (3.5, 5.)
    assert len([x for x, z in a["stripped"] if x == 2]) == 2
    assert b["ground"] == b["stripped"]
    replay, result = design_task.run(folder / "design.json", tmp_path)
    assert read(replay / "result.json") == read(folder / "result.json")
    assert read(replay / "table.json") == read(folder / "table.json")
    assert record["summaries"] == result["summaries"]
    assert len(list(csv.DictReader((folder / "profile.csv").open(encoding="utf-8-sig")))) == len(points)
    (folder / "fieldbook.csv").write_bytes(b"")
    with pytest.raises(ValueError, match="SHA-256"):
        design_task.run(folder / "design.json", tmp_path)


def dxf(source, gap=12):
    drawing = ezdxf.new("R2010")
    model = drawing.modelspace()
    model.add_line((0, 0), (20, 0), dxfattribs={"layer": "AXIS"})
    for y in (-5, 5):
        model.add_line((0, y, 12), (20, y, 12), dxfattribs={"layer": "GROUND"})
    drawing.saveas(source.parent / "plane.dxf")
    side = dict(width_m=2, slope_pct=0)
    base = dict(left=side, right=side, pavement_m=0.5)
    update(source, alignment=dict(path="plane.dxf", layer="AXIS", start_sta_m=0, station_interval_m=10),
           terrain=dict(path="plane.dxf", layer="GROUND", kind="lines", max_gap_m=gap),
           templates={"기본": base, "추가": dict(base, right=dict(width_m=3, slope_pct=0))},
           template="기본", changes=[],
           profile=[dict(station_m=0, elevation_m=11.5), dict(station_m=20, elevation_m=11.5)])


def test_dxf_plan_to_volume(source, tmp_path):
    dxf(source)
    update(source, stations=[2, 7.25, 17], overrides=[{"station_m": 7.25, "template": "추가"}])
    _, record = design_road.run(source, tmp_path)
    assert [r["cut_m2"] for r in record["sections"]] == [4, 5, 4]
    total, = record["summaries"]
    assert total["cut_m3"] == 4.5 * 15 and total["fill_m3"] == 0
    assert record["source_sha256"]["terrain"] == record["source_sha256"]["alignment"]


def test_missing_sections_do_not_publish_false_totals(source, tmp_path):
    dxf(source, gap=9)
    folder, record = design_road.run(source, tmp_path)
    assert not record["quantity_complete"] and not record["summaries"]
    assert all(s["issue"] and s["cut_m2"] is None for s in record["sections"])
    assert {p.name for p in folder.iterdir()} == {"road.dxf", "road.png", "road.json", "profile.csv"}


def test_no_interpolation_across_a_hole(source, tmp_path):
    path = source.parent / "road_points.csv"
    update(source, terrain=read(source)["terrain"] | {"breaklines": []})
    path.write_bytes(b"\n".join(row for row in path.read_bytes().splitlines() if not row.startswith(b"P3")))
    _, record = design_road.run(source, tmp_path)
    assert not record["quantity_complete"]
    by_sta = {s["station_m"]: s for s in record["sections"]}
    assert by_sta[60]["ground"] == []
    assert all(by_sta[s]["cut_m3"] is None for s in (45, 60, 75, 90))
    assert by_sta[15]["cut_m3"] > 0


def test_run_checks_changes_before_publication(source, tmp_path, monkeypatch):
    def verify(tracked):
        (source.parent / "road_points.csv").write_bytes(b"")
        design_task._verify_inputs(tracked)
    monkeypatch.setattr(design_road, "_verify_inputs", verify)
    with pytest.raises(ValueError, match="실행 중 원본"):
        design_road.run(source, tmp_path)
    assert not list(tmp_path.glob("design-road-*"))
    assert not list(tmp_path.glob(".kpg-*"))


@pytest.mark.parametrize("keys", [
    {"length_unit": "mm"}, {"profile": []}, {"template": "없음"}, {"alignment_id": "=원본"},
    {"stations": [0, 60, 60, 120]}, {"stations": [0, 90]}, {"stations": [0, 60, 130]},
    {"changes": [{"station_m": 120, "template": "일반"}]},
    {"overrides": [{"station_m": 60, "template": "일반"}]},
    {"terrain": {"kind": "checkpoint", "path": "road_points.csv"}},
    {"alignment": {"path": "road_alignment.json", "sha256": "0"*64}},
    {"unknown": True}, {"quantity_policy": {"C": -1}},
])
def test_invalid_project_is_atomic(source, tmp_path, keys):
    update(source, **keys)
    with pytest.raises(ValueError):
        design_road.run(source, tmp_path)
    assert not list(tmp_path.glob("design-road-*"))



def test_marked_distance_and_axis_location_are_distinct(source, tmp_path):
    update(source, stations=[0, 60, 120], axis_stations_m=[0.04, 59.95, 119.97])
    _, record = design_road.run(source, tmp_path)
    a, b, c, d = record["sections"]
    assert [r["axis_station_m"] for r in (a, b, c, d)] == [0.04, 59.95, 59.95, 119.97]
    assert [r["e_m"] for r in (a, b, c, d)] == [0.04, 59.95, 59.95, 119.97]
    assert [r["length_m"] for r in (a, b, c, d)] == [None, 60., 0., 60.]
    assert b["design_z_m"] == pytest.approx(50.6625)


@pytest.mark.parametrize("axis", [[0, 120], [0, 60, 60], [0, 61, 59], [0, None, 120], [0, 60, 121]])
def test_bad_axis_stations_are_never_guessed(source, tmp_path, axis):
    update(source, stations=[0, 60, 120], axis_stations_m=axis)
    with pytest.raises(ValueError):
        design_road.run(source, tmp_path)
    assert not list(tmp_path.glob("design-road-*"))
