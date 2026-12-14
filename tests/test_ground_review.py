"""111~120차. 합성 점군·현황도 대조와 블록 종단의 실제 교점."""
import csv
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest

from kpg.design_document import Document
from kpg.design_ground_stats import COLUMNS
from kpg.ground_review import GroundReview, export, independent, reference
from kpg.report import write_csv
from kpg.site_profile import Profiles, crossing, profile

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def road(tmp_path_factory):
    pytest.importorskip("laspy")
    pytest.importorskip("rasterio")
    from kpg.ground_example import example
    path = tmp_path_factory.mktemp("합성지면")
    return path, example(path/"도로")


def test_side_ditch_two_sources_and_surface_statistics(road, tmp_path):
    path, doc = road
    base = deepcopy(doc.baseline)
    engine = GroundReview(doc.terrain)
    pts, dropped = independent(path/"도로/검산.csv", doc.terrain.mesh)
    ref = reference(doc, doc.initial, doc.files["alignment"], "지형선", 3.)
    assert not dropped and len(pts) == 44
    row = base["sections"][3]
    result = engine.inspect(row, 3, ref, pts)
    assert {s[-1] for s in result["tin"]} == {"관측 격자 기반", "보간 칸 영향"}
    assert not result["blocked"]
    assert result["common_m"] == pytest.approx(6)
    assert result["tin_gap_m"] == result["dxf_gap_m"] == 0
    assert result["other"]["cut_m3"] == pytest.approx(13.8)
    assert row["cut_m3"] == pytest.approx(12.610086135)
    assert row["fill_m3"] == pytest.approx(.010086135)
    assert len(result["samples"]) == 4
    ditch = result["samples"][-1]
    assert ditch["offset_m"] == 2.25
    assert ditch["survey_step_m"] == pytest.approx(-.246)
    assert ditch["tin_step_m"] == pytest.approx(-.246)
    assert ditch["dxf_step_m"] == pytest.approx(-.006)
    paved = next(r for r in result["stats"] if r["surface"] == "포장")
    assert paved["count"] == 3
    assert paved["tin_mae_m"] == pytest.approx(0.)
    assert paved["dxf_mae_m"] == pytest.approx(.08)
    assert doc.baseline == base == doc.preview(doc.initial)
    out = tmp_path/"측선.csv"
    export(out, row, result)
    with out.open(encoding="utf-8-sig") as f:
        assert [float(r["offset_m"]) for r in csv.DictReader(f)] == [-1.25, 0., 1.75, 2.25]
    with pytest.raises(ValueError, match="측선"):
        engine.inspect(row, 2, ref, pts)


def test_gap_is_not_a_zero_observation(road):
    path, doc = road
    ref = reference(doc, doc.initial, doc.files["alignment"], "지형선", 1.)
    points, _ = independent(path/"도로/검산.csv", doc.terrain.mesh)
    row = doc.baseline["sections"][5]
    result = GroundReview(doc.terrain).inspect(row, 5, ref, points)
    assert result["common_m"] == 0
    assert result["dxf_gap_m"] == pytest.approx(6)
    assert not result["stats"] and result["other"]["cut_m3"] is None
    assert all(p["dxf_error_m"] is None for p in result["samples"])
    assert {s[-1] for s in result["tin"]} == {"관측 격자 기반"}


def test_excluded_ties_and_patch_history(tmp_path):
    path = tmp_path/"실측.csv"
    patch = dict(id="x", e_m=1, n_m=2)
    mesh = SimpleNamespace(link={"revisions": [{"patches": [patch]}]})
    pts = [dict(id=name, role=role, zone="A", e_m=e, n_m=2, z_m=30, surface="포장",
                observation_id=uid, step_id=step) for name, role, e, uid, step in (
                    ("x", "section", 0, "old", ""), ("a", "section", 1, "new", "P"),
                    ("b", "section", 2, "b", "P"), ("g", "gcp", 3, "c", ""),
                    ("d", "section", 4, "c", ""), ("e", "section", 5, "e", ""))]
    write_csv(path, COLUMNS+("observation_id",), pts)
    items, count = independent(path, mesh)
    assert count == 5 and [p["id"] for p in items] == ["e"]


def test_profiles_compare_only_same_position():
    doc = Document(Path(__file__).parents[1]/"examples/design/site.json")
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["elevation_m"] += .1
    panels = Profiles(doc, state.project)
    a, b = [r for r in doc.preview(state)["rows"] if r["station_m"] == 20]
    _, rows, old, hit = panels.at(a)
    assert hit["offset_m"] == -12
    assert hit["cut_height_m"] == pytest.approx(.894)
    assert crossing(old, 20)["cut_height_m"] == pytest.approx(.994)
    other = panels.at(b)[-1]
    assert other["offset_m"] == 11.5 and other["cut_height_m"] == pytest.approx(-1.178)
    state.project["axis"].update(start=[0, 1], end=[80, 1])
    assert not Profiles(doc, state.project).at(a)[2]


def test_triangle_no_artificial_midpoint():
    doc = Document(Path(__file__).parents[1]/"examples/design/site.json")
    axis = doc.initial.project["axis"]
    block = dict(id="A", boundary=[[10, 0], [70, 0], [10, 18]], elevation_m=49)
    rows = profile(axis, block, doc.terrain)
    assert crossing(rows, 20)["offset_m"] == pytest.approx(-6)
    assert crossing(rows, 50)["e_m"] == pytest.approx(50)
    assert crossing(rows, 60) is None
    blank = profile(axis, block, SimpleNamespace(section=lambda *args: ()))
    assert crossing(blank, 20)["cut_height_m"] is None
