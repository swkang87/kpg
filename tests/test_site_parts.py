"""단지 예제의 블록·사면·측선 대조. 기울어진 지반의 삼각형 면적은 별도로 계산한다."""
from copy import deepcopy
from pathlib import Path

from openpyxl import load_workbook
import pytest

from designcore.site_parts import compare, delta, identity
from kpg.design_document import Document, differences

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def doc():
    return Document(Path(__file__).parents[1]/"examples/design/site.json")


def raised(doc):
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["elevation_m"] += .1
    return state


def test_site_analytical_sections_and_volumes(doc):
    before, after = doc.baseline, doc.preview(raised(doc))
    r = compare(before, after)
    assert len(before["rows"]) == len(r["rows"]) == 16
    assert not r["removed"]
    assert [x["area_m2"] for x in after["summaries"]] == [660, 715]
    assert before["cut_m3"] == pytest.approx(657.0417281669131, abs=1e-8)
    assert after["cut_m3"] == pytest.approx(581.4274257097029, abs=1e-8)
    assert before["fill_m3"] == after["fill_m3"] == pytest.approx(836.3020742186678, abs=1e-8)
    group = r["blocks"]["B1"]
    assert delta(group, "cut_m3", "body") == pytest.approx(-66, abs=1e-8)
    assert sum(delta(group, "cut_m3", p) for p in ("left", "right")) == pytest.approx(-9.6143024572, abs=1e-8)
    for i in group["rows"]:
        assert i["status"] == "단면 변경"
        for item, t in ((i["old"], 0), (i, .1)):
            x = item["row"]["station_m"]
            left, right = 1.086-.004*x-t, 1.062-.004*x-t
            values = [item["parts"][p]["cut_m2"] for p in ("body", "left", "right")]
            assert values == pytest.approx([6*(left+right), left**2/1.996, right**2/2.004], abs=1e-9)
    assert all(i["status"] == "동일" for i in r["blocks"]["B2"]["rows"])
    assert [identity(i["row"])[0] for i in r["rows"] if i["row"]["station_m"] == 20] == ["B1", "B2"]


def test_moved_axis_suppresses_even_same_station_deltas(doc):
    state = deepcopy(doc.initial)
    state.project["axis"].update(start=[0, 1], end=[80, 1])
    after = doc.preview(state)
    r = compare(doc.baseline, after)
    assert not r["aligned"] and len(r["removed"]) == 16
    assert all(not i["old"] and not i["matched"] for i in r["rows"])
    assert all(i["delta_cut_m3"] is None and i["delta_cut_m2"] is None
               for i in differences(doc.baseline, after))


def test_new_line_breaks_one_interval_and_moved_edge(doc):
    state = deepcopy(doc.initial)
    state.project["axis"]["interval_m"] = 5
    state.project["blocks"][0]["boundary"][0][1] = 7
    r = compare(doc.baseline, doc.preview(state))
    by_station = {x["row"]["station_m"]: x for x in r["blocks"]["B1"]["rows"]}
    assert by_station[15]["matched"] and by_station[20]["status"] == "경계 이동"
    assert by_station[25]["status"] == "측선 추가"
    assert delta(by_station[30], "cut_m3") is None
    assert delta(by_station[30], "cut_m2") is not None


def test_next_interval_and_missing_terrain(doc):
    after = deepcopy(doc.baseline)
    after["rows"][1]["n_m"] += .1
    result = compare(doc.baseline, after)
    assert not result["rows"][1]["old"] and not result["rows"][2]["matched"]
    assert result["rows"][3]["matched"]
    after = deepcopy(doc.baseline)
    line = after["rows"][1]["ground"]
    line.insert(1, [(a+b)/2 for a, b in zip(*line[:2])])
    assert compare(doc.baseline, after)["rows"][2]["status"] == "앞 단면 영향"
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["slope"]["max_width_m"] = .2
    missing = compare(doc.baseline, doc.preview(state))["blocks"]["B1"]
    assert missing["parts"]["body"]["cut_m3"] is None
    assert missing["rows"][0]["parts"]["left"]["cut_m2"] is None
    assert "사면" in missing["rows"][0]["reason"]


def test_vertical_finish_and_mixed_cut_fill(doc):
    state = deepcopy(doc.initial)
    b = state.project["blocks"][0]
    b.pop("slope")
    b.update(elevation_m=50.034, grade_e_pct=.1, grade_n_pct=0)
    group = compare(doc.baseline, doc.preview(state))["blocks"]["B1"]
    for k in ("cut_m3", "fill_m3"):
        assert group["parts"]["body"][k] == pytest.approx(.5*6*.012*55, abs=1e-8)
        assert group["parts"]["left"][k] == group["parts"]["right"][k] == 0


def test_two_faces_and_slope_overlap(doc):
    state = deepcopy(doc.initial)
    one, two = state.project["blocks"]
    two["boundary"] = [[65, 6], [75, 6], [75, 18], [65, 18]]
    one.pop("slope")
    two.pop("slope")
    result = doc.preview(state)
    parts = compare(doc.baseline, result)
    pair = [i["row"] for i in parts["rows"] if i["row"]["station_m"] == 65]
    assert [r["face"] for r in pair] == ["before", "after"]
    assert pair[1]["cut_m3"] is None and pair[1]["length_m"] is None
    state = deepcopy(doc.initial)
    state.project["blocks"][1]["boundary"] = [[15, 1], [60, 1], [60, 5], [15, 5]]
    with pytest.raises(ValueError, match="겹칩니다"):
        doc.preview(state)


def test_discrepancy_is_not_absorbed(doc):
    wrong = deepcopy(doc.baseline)
    wrong["rows"][1]["cut_m3"] += .001
    with pytest.raises(ValueError, match="합계"):
        compare(doc.baseline, wrong)


def test_workbook_has_numeric_parts_and_distinct_units(doc, tmp_path):
    folder, report = doc.save(raised(doc), tmp_path)
    book = load_workbook(folder/report["ledger"]["path"], data_only=True)
    try:
        ws = book["블록별 토량"]
        assert ws["H3"].value == pytest.approx(-66)
        assert ws["K3"].value == pytest.approx(-75.6143024572, abs=1e-8)
        rows = book["단면별 본체와 사면"]
        assert rows["H2"].value == "전체 ㎡" and rows["M2"].value == "전체 ㎥"
        assert rows["M3"].value is None and rows["A7"].value == "S0003"
        assert rows["M7"].value == pytest.approx(sum(rows[f"{k}7"].value for k in "JKL"))
    finally:
        book.close()
