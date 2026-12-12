"""가상의 선형과 검토 기록만 사용한다."""
from copy import deepcopy
import json

import pytest

from designcore.station_map import build

pytestmark = pytest.mark.unit


def sample():
    rows = []
    for i, (key, mark, face, area, length) in enumerate((
            ("A", 0, "single", 2, 3), ("B", 10, "before", 4, 10),
            ("B", 10, "after", 8, 0), ("C", 20, "single", 6, 10))):
        rows.append(dict(station_id=key, station_m=mark, station_label=f"가상 {key}",
                         face=face, axis_m=mark+4, area_m2=area, distance_m=length,
                         distance_cell=f"L{i+1}", distance_formula=f"=A{i+1}-A{i}",
                         basis="시험 측선", ground=[[-1, 3], [1, 4], [1, 5], [2, 3]],
                         design=[[-1, 2], [2, 2]], boundary=[-1, 2],
                         strips=[dict(start_m=-1, end_m=0, depth_m=.3),
                                 dict(start_m=1, end_m=2, depth_m=.1)],
                         edges=dict(left=dict(path=[[1, .2]])),
                         review=dict(status="exception" if i==2 else "approved",
                                     reviewer="시험 담당", note="시험 사유")))
    return dict(alignment_id="가상 선형", revision="r1", direction="forward", source_id="입력",
                source_sha256="b"*64, horizontal_crs="가상 평면", vertical_datum="가상 기준",
                work_item="cut", material_class="soil", stations=rows)


def volumes(record):
    return [r["volume_m3"] for r in record["intervals"]]


def test_two_faces_one_mark_and_first_interval_exclusion():
    p = sample()
    p["stations"][0]["stored_m3"] = 500
    original = deepcopy(p)
    m = build(p)
    assert m["source"] == p == original
    assert m["quantity_complete"] and m["length_m"] == 20 and m["volume_m3"] == 100
    assert volumes(m) == [30, 0, 70]
    assert m["issues"] == []
    assert m["stations"][0]["stored_m3"] is m["stations"][0]["distance_m"] is None
    assert m["stations"][1]["physical_key"] == ["가상 선형", "B", "before"]
    assert m["stations"][2]["physical_key"] == ["가상 선형", "B", "after"]
    assert m["intervals"][1]["axis_distance_m"] == 0


@pytest.mark.parametrize("mode", ["reversed", "before_only", "after_only", "different_id", "other_axis"])
def test_broken_pair_is_not_joined(mode):
    p = sample()
    rows = p["stations"]
    if mode == "reversed":
        rows[1], rows[2] = rows[2], rows[1]
    elif mode == "before_only":
        del rows[2]
    elif mode == "after_only":
        del rows[1]
    elif mode == "different_id":
        rows[2]["station_id"] = "D"
    else:
        rows[2]["axis_m"] += .002
    r = build(p)
    assert r["volume_m3"] is None and not r["quantity_complete"]
    assert any(v is None for v in volumes(r))
    assert any(s["code"] in ("face", "axis_distance") for s in r["issues"])


def test_explicit_edge_keeps_before_or_after_only_within_range():
    p = sample()
    rows = p["stations"]
    p["stations"] = rows[:2]
    assert build(p)["volume_m3"] is None
    rows[1]["range_edge"] = True
    assert build(p)["volume_m3"] == 30
    p["stations"] = rows[2:]
    rows[2]["range_edge"] = True
    assert build(p)["volume_m3"] == 70


@pytest.mark.parametrize("patch", [
    {"alignment_id": "다른 선형"}, {"match": "missing"}, {"match": "ambiguous"},
    {"candidates": []}, {"candidates": ["a", "b"]}, {"axis_m": None}, {"area_m2": None},
    {"vertical_datum": "불명"}, {"reference_horizontal_crs": "다른 좌표계"},
])
def test_no_nearest_repair_or_skipping_unknowns(patch):
    p = sample()
    p["stations"][2].update(patch)
    r = build(p)
    assert volumes(r) == [30, None, None] and r["volume_m3"] is None
    assert r["subtotal_m3"] == 30 and r["valid_length_m"] == 10


def test_unknown_direction_allows_labels_only():
    p = sample()
    p["direction"] = "unknown"
    r = build(p)
    assert r["stations"][2]["station_label"] == "가상 B"
    assert volumes(r) == [None, None, None] and r["subtotal_m3"] is None
    with pytest.raises(ValueError, match="방향"):
        build(p, reverse=True)


def test_blank_zero_and_wrong_distance_are_distinct():
    p = sample()
    p["stations"][2]["distance_m"] = None
    assert volumes(build(p)) == [30, None, 70]
    p["stations"][2]["distance_m"] = .01
    assert volumes(build(p)) == [30, None, 70]
    p["stations"][1]["distance_m"] = 0
    assert volumes(build(p)) == [None, None, 70]


def test_height_and_distance_disagreements_are_independent():
    p = sample()
    p["stations"][1].update(distance_m=13.4, formula_distance_m=13.3,
                            gh_m=11.21, reference_gh_m=11.01, reference_vertical_datum="가상 기준")
    r = build(p)
    leg = r["intervals"][0]
    assert leg["distance_delta_m"] == 3.4
    assert leg["station_distance_m"] == leg["axis_distance_m"] == 10
    assert leg["volume_m3"] == pytest.approx(40.2)
    assert leg["issues"] == ["station_distance", "formula_distance"]
    assert r["stations"][1]["gh_delta_m"] == .2
    p["stations"][1].pop("reference_vertical_datum")
    r = build(p)
    assert r["stations"][1]["gh_delta_m"] is None and r["volume_m3"] is None


def test_unmatched_profile_mark_remains_unmatched():
    p = sample()
    p["unmatched"] = [dict(station_id="다른 종단 표기", station_m=9.9999)]
    r = build(p)
    assert not any(x["station_m"] == 9.9999 for x in r["stations"])
    assert r["unmatched"] == p["unmatched"]
    assert r["issues"][0]["code"] == "unmatched"


def test_revision_not_in_physical_key_and_roles_preserve_reviews():
    p = sample()
    old = build(p)
    p.update(revision="대안", scenario_role="alternative", base_revision="r1", change_note="판본 재등록")
    for row in p["stations"]:
        del row["review"]
    r = build(p, old)
    assert r["stations"][2]["review"]["status"] == "exception"
    for before, after in zip(old["stations"], r["stations"]):
        assert before["content_sha256"] == after["content_sha256"]
        assert after["review"] == before["review"]
        assert not after["stale"] and after["history"] == []
    assert build(p, json.loads(json.dumps(r))) == r


@pytest.mark.parametrize("change", [
    {"ground": [[-1, 3], [1, 4], [1, 5.02], [2, 3]]},
    {"boundary": [-1, 1.9]}, {"area_m2": 8.01}, {"topsoil_m": .05},
    {"ground_state": "unknown"}, {"mode": "alternative"}, {"edges": {}},
    {"strips": [dict(start_m=0, end_m=1, depth_m=.2)]},
])
def test_only_after_face_and_departing_positive_interval_are_stale(change):
    p = sample()
    old = build(p)
    p["revision"] = "r2"
    p["stations"][2].update(change)
    r = build(p, old)
    assert [x["stale"] for x in r["stations"]] == [False, False, True, False]
    assert [x["stale"] for x in r["intervals"]] == [False, False, True]
    face = r["stations"][2]
    assert face["review"] is None
    assert face["history"][0]["review"]["note"] == "시험 사유"
    assert old["stations"][2]["history"] == []
    assert build(p, r) == r


def test_work_item_change_invalidates_sections_but_not_zero_length():
    p = sample()
    old = build(p)
    p.update(revision="r2", material_class="ripping")
    r = build(p, old)
    assert all(x["stale"] for x in r["stations"])
    assert [x["stale"] for x in r["intervals"]] == [True, False, True]


def test_length_change_only_invalidates_corresponding_interval():
    p = sample()
    old = build(p)
    p.update(revision="r2")
    p["stations"][1]["distance_m"] = 11
    r = build(p, old)
    assert not any(x["stale"] for x in r["stations"])
    assert [x["stale"] for x in r["intervals"]] == [True, False, False]


def test_reverse_keeps_nonuniform_lengths_attached_to_pairs_and_preserves_history():
    p = sample()
    p["stations"][-1].update(station_m=15, axis_m=19, distance_m=5, area_m2=10, stored_m3=44)
    p["stations"][2]["offset_m"] = 1
    forward = build(p)
    assert volumes(forward) == [30, 0, 45]
    rev = build(p, forward, reverse=True)
    assert volumes(rev) == [45, 0, 30]
    assert rev["volume_m3"] == forward["volume_m3"] == 75
    assert [x["distance_m"] for x in rev["stations"]] == [None, 5, 0, 10]
    assert [x["distance_cell"] for x in rev["stations"]] == [None, "L4", "L3", "L2"]
    assert [x["face"] for x in rev["stations"]] == ["single", "before", "after", "single"]
    row = rev["stations"][1]
    assert row["physical_key"] == forward["stations"][2]["physical_key"]
    assert row["review"] == p["stations"][2]["review"]
    assert row["ground"] == [[-2, 3], [-1, 5], [-1, 4], [1, 3]]
    assert row["boundary"] == [-2, 1] and row["offset_m"] == -1
    assert row["strips"][0] == dict(start_m=-2, end_m=-1, depth_m=.1)
    assert row["edges"] == {"right": {"path": [[1, .2]]}}
    leg = rev["intervals"][0]
    assert leg["volume_delta_m3"] == 1 and leg["end_face"] == "before"
    assert leg["start_key"] == rev["stations"][0]["physical_key"]
    assert leg["end_key"] == row["physical_key"]
    assert rev["source"] == p
    assert build(p, rev) == forward


def test_alternative_and_previous_verification():
    p = sample()
    old = build(p)
    p["stations"][1]["area_m2"] = 5
    with pytest.raises(ValueError, match="판본 번호"):
        build(p, old)
    p.update(revision="r2", scenario_role="alternative", base_revision="r1", change_note="수정")
    p["source_sha256"] = "c"*64
    with pytest.raises(ValueError, match="원자료"):
        build(p, old)
    old["stations"][1]["area_m2"] = 5
    with pytest.raises(ValueError, match="기록"):
        build(p, old)


@pytest.mark.parametrize("bad", [True, float("nan"), float("inf"), "1"])
def test_invalid_numbers_are_not_quantities(bad):
    p = sample()
    p["stations"][1]["area_m2"] = bad
    with pytest.raises(ValueError):
        build(p)


def test_reverse_reference_geometry_preserves_gap_markers_and_wall_order():
    p = sample()
    p["stations"][0]["reference"] = dict(
        ground=[[-3, 2], [-2, 4], None, [1, 3], [2, 5]],
        lower=[[-3, 1], [0, 2], [0, 3], [1, None], [2, 2]], bounds=[-3, 2])
    reference = build(p, reverse=True)["stations"][-1]["reference"]
    assert reference["ground"] == [[-2, 5], [-1, 3], None, [2, 4], [3, 2]]
    assert reference["lower"] == [[-2, 2], [-1, None], [0, 3], [0, 2], [3, 1]]
    assert reference["bounds"] == [-2, 3]
    assert p["stations"][0]["reference"]["bounds"] == [-3, 2]


def test_omitted_pair_does_not_make_a_new_interval_even_after_reregistration():
    p = sample()
    old = build(p)
    del p["stations"][1:3]
    p["stations"][-1]["distance_m"] = 20
    p["revision"] = "r2"
    r = build(p, old)
    assert volumes(r) == [None]
    assert r["intervals"][0]["issues"] == ["gap"]
    assert len(r["retired"]) == 2 and r["retired"][1]["review"]["status"] == "exception"
    assert len(r["links"]) == 2 and r["links"][1]["to_revision"] == "r2"
    assert build(p, r) == r


def test_direction_change_does_not_move_approval_to_the_other_face():
    p = sample()
    first = build(p, reverse=True)
    p["revision"] = "r2"
    p["stations"][2]["area_m2"] += .4
    r = build(p, first, reverse=True)
    assert [x["stale"] for x in r["stations"]] == [False, True, False, False]
    assert [x["stale"] for x in r["intervals"]] == [True, False, False]
    assert r["stations"][1]["history"][0]["review"]["status"] == "exception"
    assert r["stations"][2]["review"]["status"] == "approved"
    assert build(p, r, reverse=True) == r


def test_ambiguous_row_identifier_and_reproduction_policy():
    p = sample()
    p["stations"][-1]["station_id"] = "A"
    with pytest.raises(ValueError, match="중복"):
        build(p)
    p = sample()
    p["quantity_policy"] = "warn_and_suggest"
    with pytest.raises(ValueError, match="기존 단면"):
        build(p)


def test_reissued_ledger_hash_is_not_the_station_fingerprint():
    p = sample()
    p["ledger_project_sha256"] = "a"*64
    old = build(p)
    p.update(revision="r2", source_sha256="d"*64, ledger_project_sha256="c"*64)
    for row in p["stations"]:
        del row["review"]
    p["stations"][1]["area_m2"] = 7.25
    new = build(p, old)
    assert old["source_sha256"] != new["source_sha256"]
    assert old["record_sha256"] != new["record_sha256"]
    assert new["links"][0]["from_source_sha256"] == old["source_sha256"]
    assert [r["stale"] for r in new["stations"]] == [False, True, False, False]
    assert new["stations"][1]["review"] is None
    assert new["stations"][2]["review"]["status"] == "exception"
    assert [r["stale"] for r in new["intervals"]] == [True, False, False]
    assert build(p, new) == new


def test_different_source_id_does_not_inherit_an_approval():
    p = sample()
    old = build(p)
    p.update(revision="r2", source_id="다른 원자료")
    new = build(p, old)
    assert all(row["stale"] and row["review"] is None for row in new["stations"])
    assert [row["stale"] for row in new["intervals"]] == [True, False, True]


def test_unknown_strip_limits_are_not_zero_on_reversal():
    p = sample()
    p["stations"][0]["strips"] = [dict(start_m=-2, end_m=None, depth_m=.1)]
    p["stations"][1].update(strips=None, edges=None)
    r = build(p, reverse=True)
    assert r["stations"][-1]["strips"] == [dict(start_m=None, end_m=2, depth_m=.1)]
    assert r["stations"][-2]["strips"] is None


def test_reverse_issue_identifies_displayed_and_original_face():
    p = sample()
    p["stations"][2]["match"] = "ambiguous"
    result = build(p, reverse=True)
    issue = next(r for r in result["issues"] if r["code"] == "ambiguous")
    assert issue["source_face"] == "after" and issue["face"] == "before"
    assert volumes(result) == [None, None, 30]


def test_ledger_uses_excel_precision_before_rounding():
    p = sample()
    p["digits"] = 2
    p["stations"][0]["area_m2"] = 0.1
    p["stations"][1].update(area_m2=8.2, distance_m=1.1)
    assert volumes(build(p))[0] == 4.57
