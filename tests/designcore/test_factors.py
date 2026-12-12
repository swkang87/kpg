"""v1 호환과 토량 변화율 입력을 합성 야장 및 손계산 수량으로 확인한다."""
from dataclasses import replace
import json
from pathlib import Path

from jsonschema import Draft202012Validator
import pytest

from designcore.factors import summarize
from designcore.fieldbook import parse_fieldbook
from designcore.model import Point, Result, Section
from designcore.project import parse_project, resource
from designcore.quantity import calculate

DEMO = Path(__file__).resolve().parents[2] / "examples" / "design"
KEY = dict(alignment_id="전환", start_id="S0", end_id="S20")
VOLUMES = ("cut_m3", "fill_m3", "simple_difference_m3", "compact_cut_m3", "loose_cut_m3", "bank_for_fill_m3")


def _project(**changes):
    data = dict(schema_version="designcore/2", mode="road", revision="R01", name="합성 야장",
                sources=[dict(source_id="BOOK", path="야장.csv", role="fieldbook", length_unit="m",
                              positive_offset="right", vertical_datum="합성 표고")])
    return json.dumps(data | changes, ensure_ascii=False)


def _section(name, station, height, face="single"):
    ground = (Point(-1, height), Point(1, height))
    design = (Point(-1, 0), Point(1, 0))
    return Section(name, f"S{station}", station, face, str(station), ground, design)


def _example():
    # 절토 10 m x 2 m x 2 m, 성토 10 m x 2 m x 3 m
    return calculate([_section("가", 0, 2), _section("가", 10, 2, "before"),
                      _section("가", 10, -3, "after"), _section("가", 20, -3)])


def test_v1_demo_is_read_only_and_upgraded_in_memory():
    path = DEMO / "design.json"
    raw = path.read_bytes()
    data = json.loads(raw)
    v1, v2 = (resource(f"schema/design-v{n}.schema.json") for n in (1, 2))
    for schema in (v1, v2):
        Draft202012Validator.check_schema(schema)
    assert data["schema_version"] == "designcore/1"
    Draft202012Validator(v1).validate(data)
    project = parse_project(raw.decode("utf-8-sig"))
    assert path.read_bytes() == raw
    assert project == data | {"schema_version": "designcore/2"}
    Draft202012Validator(v2).validate(project)
    assert parse_project(json.dumps(project)) == project
    sections = parse_fieldbook((DEMO / "fieldbook.csv").read_text(encoding="utf-8-sig"), "BOOK")
    totals = summarize(calculate(sections), project["quantity_policy"])
    assert [(r["alignment_id"], r["cut_m3"], r["fill_m3"]) for r in totals] == [
        ("전환", 100, 100), ("단차", 80, 0), ("혼합", 20, 20)]
    assert all(r["C_status"] == r["L_status"] == "미검토" for r in totals)


@pytest.mark.parametrize("changes", [
    {"revision_kind": "improvement"}, {"accepted_transitions": [KEY]},
])
def test_v1_cannot_smuggle_v2_properties(changes):
    with pytest.raises(ValueError):
        parse_project(_project(schema_version="designcore/1", **changes))


@pytest.mark.parametrize("version", ["designcore/1", "designcore/2"])
def test_unspecified_revision_kind_is_not_invented(version):
    project = parse_project(_project(schema_version=version))
    assert project["schema_version"] == "designcore/2" and "revision_kind" not in project
    assert project["quantity_policy"] == dict(transition_mode="warn_and_suggest", distance_basis="station_m",
                                               area_basis="earthwork", rounding="none")
    project = parse_project(_project(schema_version=version, quantity_policy={"transition_mode": "existing_only"}))
    assert project["quantity_policy"]["transition_mode"] == "existing_only" and "revision_kind" not in project


def test_explicit_revision_kinds():
    project = parse_project(_project(revision_kind="reproduction", accepted_transitions=[]))
    assert project["quantity_policy"]["transition_mode"] == "existing_only"
    assert project["revision_kind"] == "reproduction"
    project = parse_project(_project(revision_kind="improvement", accepted_transitions=[KEY]))
    assert project["quantity_policy"]["transition_mode"] == "warn_and_suggest"
    assert project["accepted_transitions"] == [KEY]
    with pytest.raises(ValueError, match="existing_only"):
        parse_project(_project(revision_kind="reproduction", quantity_policy={"transition_mode": "warn_and_suggest"}))
    with pytest.raises(ValueError, match="재현판"):
        parse_project(_project(revision_kind="reproduction", accepted_transitions=[KEY]))


@pytest.mark.parametrize("bad", [
    {"revision_kind": "draft"}, {"revision": 2}, {"schema_version": "designcore/99"},
    {"accepted_transitions": KEY}, {"accepted_transitions": [KEY, dict(reversed(list(KEY.items())))]},
    {"accepted_transitions": [KEY | {"extra": 1}]}, {"accepted_transitions": [{"alignment_id": "본선"}]},
    {"accepted_transitions": [KEY | {"start_id": " "}]}, {"accepted_transitions": [KEY | {"end_id": 3}]},
    {"accepted_transitions": [KEY | {"alignment_id": ""}]}, {"quantity_policy": {"c": 1}},
])
def test_invalid_v2_inputs(bad):
    with pytest.raises(ValueError):
        parse_project(_project(**bad))


@pytest.mark.parametrize(("policy", "converted"), [
    ({}, (None, None, None)), ({"C": .8}, (32, None, 75)), ({"L": 1.25}, (None, 50, None)),
    ({"C": .8, "L": 1.25}, (32, 50, 75)), ({"C": 2, "L": .5}, (80, 20, 30)),
])
def test_independent_coefficients_and_original_volumes(policy, converted):
    data = parse_project(_project(quantity_policy=policy))
    actual, = summarize(_example(), data["quantity_policy"])
    assert tuple(actual[k] for k in VOLUMES) == (40, 60, -20, *converted)
    for key in ("C", "L"):
        assert actual[key] == policy.get(key)
        assert actual[key+"_status"] == ("입력됨" if key in policy else "미검토")
        assert (key in data["quantity_policy"]) == (key in policy)


def test_missing_and_zero_counts_stay_separate_by_alignment():
    result = calculate([_section("첫째", 1, 0),
                        _section("경계", 3, 1, "before"), _section("경계", 3, 3, "after"),
                        _section("결측", 1, 10), replace(_section("결측", 2, 20), design=()),
                        _section("결측", 3, 1), _section("결측", 4, 1),
                        _section("실제 영", 1, 0), _section("실제 영", 2, 0),
                        _section("나중", 0, 3), _section("나중", 5, 3)])
    totals = summarize(result, {"C": .8, "L": 1.25})
    assert [r["alignment_id"] for r in totals] == ["첫째", "경계", "결측", "실제 영", "나중"]
    for total in totals[:3]:
        assert all(total[k] is None for k in VOLUMES)
        assert total["C_status"] == total["L_status"] == "입력됨"
    assert all(totals[3][k] == 0 for k in VOLUMES)
    assert tuple(totals[-1][k] for k in VOLUMES) == (30, 0, 30, 24, 37.5, 0)


@pytest.mark.parametrize("key", ["C", "L"])
@pytest.mark.parametrize("invalid", [True, False, "1.1", -1., 0., float("nan"), float("inf")])
@pytest.mark.parametrize("version", ["designcore/1", "designcore/2"])
def test_reject_bad_coefficient_in_schema_and_direct_calls(key, invalid, version):
    with pytest.raises(ValueError):
        parse_project(_project(schema_version=version, quantity_policy={key: invalid}))
    with pytest.raises(ValueError, match=key):
        summarize(_example(), {key: invalid})


@pytest.mark.parametrize("invalid", [{"C": 1e308}, {"L": 1e308}, {"C": 1e-308}, {"L": 10**500}])
def test_no_infinite_conversions(invalid):
    with pytest.raises(ValueError):
        summarize(_example(), invalid)


def test_reject_invalid_result_and_underflow():
    result = _example()
    with pytest.raises(ValueError):
        summarize(Result((), ()), {})
    with pytest.raises(ValueError):
        summarize(result, None)
    for value in (-1, float("inf"), True):
        row = replace(result.rows[-1], cumulative_cut_m3=value)
        with pytest.raises(ValueError):
            summarize(Result((*result.rows[:-1], row), ()), {})
    tiny = calculate([_section("작은 값", 0, .001), _section("작은 값", 1, .001)])
    with pytest.raises(ValueError):
        summarize(tiny, {"L": 5e-324})


@pytest.mark.parametrize("version", ["designcore/1", "designcore/2"])
@pytest.mark.parametrize("policy", [{"C": None, "L": None}, {"C": .8, "L": None}, {"C": None, "L": 1.25}])
def test_null_slots_match_omitted_values(version, policy):
    project = parse_project(_project(schema_version=version, base_revision=None, scenario_role=None,
                                     change_note=None, quantity_policy=policy))
    assert "revision_kind" not in project
    assert parse_project(json.dumps(project)) == project
    expected = {k: v for k, v in policy.items() if v is not None}
    assert summarize(_example(), project["quantity_policy"]) == summarize(_example(), expected)


@pytest.mark.parametrize("version", ["designcore/1", "designcore/2"])
@pytest.mark.parametrize("bad", [{"scenario_role": "improvement"}, {"base_revision": 42},
                                 {"change_note": False}, {"scenario_role": "reproduction",
                                 "quantity_policy": {"transition_mode": "warn_and_suggest"}}])
def test_reject_inconsistent_scenario_fields(version, bad):
    with pytest.raises(ValueError):
        parse_project(_project(schema_version=version, **bad))


@pytest.mark.parametrize(("role", "kind"), [("alternative", "reproduction"), ("reproduction", "improvement")])
def test_scenario_and_revision_kind_must_agree(role, kind):
    with pytest.raises(ValueError):
        parse_project(_project(scenario_role=role, revision_kind=kind))
