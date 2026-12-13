"""계획평면도 도곽의 실척과 장 경계, 사면 결측 표시를 대조한다."""
from pathlib import Path

import pytest

from designcore.road_plan import geometry
from kpg.config import InputError
from kpg.design_sheets import _input
from kpg.road_plan_sheets import build
from kpg.sheet_drawing import _label


pytestmark = pytest.mark.unit
CFG = dict(plan_paper="A3", plan_scale=500)


def _example(name):
    source = Path(__file__).resolve().parents[2] / "examples" / "design" / (name+".json")
    doc, state, record, _ = _input(source)
    rows = record["sections"]
    for i, row in enumerate(rows, 1):
        row.update(sheet_id=f"S{i:04d}", sheet_label=_label(row))
    return rows, geometry(rows, doc.line, state.project["templates"])


def test_true_scale_and_shared_before_after_at_page_boundary():
    rows, plan = _example("road_edit")
    issues = []
    first, last = build(rows, plan, CFG, issues)
    assert not issues
    assert first.origins[-2]["x_m"] == first.origins[-1]["x_m"]
    assert [p["station"] for p in first.origins[-2:]] == [p["station"] for p in last.origins[:2]]
    assert {p["station"] for page in (first, last) for p in page.origins} == {r["sheet_id"] for r in rows}
    for page in first, last:
        texts = [value for *_, value in page.texts]
        assert {"STA 120 직전", "STA 120 직후", "N"} <= set(texts)
        base = page.origins[0]
        for p in page.origins:
            assert p["station"] in texts
            assert p["scale_x"] == p["scale_y"] == 500
            for axis in ("x", "y"):
                key = "paper_"+axis+"_mm"
                assert p[key]-base[key] == pytest.approx(2*(p[axis+"_m"]-base[axis+"_m"]))
        assert all(15 <= x <= page.width-15 and 48 <= y <= page.height-28
                   for _, line in page.lines for x, y in line)


def test_cannot_shrink_or_skip_oversized_section_pair():
    rows, plan = _example("road")
    with pytest.raises(InputError, match="축척"):
        build(rows, plan, dict(CFG, plan_scale=50), [])


def test_no_slope_means_no_toe_lines_or_numeric_values():
    rows, plan = _example("road")
    page, = build(rows, plan, CFG, [])
    # 범례 외에는 사면 선이 없다.
    assert [key for key, _ in page.lines].count("GROUND") == 1
    assert sum(value == "-" for *_, value in page.texts) == 2*len(rows)


def test_plan_toes_at_true_scale_and_printable(tmp_path):
    rows, plan = _example("trial_road")
    issues = []
    page, = build(rows, plan, CFG, issues)
    assert not issues
    left, right = [line for layer, line in page.lines if layer == "GROUND"][1:3]
    x, y = page.origins[0]["paper_x_mm"], page.origins[0]["paper_y_mm"]
    assert left[0] == pytest.approx((x, y+10))
    assert right[0] == pytest.approx((x, y-10))
    assert any(layer == "TITLE" and len(pts) == 2 and pts[1][0]-pts[0][0] == 40 for layer, pts in page.lines)
    pytest.importorskip("PySide6")
    from kpg.civil_render import render
    assert render([page], tmp_path)["print_warnings"] == 0


def test_rounded_station_suffix_remains_on_leader_and_id_goes_in_its_own_cell():
    rows, plan = _example("road_edit")
    rows[3]["sheet_label"] = "STA 44 (S0004)"
    rows[4]["sheet_label"] = "STA 44 (S0005)"
    first, _ = build(rows, plan, CFG, [])
    labels = [value for *_, value in first.texts]
    assert {"STA 44 (S0004)", "STA 44 (S0005)", "S0004", "S0005"} <= set(labels)
    assert labels.count("44") == 2
