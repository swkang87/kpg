"""편집 수량 경고. 도로·단지 사업자료는 저장소의 합성 예제만 사용한다."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from designcore.quantity_warnings import scan, validate_limits

pytestmark = pytest.mark.unit
_EXAMPLES = Path(__file__).resolve().parents[1] / "examples/design"


def _row(s, length, cut, volume, face="single", **extra):
    return dict(station_m=s, face=face, length_m=length, cut_m2=cut,
                fill_m2=1, cut_m3=volume, fill_m3=length, issue="", **extra)


def _road():
    return dict(sections=[_row(0, None, 2, None),
                          _row(3, 3, 4, 9, "before"),
                          _row(3, 0, 20, 0, "after"),
                          _row(4, 1, 20, 20)],
                cut_m3=29, fill_m3=4, quantity_complete=True)


def _codes(record, limits=None):
    findings = scan(record, limits)
    assert [w["index"] for w in findings] == sorted(w["index"] for w in findings)
    for warning in findings:
        assert warning["message"].encode("cp949")
    return [(w["index"], w["code"]) for w in findings]


def test_limits_are_opt_in_strict_and_do_not_mutate_the_record():
    record = _road()
    before = deepcopy(record)
    assert validate_limits(None) == validate_limits({}) == {}
    assert not scan(record)
    limits = {"max_gap_m": 3, "area_jump_m2": 2, "cut_m3": 20, "fill_m3": 3}
    assert not scan(record, limits)
    assert _codes(record, {"area_jump_m2": 1.9}) == [(1, "area_jump_m2")]
    assert _codes(record, {"max_gap_m": 2, "fill_m3": 2, "cut_m3": 9}) == [
        (1, "max_gap_m"), (1, "fill_m3"), (3, "cut_m3")]
    assert record == before


def test_area_jump_is_absolute_and_respects_decimal_equality():
    rows = [_row(5.1, None, .4, None), _row(5.4, .3, .3, .105)]
    rows[1].update(fill_m2=4, fill_m3=.75)
    record = dict(sections=rows)
    assert _codes(record, {"max_gap_m": .3, "area_jump_m2": .1}) == [(1, "area_jump_m2")]
    assert "성토" in scan(record, {"area_jump_m2": .1})[0]["message"]
    assert len(scan(record, {"area_jump_m2": .09})) == 2


@pytest.mark.parametrize("limits", [[], 0, {"wrong": 1}, {"max_gap_m": True}, {"area_jump_m2": 0},
                                   {"fill_m3": -1}, {"cut_m3": "1"}, {"cut_m3": float("nan")},
                                   {"max_gap_m": float("inf")}, {"max_gap_m": None}])
def test_invalid_limits(limits):
    with pytest.raises(ValueError):
        validate_limits(limits)
    with pytest.raises(ValueError):
        scan(_road(), limits)


@pytest.mark.parametrize("index, change, code", [
    (0, dict(length_m=0), "length"), (0, dict(cut_m3=0), "arithmetic"),
    (1, dict(cut_m3=None), "missing"), (1, dict(fill_m3=2), "arithmetic"),
    (2, dict(length_m=.1), "length"), (2, dict(cut_m3=.01), "arithmetic"),
    (2, dict(face="single"), "face"), (2, dict(station_m=3.1), "station"),
    (2, dict(station_id="다른 번호"), "face"), (3, dict(face="before"), "face"),
    (3, dict(cut_m2=-.5), "negative"), (3, dict(fill_m3=-.1), "negative"),
    (3, dict(length_m=-1), "negative"), (3, dict(cut_m2=float("nan")), "missing"),
    (3, dict(station_m=None), "station"), (3, dict(station_m=2), "station"),
    (1, dict(ground=[]), "missing"), (3, dict(stripped=[]), "missing"),
])
def test_bad_interval_inputs(index, change, code):
    record = _road()
    record["sections"][index].update(change)
    assert (index, code) in _codes(record)


def test_gap_is_one_missing_section_not_three_faulty_intervals():
    rows = [_row(0, None, 2, None), _row(1, 1, None, None),
            _row(2, 1, 8, None), _row(3, 1, 8, 8)]
    rows[1].update(fill_m2=None, fill_m3=None, issue="미산정 — 지반 자료 없음")
    rows[2]["fill_m3"] = None
    result = dict(sections=rows, quantity_complete=False, cut_m3=None, fill_m3=None)
    assert _codes(result, {"area_jump_m2": 1}) == [(1, "missing")]
    assert "지반 자료 없음" in scan(result)[0]["message"]
    rows[2]["cut_m3"] = 0
    assert (2, "arithmetic") in _codes(result)


def test_station_list_is_explicit_not_a_regular_grid():
    result = _road()
    result["input"] = {"stations": [0, 1.1, 3, 4], "changes": [{"station_m": 3}]}
    assert _codes(result) == [(1, "expected_station")]
    result["input"] = {"changes": [{"station_m": 2}]}
    assert _codes(result) == [(1, "expected_station")]
    result["input"] = {"changes": [{"station_m": 4}]}
    assert _codes(result) == [(3, "face")]


def test_site_starts_each_block_independently_and_detects_internal_gaps():
    rows = [_row(1, None, 2, None, "after", block_id="A"),
            _row(3, 2, 2, 4, "before", block_id="A"),
            _row(2, None, 20, None, "after", block_id="B"),
            _row(3, 1, 20, 20, "before", block_id="B")]
    record = dict(rows=rows, cut_m3=24, fill_m3=3, quantity_complete=True)
    assert not scan(record, {"area_jump_m2": 1})
    record.update(stations_m=[0, 1, 2, 3, 4])
    assert _codes(record) == [(1, "expected_station")]
    record["cut_m3"] = 25
    rows[3]["cumulative_cut_m3"] = 24
    assert (3, "total") in _codes(record)
    assert (3, "arithmetic") in _codes(record)


@pytest.mark.parametrize("name", ["road", "road_detail", "site"])
def test_document_preview_and_saved_result_match(tmp_path, name, monkeypatch):
    from kpg import design_road_drawing, design_site
    from kpg.design_document import Document

    monkeypatch.setattr(design_road_drawing, "draw", lambda *args: None)
    monkeypatch.setattr(design_site, "_draw", lambda *args: None)
    doc = Document(_EXAMPLES / (name+".json"))
    view = doc.preview(doc.initial)
    assert not scan(view)
    assert not scan(dict(view, input=doc.initial.project))
    limits = dict(cut_m3=1, fill_m3=1, max_gap_m=2, area_jump_m2=.5)
    folder, report = doc.save(doc.initial, tmp_path, limits=limits)
    path = folder / "output" / ("site.json" if doc.site else "road.json")
    saved = json.loads(path.read_bytes())
    assert not scan(saved)
    warnings = scan(view, limits)
    assert warnings and warnings == scan(saved, limits)
    assert report["warning_count"] == len(warnings)
    output = folder / "output" / "quantity_warnings.json"
    assert json.loads(output.read_bytes()) == dict(limits=limits, warnings=warnings)


def test_site_tip_and_terrain_gap_have_distinct_results():
    from kpg.design_document import Document

    doc = Document(_EXAMPLES / "site.json")
    state = deepcopy(doc.initial)
    block = state.project["blocks"][0]
    block.pop("slope")
    block["boundary"].pop()
    state.project["blocks"] = [block]
    tip = doc.preview(state)
    assert tip["rows"][0]["cut_m2"] == 0
    assert not scan(tip)
    state = deepcopy(doc.initial)
    state.project["blocks"][0]["slope"]["max_width_m"] = .001
    incomplete = doc.preview(state)
    warnings = scan(incomplete)
    assert warnings and all(w["code"] == "missing" for w in warnings)
    assert {w["index"] for w in warnings} == {
        i for i, row in enumerate(incomplete["rows"]) if row["issue"]}


def test_road_profile_mandatory_marks_are_only_for_automatic_spacing():
    data = dict(profile=[dict(station_m=2, curve_length_m=2)])
    result = dict(_road(), input=data)
    assert _codes(result) == [(1, "expected_station"), (1, "expected_station")]
    data["stations"] = [0, 3, 4]
    assert not scan(result)
    result["sections"][0]["station_id"] = result["sections"][-1]["station_id"] = "같은 번호"
    assert _codes(result) == [(3, "station")]
