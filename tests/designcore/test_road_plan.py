"""같은 도로 설계판의 평면도와 횡단 좌표를 합성 자료로 검증한다."""
from itertools import pairwise
from math import dist, pi, sqrt, tan
from pathlib import Path

import ezdxf
import pytest

from designcore.road_plan import geometry
from kpg.design_document import Document
from kpg.design_dxf import load_alignment
from kpg.road_plan_world import write
from kpg.sheet_drawing import _label


pytestmark = pytest.mark.unit
EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "design"


def _case(name="trial_road"):
    doc = Document(EXAMPLES / (name+".json"))
    rows = [dict(r, sheet_label=_label(r), sheet_id=f"S{i:04d}")
            for i, r in enumerate(doc.baseline["sections"], 1)]
    return rows, doc.line, doc.initial.project["templates"]


def test_curve_dxf_preserves_arc_and_real_station_xy(tmp_path):
    rows, line, templates = _case()
    # 표기 누가거리는 평면 측선 위치와 다르고, 관측 단면 사이에 원곡선이 통째로 있다.
    first, last = rows[1], rows[-2]
    first.update(station_m=0, sheet_label="STA 0")
    plan = geometry([first, last], line, templates)
    a, b = plan["stations"]
    assert a["center"] == (10., 0.)
    assert a["left_edge"] == (10., 4.)
    assert a["right_edge"] == (10., -4.)
    assert b["right_toe"][0] > b["right_edge"][0] > b["center"][0]
    assert b["left_toe"][0] < b["left_edge"][0] < b["center"][0]
    seg, = plan["segments"]
    radius = 80/pi
    assert plan["axis_cad"][1] == pytest.approx((30, 0, tan(pi/8)))
    for p, q in pairwise(seg["axis"][1:-1]):
        assert radius-sqrt(radius**2-(dist(p, q)/2)**2) <= .001
    path = tmp_path / "도면 원위치.dxf"
    write(path, plan)
    restored = load_alignment(path, "AXIS", 10)
    assert restored.end_sta_m == pytest.approx(90)
    assert restored.curves[0].radius_m == pytest.approx(radius)
    for station in range(10, 90):
        pos, orig = restored.at(station), line.at(station)
        assert dist((pos.e_m, pos.n_m), (orig.e_m, orig.n_m)) < 1e-8
    with pytest.raises(FileExistsError):
        write(path, plan)


def test_daylight_and_surface_endpoints_from_same_rows():
    rows, line, templates = _case("road_detail")
    plan = geometry(rows, line, templates)
    for station, row in zip(plan["stations"], rows, strict=True):
        for side, index in (("left", 0), ("right", -1)):
            edge = row["surface"][index][0]
            toe = row["design"][index][0]
            assert abs(toe) > abs(edge)
            assert station[side+"_toe_m"] == toe
            for name, offset in (("_edge", edge), ("_toe", toe)):
                assert station[side+name] == (row["e_m"]+row["right_e"]*offset,
                                              row["n_m"]+row["right_n"]*offset)


def test_no_bridge_across_missing_station_or_before_after(tmp_path):
    rows, line, templates = _case("road_edit")
    i = next(i for i, r in enumerate(rows) if r["face"] == "before")
    rows[1].update(issue="사면 미교차", stripped=[])
    plan = geometry(rows, line, templates)
    assert len(plan["issues"]) == 1 and "미교차" in plan["issues"][0]
    assert plan["stations"][1]["left_toe"] is None
    paths = plan["segments"]
    assert not any(paths[i].values())
    assert paths[i-1]["right_edge"][-1] != paths[i+1]["right_edge"][0]
    assert not paths[0]["left_toe"] and not paths[1]["right_toe"]
    assert paths[2]["left_toe"] and paths[0]["right_edge"]
    path = tmp_path / "사면.dxf"
    write(path, plan)
    space = ezdxf.readfile(path).modelspace()
    assert len(space.query('LWPOLYLINE[layer=="TOE_L"]')) == len(rows)-4
    assert len(space.query('POINT[layer=="STATION"]')) == len(rows)
    assert [e.dxf.text for e in space.query("TEXT")] == [r["sheet_label"] for r in rows]


def test_no_slope_is_not_a_toe_even_if_design_and_ground_match():
    rows, line, templates = _case("road")
    rows[0]["stripped"] = rows[0]["design"]
    plan = geometry(rows, line, templates)
    assert all(not s["left_toe"] and not s["right_toe"] for s in plan["segments"])
    assert all(s["left_toe"] is None for s in plan["stations"])
    assert not plan["issues"]


def test_refuse_stale_center_or_impossible_intersection():
    rows, line, templates = _case()
    rows[1]["stripped"][0][1] += .01
    with pytest.raises(ValueError, match="지반"):
        geometry(rows, line, templates)
    rows[0]["right_n"] *= -1
    with pytest.raises(ValueError, match="방향"):
        geometry(rows, line, templates)


def test_tight_curve_holds_only_inside_path_beyond_radius():
    rows, line, templates = _case()
    first, last = rows[3], rows[7]
    for row in (first, last):
        row["stripped"][0][0] = row["design"][0][0] = -26.
    plan = geometry([first, last], line, templates)
    segment, = plan["segments"]
    assert not segment["left_toe"] and segment["right_toe"] and segment["left_edge"]
    assert "반지름" in plan["issues"][0]


def test_dxf_corner_is_preserved_between_observed_sections(tmp_path):
    source = tmp_path / "꺾인 중심선.dxf"
    doc = ezdxf.new()
    doc.modelspace().add_lwpolyline([(0, 0), (60, 0), (60, 40)])
    doc.saveas(source)
    line = load_alignment(source, "0", 0)
    rows, _, templates = _case()
    rows[-1].update(e_m=60., n_m=40.)
    plan = geometry([rows[0], rows[-1]], line, templates)
    assert plan["segments"][0]["axis"] == [(0, 0), (60, 0), (60, 40)]
    assert plan["axis_cad"] == [(0, 0, 0), (60, 0, 0), (60, 40, 0)]
