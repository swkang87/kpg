"""같은 합성 야장에서 만든 판을 대조한다. 구간은 시작과 끝이 같을 때만 비교한다."""
from copy import deepcopy
from dataclasses import asdict, replace
import json

import pytest

from designcore.comparison import compare
from designcore.factors import summarize
from designcore.model import Point, Section
from designcore.quantity import calculate
from designcore.revisions import fingerprint
from designcore.transitions import apply_transitions


def _section(station, depth, face="single", alignment="A"):
    ground = (Point(-5, 100+depth), Point(5, 100+depth))
    design = (Point(-5, 100), Point(5, 100))
    return Section(alignment, f"S{station}", station, face, f"{station} m", ground, design)


def _choice(start, end, route="A"):
    return dict(alignment_id=route, start_id=f"S{start}", end_id=f"S{end}")


def _record(revision, sections, *, reproduce=False, accepted=(), **factors):
    policy = dict(transition_mode="existing_only" if reproduce else "warn_and_suggest", **factors)
    project = dict(revision=revision, revision_kind="reproduction" if reproduce else "improvement",
                   quantity_policy=policy, accepted_transitions=list(accepted))
    result = calculate(apply_transitions(sections, list(accepted)), policy["transition_mode"])
    summaries = summarize(result, policy)
    data = dict(input_sha256="a"*64, project=project, summaries=summaries, **asdict(result),
                quantity_complete=all(s["cut_m3"] is not None for s in summaries))
    data["revision_sha256"] = fingerprint(data)
    return json.loads(json.dumps(data))


def test_adopt_station_at_ten_and_reverse_without_comparing_unequal_intervals():
    base = (_section(0, 1), _section(20, -1))
    before = _record("설계-R", base, reproduce=True)
    after = _record("설계-I", base, accepted=[_choice(0, 20)])
    saved = deepcopy((before, after))
    change = compare(before, after)
    assert change == json.loads(json.dumps(change, allow_nan=False))
    assert change["quantity_complete"]
    assert change["before_revision_kind"] == "reproduction" and change["after_revision_kind"] == "improvement"
    start, added, tail = change["rows"]
    assert start["interval_status"] == "시점" and start["delta_cut_m3"] is None
    assert added["status"] == "추가" and added["after_station_m"] == 10
    assert added["before_cut_m2"] is added["delta_cut_m2"] is None
    assert added["after_cut_m2"] == added["after_fill_m2"] == 0
    assert tail["before_start_id"] == "S0" and tail["after_start_id"] == added["station_id"]
    assert tail["before_length_m"] == 20 and tail["after_length_m"] == 10
    assert tail["interval_status"] == "구간 변경"
    assert tail["delta_length_m"] is tail["delta_cut_m3"] is tail["delta_fill_m3"] is None
    assert tail["delta_cut_m2"] == tail["delta_fill_m2"] == 0
    assert tail["delta_cumulative_cut_m3"] == tail["delta_cumulative_fill_m3"] == -50
    interval, = change["intervals"]
    assert (interval["start_id"], interval["end_id"], interval["length_m"]) == ("S0", "S20", 20)
    assert (interval["before_count"], interval["after_count"], interval["status"]) == (1, 2, "구간 합산")
    total, = change["summaries"]
    for row in (interval, total):
        assert row["before_cut_m3"] == row["before_fill_m3"] == 100
        assert row["after_cut_m3"] == row["after_fill_m3"] == 50
        assert row["delta_cut_m3"] == row["delta_fill_m3"] == -50
    assert total["delta_simple_difference_m3"] == 0
    undo = compare(after, before)
    assert undo["rows"][1]["status"] == "누락" and undo["rows"][1]["after_cut_m2"] is None
    assert undo["intervals"][0]["delta_cut_m3"] == undo["summaries"][0]["delta_fill_m3"] == 50
    assert saved == (before, after)


def test_split_each_side_of_a_vertical_step_and_match_routes_by_key():
    a = (_section(0, 1), _section(10, -1, "before"), _section(10, 1, "after"), _section(20, -1))
    b = (_section(0, 2, alignment="B"), _section(20, 2, alignment="B"))
    before = _record("설계-1", a+b)
    after = _record("설계-2", b+a, accepted=[_choice(0, 10), _choice(10, 20)])
    out = compare(before, after)
    left, zero, right, other = out["intervals"]
    assert (left["end_id"], left["end_face"]) == ("S10", "before")
    assert (right["start_id"], right["start_face"]) == ("S10", "after")
    assert left["delta_cut_m3"] == right["delta_fill_m3"] == -25
    assert (zero["start_face"], zero["end_face"], zero["status"]) == ("before", "after", "0 m 경계")
    assert zero["length_m"] == zero["before_cut_m3"] == zero["after_fill_m3"] == zero["delta_fill_m3"] == 0
    pre, post = (r for r in out["rows"] if r["station_id"] == "S10")
    assert pre["before_fill_m2"] == post["after_cut_m2"] == 10
    assert pre["delta_cut_m3"] is None and post["delta_cut_m3"] == 0
    assert post["before_start_face"] == post["after_start_face"] == "before"
    assert other["alignment_id"] == "B" and other["delta_cut_m3"] == 0
    assert [s["delta_cut_m3"] for s in out["summaries"]] == [-50, 0]


def test_factor_changes_and_missing_factor_are_distinct_from_zero():
    sections = (_section(0, 1), _section(20, -1))
    before = _record("기존", sections, C=.8)
    after = _record("변경", sections, C=1., L=1.25)
    total, = compare(before, after)["summaries"]
    assert total["before_C"] == .8 and total["delta_C"] == pytest.approx(.2)
    assert total["before_L_status"] == "미검토" and total["after_L_status"] == "입력됨"
    assert total["before_L"] is total["delta_L"] is total["delta_loose_cut_m3"] is None
    assert total["after_loose_cut_m3"] == 125 and total["delta_bank_for_fill_m3"] == -25
    assert total["delta_compact_cut_m3"] == 20
    assert total["delta_cut_m3"] == total["delta_fill_m3"] == 0


def test_unavailable_section_makes_subtotal_unknown_but_preserves_other_route():
    route = (_section(0, 1), replace(_section(20, -1), design=()),
             _section(0, 0, alignment="B"), _section(20, 0, alignment="B"))
    result = compare(_record("R", route, reproduce=True), _record("I", route))
    assert not result["quantity_complete"]
    missing = result["rows"][1]
    assert missing["before_issue"] and missing["after_issue"] and missing["interval_status"] == "미산정"
    assert missing["before_length_m"] == 20 and missing["delta_length_m"] == 0
    for collection in ("intervals", "summaries"):
        a, b = result[collection]
        assert a["status"] == "미산정" and a["delta_cut_m3"] is a["delta_fill_m3"] is None
        assert b["delta_cut_m3"] == b["delta_fill_m3"] == 0


def test_a_missing_middle_section_cannot_be_skipped_during_aggregation():
    start, end = _section(0, 1), _section(20, 1)
    before = _record("판1", (start, end))
    after = _record("판2", (start, replace(_section(10, 1), design=()), end))
    interval, = compare(before, after)["intervals"]
    assert interval["status"] == "미산정" and interval["after_count"] == 2
    assert interval["before_cut_m3"] == 200 and interval["before_fill_m3"] == 0
    assert interval["after_cut_m3"] is interval["delta_cut_m3"] is interval["delta_fill_m3"] is None


def test_split_distance_uses_common_endpoints_and_checks_the_parts():
    sections = (_section(0, 1), _section(.3, -2))
    before = _record("판1", sections)
    after = _record("판2", sections, accepted=[_choice(0, .3)])
    for first, last in ((before, after), (after, before)):
        interval, = compare(first, last)["intervals"]
        assert interval["length_m"] == .3
    after["rows"][1]["length_m"] = .07
    with pytest.raises(ValueError, match="구간 길이"):
        compare(before, after)


def test_a_label_change_does_not_break_the_key_but_a_moved_origin_blocks_totals():
    sections = (_section(0, 1), _section(10, 1), _section(20, 1))
    altered = (replace(sections[0], station_m=1), replace(sections[1], station_label="이름 변경"), sections[2])
    output = compare(_record("판1", sections), _record("판2", altered))
    first, middle, last = output["rows"]
    assert first["status"] == "위치 변경" and first["delta_cut_m2"] is None
    assert middle["status"] == "공통" and middle["delta_cut_m2"] == 0 and middle["delta_cut_m3"] is None
    assert last["delta_cut_m3"] == 0 and last["delta_cumulative_cut_m3"] is None
    assert len(output["intervals"]) == 1 and output["intervals"][0]["start_m"] == 10
    assert not output["quantity_complete"] and output["summaries"][0]["delta_cut_m3"] is None


def test_unmatched_alignment_is_not_an_empty_quantity():
    before = _record("판1", (_section(0, 1), _section(20, 1)))
    after = _record("판2", (_section(0, 1, alignment="B"), _section(20, 1, alignment="B")))
    result = compare(before, after)
    assert not result["quantity_complete"] and result["intervals"] == []
    assert [s["status"] for s in result["summaries"]] == ["누락", "추가"]
    assert all(row["delta_cut_m3"] is None for row in result["rows"] + result["summaries"])


def test_reject_same_conflicting_revision_and_different_sources():
    source = (_section(0, 1), _section(20, -1))
    a = _record("판1", source)
    b = _record("판2", source)
    with pytest.raises(ValueError, match="같은 판"):
        compare(a, a)
    with pytest.raises(ValueError, match="충돌.*새 판번호"):
        compare(a, _record("판1", source, C=.9))
    with pytest.raises(ValueError, match="같은 판 지문"):
        compare(a, b | {"revision_sha256": a["revision_sha256"]})
    for value in (None, "f"*64):
        with pytest.raises(ValueError, match="입력"):
            compare(a, b | {"input_sha256": value})
    with pytest.raises(ValueError, match="existing_only"):
        compare(a, b | {"project": b["project"] | {"revision_kind": "reproduction"}})
    replay = _record("재현", source, reproduce=True)
    replay["project"]["accepted_transitions"] = [_choice(0, 20)]
    with pytest.raises(ValueError, match="existing_only"):
        compare(a, replay)
    with pytest.raises(ValueError, match="중복"):
        compare(a, b | {"rows": b["rows"]*2})
    with pytest.raises(ValueError, match="집계"):
        compare(a, b | {"summaries": []})
