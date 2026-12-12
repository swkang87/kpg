"""설계 변경판의 독립 재계산, 구간별 수량 비교와 원본 보존."""
from copy import deepcopy
import csv
import json
from pathlib import Path
import shutil

import ezdxf
import pytest

pytest.importorskip("scipy")
from kpg import design_road
from kpg.design_document import Document, differences
from kpg.report import sha256

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "design"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture
def road(tmp_path):
    for path in EXAMPLE.glob("road_edit*"):
        shutil.copyfile(path, tmp_path / path.name)
    return tmp_path / "road_edit.json"


def test_change_then_reopen_standalone_copy(road, tmp_path):
    data = read(road)
    data.update(scenario_role="reproduction", quantity_policy={"transition_mode": "existing_only"},
                geometry_checks=[dict(kind="radius", alignment_id="본선", station_id="S0",
                                      design_speed_kmh=60, max_superelevation_pct=6, radius_m=160)])
    road.write_text(json.dumps(data), encoding="utf-8")
    doc = Document(road)
    s = deepcopy(doc.initial)
    s.alignment["ips"][1]["radius_m"] = 180
    result = doc.preview(s)
    assert result["cut_m3"] == pytest.approx(466.905341)
    assert result["fill_m3"] == pytest.approx(583.126942)
    root, report = doc.save(s, tmp_path)
    assert report["geometry_checks_reset"]
    assert report["cut_m3"]["delta"] == pytest.approx(5.498275)
    assert read(root/"changes.json") == report
    assert (root/"output"/"earthwork.xlsx").is_file()
    for original, digest in doc.tracked.items():
        assert sha256(original) == digest
        original.unlink()
    moved = root.rename(tmp_path/"새 판")
    saved = Document(moved/"input"/"road.json")
    assert saved.baseline == result
    assert "geometry_checks" not in saved.initial.project
    assert saved.initial.project["scenario_role"] == "alternative"
    assert saved.initial.project["base_revision"] == "E01"
    assert saved.initial.project["revision"] != "E01"
    assert saved.initial.project["terrain"]["sha256"] == sha256(moved/"input"/"terrain.csv")
    with (moved/"changes.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert [r["face"] for r in rows if float(r["station_m"]) == 120] == ["before", "after"]
    assert {"삭제", "추가", "구간 변경", "대응"} <= {r["status"] for r in rows}
    assert all(not r["delta_cut_m3"] for r in rows if r["status"] != "대응")


def test_site_block_volume_and_vertical_order(tmp_path):
    doc = Document(EXAMPLE/"site.json")
    s = deepcopy(doc.initial)
    s.project["blocks"][0]["elevation_m"] += .2
    root, report = doc.save(s, tmp_path)
    assert report["cut_m3"]["delta"] == pytest.approx(-150.12860)
    assert report["fill_m3"]["delta"] == 0
    after = Document(root/"input"/"site.json")
    assert len(after.baseline["rows"]) == 16
    changes = list(differences(doc.baseline, after.baseline))
    assert [r["block_id"] for r in changes] == ["B1"]*8+["B2"]*8
    assert all(r["delta_fill_m3"] in (None, 0) for r in changes)
    assert read(root/"output"/"site.json")["rows"] == after.baseline["rows"]


def test_partial_road_does_not_publish_totals(road, tmp_path):
    doc = Document(road)
    s = deepcopy(doc.initial)
    s.project["templates"]["확폭"]["edges"]["right"]["slope"]["max_width_m"] = .01
    result = doc.preview(s)
    assert not result["quantity_complete"] and result["cut_m3"] is None
    folder, report = doc.save(s, tmp_path)
    assert report["fill_m3"]["delta"] is None
    assert not (folder/"output"/"earthwork.xlsx").exists()
    assert any(r["issue"] for r in result["sections"])


def test_dxf_remains_source_and_reopens(tmp_path):
    data = read(EXAMPLE/"road.json")
    shutil.copyfile(EXAMPLE/"road_points.csv", tmp_path/"road_points.csv")
    cad = ezdxf.new()
    cad.modelspace().add_lwpolyline([(0, 0), (120, 0)], dxfattribs={"layer": "BASE"})
    cad.saveas(tmp_path/"plan.DXF")
    data["alignment"] = dict(path="plan.DXF", start_sta_m=0, station_interval_m=15, layer="BASE")
    path = tmp_path/"road.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    doc = Document(path)
    assert doc.initial.alignment is None
    s = deepcopy(doc.initial)
    s.project["profile"][0]["elevation_m"] += .2
    root, _ = doc.save(s, tmp_path)
    assert sha256(root/"input"/"alignment.dxf") == sha256(tmp_path/"plan.DXF")
    assert Document(root/"input"/"road.json").baseline == doc.preview(s)


@pytest.mark.parametrize("filename", ["road_edit.json","road_edit_alignment.json","road_edit_points.csv"])
def test_external_edit_stops_calculation(road, filename, tmp_path):
    doc = Document(road)
    with (tmp_path/filename).open("ab") as f:
        f.write(b" ")
    with pytest.raises(ValueError, match="원본"):
        doc.save(doc.initial, tmp_path)
    assert not list(tmp_path.glob("design-edit-*"))


def test_failed_recalculation_not_published(road, tmp_path, monkeypatch):
    doc = Document(road)
    run = design_road.run

    def wrong(*args):
        path, record = run(*args)
        record["sections"][3]["cut_m2"] += 1
        return path, record

    monkeypatch.setattr(design_road, "run", wrong)
    with pytest.raises(ValueError, match="재계산"):
        doc.save(doc.initial, tmp_path)
    assert not list(tmp_path.glob("design-edit-*"))
    assert not list(tmp_path.glob(".kpg-*"))


def test_cached_terrain_cannot_be_relabelled(road):
    doc = Document(road)
    s = deepcopy(doc.initial)
    s.project["terrain"]["max_edge_m"] = 1
    with pytest.raises(ValueError, match="다시"):
        doc.preview(s)
