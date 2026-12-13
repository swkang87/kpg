"""토적표, 관로 단면 및 재료 정산을 같은 합성 수량으로 대조한다."""
from copy import deepcopy

import pytest

from designcore.ledger import calculate
from designcore.ledger_balance import settle

pytestmark = pytest.mark.unit


@pytest.fixture
def project():
    sections = [
        dict(alignment_id="A", station_id=str(x), station_m=x, source="합성 단면",
             cut_m2=4, soil_m2=3, ripping_m2=1, blasting_m2=0,
             fill_m2=1.25, excavation_m2=1, excavation_soil_m2=1,
             excavation_ripping_m2=0, excavation_blasting_m2=0,
             backfill_m2=2, removal_m2=.5, topsoil_m2=.25)
        for x in (0, 4, 10)]
    pipe = dict(format="KPG-pipe/1", alignment_id="A", evidence="합성 실연장", method="length",
                extras=[dict(id="기초", kind="foundation", source="합성 기초", volume_m3=2)])
    materials = [
        dict(material_class="soil", overlap="partial", overlap_m3=5, reusable_bank_m3=30,
             backfill_m3=18, other_fill_m3=12.5, C=.8, L=1.25),
        dict(material_class="ripping_rock", overlap="separate", reusable_bank_m3=0,
             backfill_m3=0, other_fill_m3=0, C=1, L=1.5)]
    return dict(policy=dict(ground_state="post_demo", rounding="none", digits=3, total_digits=0),
                sections=sections, pipe=pipe, materials=materials)


def result(project):
    return settle(project, calculate(project["sections"], project["policy"]))


def test_same_scope_and_single_deduction_keep_exact_totals(project):
    old = deepcopy(project)
    table = calculate(project["sections"], project["policy"])
    snapshot = deepcopy(table)
    out = settle(project, table)
    assert not out["issues"]
    assert project == old and table == snapshot
    assert table["display_totals"]["fill_m3"] == 13
    assert out["pipe"]["gross_m3"] == 20
    assert out["backfill_m3"] == 18
    t = out["balance"]["totals"]
    assert t["cut_m3"] == 40 and t["excavation_m3"] == 10
    assert t["generated_bank_m3"] == 45  # 아스콘·표토 재차감 금지
    assert t["required_bank_m3"] == pytest.approx((18 + 12.5)/.8)
    assert t["surplus_bank_m3"] == 15 and t["import_bank_m3"] == 8.125
    assert t["surplus_loose_m3"] == 5*1.25 + 10*1.5
    assert [r["material_class"] for r in out["balance"]["materials"]] == ["soil", "ripping"]


def test_no_scope_is_distinct_from_missing_data(project):
    del project["pipe"]
    for section in project["sections"]:
        for field in list(section):
            if field.startswith(("excavation", "backfill")):
                del section[field]
    for row in project["materials"]:
        for key in ("overlap", "overlap_m3", "backfill_m3"):
            row.pop(key, None)
    out = result(project)
    assert not out["issues"] and out["backfill_m3"] == 0
    assert out["balance"]["totals"]["generated_bank_m3"] == 40
    project["sections"][0]["backfill_m2"] = 0
    project["no_pipe_evidence"] = "이 구간에 공제 없음"
    out = result(project)
    assert out["issues"] and out["backfill_m3"] is None
    assert out["balance"]["totals"]["required_bank_m3"] is None


@pytest.mark.parametrize("evidence", ["", "  ", "별도 공제할 대상 없음"])
def test_gross_requires_positive_evidence_for_no_deduction(project, evidence):
    del project["pipe"]
    project["no_pipe_evidence"] = evidence
    project["materials"][0]["backfill_m3"] = 20
    out = result(project)
    if evidence.strip():
        assert not out["issues"] and out["backfill_m3"] == 20
    else:
        assert out["issues"] and out["backfill_m3"] is None
        assert out["balance"]["totals"]["reuse_bank_m3"] is None


@pytest.mark.parametrize("field", ["cut_m2", "fill_m2", "soil_m2", "excavation_m2", "excavation_ripping_m2"])
def test_one_missing_measurement_blocks_linked_totals(project, field):
    del project["sections"][1][field]
    out = result(project)
    assert out["balance"] is None and out["issues"]
    assert out["backfill_m3"] == 18


def test_no_default_soil_or_reusable_quantity(project):
    no_class = deepcopy(project)
    for row in no_class["sections"]:
        for key in ("soil_m2", "ripping_m2", "blasting_m2"):
            del row[key]
    assert result(no_class)["balance"] is None
    project["materials"].pop()
    out = result(project)
    assert out["balance"] is None and "리핑암" in str(out["issues"])
    del project["materials"]
    out = result(project)
    assert out["issues"] and out["balance"] is None


def test_unconfirmed_demolition_and_unselected_pipe(project):
    project["policy"]["ground_state"] = "unknown"
    out = result(project)
    assert out["balance"] is None and out["issues"]
    project["policy"]["ground_state"] = "post_demo"
    project["pipe"]["method"] = None
    out = result(project)
    assert out["pipe"]["length_net_m3"] == 18 and out["backfill_m3"] is None
    assert out["balance"]["status"] == "미검토"
    assert out["balance"]["totals"]["import_bank_m3"] is None


def test_zero_volume_route_can_accompany_one_pipe_route(project):
    project["sections"] += [dict(row, alignment_id="B", backfill_m2=0) for row in project["sections"]]
    del project["materials"]
    assert result(project)["backfill_m3"] == 18
    project["sections"][-1]["backfill_m2"] = 1
    out = result(project)
    assert out["backfill_m3"] is None and "노선" in str(out["issues"])


def test_class_rounding_not_adjusted_to_make_total_match(project):
    for s in project["sections"]:
        s.update(soil_m2=3.1, ripping_m2=.9)
    project["policy"].update(rounding="truncate", digits=0)
    project["materials"][0]["other_fill_m3"] = 12
    t = calculate(project["sections"], project["policy"])
    assert t["totals"]["cut_m3"] == 40 and t["totals"]["soil_m3"] + t["totals"]["ripping_m3"] == 38
    out = settle(project, t)
    assert out["balance"] is None and out["issues"]


@pytest.mark.parametrize("changes", [
    dict(cut_m3=30), dict(excavation_m3=10), dict(other_fill_m3=12.4),
    dict(backfill_m3=17.999), dict(material_class="ripping"), dict(C=-.1),
    dict(reusable_bank_m3=36), dict(other_fill_m3=True), dict(misspelt=1),
])
def test_bad_allocation_or_quantity_override(project, changes):
    project["materials"][0].update(changes)
    with pytest.raises(ValueError):
        result(project)


@pytest.mark.parametrize("changes", [
    dict(format="KPG-pipe-result/1"), dict(alignment_id="B"), dict(gross_m3=20.1),
    dict(ledger={"file": "연결.json"}), dict(balance={}), dict(file="관로.json"),
    dict(extras=[dict(id="구조물", kind="structure", volume_m3=2, path="파일")]),
])
def test_reject_another_scope_or_hidden_source(project, changes):
    project["pipe"].update(changes)
    with pytest.raises(ValueError):
        result(project)


def test_exclusive_no_pipe_and_pipe(project):
    project["no_pipe_evidence"] = "공제 대상 없음"
    with pytest.raises(ValueError):
        result(project)


def test_pipe_geometry_must_match_row_not_just_total(project):
    def section(x, w=2):
        return dict(station_m=x, source="측선", boundary=[dict(outer=[[0,0],[w,0],[w,1],[0,1]])])
    pipe = project["pipe"]
    pipe["sections"] = [section(x) for x in (0, 4, 10)]
    assert result(project)["backfill_m3"] == 18
    for bad in ([section(0), section(5), section(10)],
                [section(0, 3.5), section(4), section(10, 1)]):
        # 두 번째도 공제 전 총량은 20으로 동일하지만 개별 단면이 다르다.
        pipe["sections"] = bad
        with pytest.raises(ValueError, match="관로 단면"):
            result(project)
    pipe["sections"] = [section(x) for x in (0, 4, 10)]
    project["sections"][1]["distance_m"] = 5
    project["sections"][2]["distance_m"] = 5
    with pytest.raises(ValueError, match="거리"):
        result(project)


def test_class_rounding_cancellation_across_intervals_also_holds(project):
    del project["pipe"]
    project["no_pipe_evidence"] = "공제 항목 없음"
    project["policy"].update(rounding="round", digits=0)
    # [0, 1]에서 0.6은 1, 0.3+0.3은 0. [1, 2]에서 1.2는 1, 0.6+0.6은 2.
    for i, (section, a) in enumerate(zip(project["sections"], (.2, .4, .8))):
        section.update(station_m=i, cut_m2=2*a, soil_m2=a, ripping_m2=a)
    for item in project["materials"]:
        item.update(overlap="separate", overlap_m3=0, reusable_bank_m3=0)
    project["materials"][0].update(other_fill_m3=2, backfill_m3=4)
    t = calculate(project["sections"], project["policy"])
    assert t["totals"]["cut_m3"] == t["totals"]["soil_m3"] + t["totals"]["ripping_m3"] == 2
    out = settle(project, t)
    assert out["balance"] is None and "절토" in str(out["issues"])


def test_partial_backfill_allocation_and_missing_factor_hold_only_related_fields(project):
    project["materials"][0]["backfill_m3"] = None
    out = result(project)
    assert out["issues"] and out["backfill_m3"] == 18
    assert out["balance"]["totals"]["generated_bank_m3"] == 45
    assert out["balance"]["totals"]["import_bank_m3"] is None
    project["materials"][0].update(backfill_m3=18, L=None)
    out = result(project)
    assert out["issues"] and out["balance"]["totals"]["import_bank_m3"] == 8.125
    assert out["balance"]["totals"]["import_loose_m3"] is None


def test_rounding_of_backfill_geometry_does_not_silently_override_ledger(project):
    project["policy"].update(rounding="round", digits=2)
    for row in project["sections"]:
        row["backfill_m2"] = 2.0001
    project["pipe"]["sections"] = [
        dict(station_m=x, source="합성", boundary=[dict(outer=[[0,0],[2.0001,0],[2.0001,1],[0,1]])])
        for x in (0, 4, 10)]
    out = result(project)
    assert out["pipe"]["gross_m3"] == pytest.approx(20.001)
    assert out["backfill_m3"] is None and out["issues"]
    assert out["balance"]["totals"]["required_bank_m3"] is None


@pytest.mark.parametrize("placeholder", ["미검토", "미확인", "UNKNOWN", " - "])
def test_placeholder_cannot_confirm_a_deduction_or_its_absence(project, placeholder):
    project["pipe"]["evidence"] = placeholder
    assert result(project)["backfill_m3"] is None
    del project["pipe"]
    project["no_pipe_evidence"] = placeholder
    assert result(project)["backfill_m3"] is None
