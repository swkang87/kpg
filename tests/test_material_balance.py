"""합성 수량만으로 중첩과 토량 변화율, 외부 반출입을 검산한다."""
from copy import deepcopy
import json
import math

import pytest

from designcore.material_balance import calculate

pytestmark = pytest.mark.unit


def material(name="soil", **changes):
    return dict(material_class=name, cut_m3=30, excavation_m3=12, overlap="partial",
                overlap_m3=5, backfill_m3=8, other_fill_m3=12, reusable_bank_m3=20,
                C=.8, L=1.25) | changes


def project(*rows):
    return dict(ground_state="post_demo", materials=list(rows))


def test_compact_and_bank_and_loose_do_not_mix():
    data = project(material())
    snapshot = deepcopy(data)
    report = calculate(data, 8)
    assert snapshot == data
    assert report["status"] == "계산" and not report["issues"]
    row, = report["materials"]
    assert report["totals"] == {
        "cut_m3": 30, "excavation_m3": 12, "overlap_m3": 5, "generated_bank_m3": 37,
        "backfill_m3": 8, "other_fill_m3": 12, "reusable_bank_m3": 20,
        "backfill_bank_m3": 10, "other_fill_bank_m3": 15, "required_bank_m3": 25,
        "reuse_bank_m3": 20, "surplus_bank_m3": 17, "import_bank_m3": 5,
        "backfill_loose_m3": 12.5, "other_fill_loose_m3": 18.75, "required_loose_m3": 31.25,
        "generated_loose_m3": 46.25, "reuse_loose_m3": 25,
        "surplus_loose_m3": 21.25, "import_loose_m3": 6.25}
    assert all(row[k] == v for k, v in report["totals"].items())
    assert json.loads(json.dumps(report, allow_nan=False)) == report


def test_materials_are_balanced_before_summing():
    # 토사는 부족, 리핑암은 잉여, 발파암은 재사용 부적합이다.
    rows = [material("soil", overlap="included", overlap_m3=None),
            material("ripping_rock", overlap="separate", overlap_m3=0, reusable_bank_m3=40,
                     backfill_m3=4, other_fill_m3=8, C=1.2, L=1.5),
            material("blasting_rock", reusable_bank_m3=0, backfill_m3=0, other_fill_m3=0, C=1, L=2)]
    out = calculate(project(*rows), 12)
    a, b, c = out["materials"]
    assert [r["material_class"] for r in (a, b, c)] == ["soil", "ripping", "blasting"]
    assert [r["generated_bank_m3"] for r in (a, b, c)] == [30, 42, 37]
    assert [r["reuse_bank_m3"] for r in (a, b, c)] == [20, 10, 0]
    totals = out["totals"]
    assert totals["import_bank_m3"] == 5
    assert totals["surplus_bank_m3"] == 10 + 32 + 37
    assert totals["surplus_loose_m3"] == 10*1.25 + 32*1.5 + 37*2
    assert totals["required_bank_m3"] == totals["reuse_bank_m3"] + totals["import_bank_m3"]
    assert totals["generated_bank_m3"] == totals["reuse_bank_m3"] + totals["surplus_bank_m3"]


def test_trench_partial_even_if_entire_road_cut_inside_trench():
    out = calculate(project(material(cut_m3=5, reusable_bank_m3=0)), 8)
    assert out["totals"]["generated_bank_m3"] == 12
    assert out["totals"]["import_bank_m3"] == 25


@pytest.mark.parametrize("changes,missing,known", [
    (dict(overlap="unknown", overlap_m3=None), "generated_bank_m3", "required_bank_m3"),
    (dict(C=None), "required_bank_m3", "generated_loose_m3"),
    (dict(L=None), "import_loose_m3", "import_bank_m3"),
    (dict(backfill_m3=None), "required_bank_m3", "other_fill_bank_m3"),
    (dict(reusable_bank_m3=None), "reuse_bank_m3", "generated_bank_m3"),
])
def test_withheld_totals_are_not_partial_sums(changes, missing, known):
    out = calculate(project(material(), material("blasting", **changes)), 16)
    assert out["status"] == "미검토" and out["issues"]
    assert out["materials"][1]["status"] == "미검토"
    assert out["totals"][missing] is None
    assert out["totals"][known] is not None
    assert out["totals"]["import_loose_m3"] is None


def test_omitted_reuse_and_allocation_are_not_full_reuse_or_zero():
    row = material()
    for key in ("reusable_bank_m3", "backfill_m3", "C", "L"):
        del row[key]
    out = calculate(project(row), 0)
    assert out["status"] == "미검토" and out["totals"]["reuse_bank_m3"] is None
    assert out["totals"]["backfill_m3"] is None
    no_net = calculate(project(material()), None)
    assert no_net["status"] == "미검토" and no_net["totals"]["required_bank_m3"] is None


def test_allocation_ignores_only_float_noise():
    a, b = material(backfill_m3=.1), material("ripping", backfill_m3=.2)
    assert calculate(project(a, b), .3)["status"] == "계산"
    for rows, net in [([a, b], .30001), ([a, b], .29999), ([a, b | dict(backfill_m3=None)], .09),
                      ([material(backfill_m3=1e-15)], 0)]:
        with pytest.raises(ValueError, match="배분"):
            calculate(project(*rows), net)


@pytest.mark.parametrize("changes", [
    dict(overlap="included", cut_m3=5, overlap_m3=None),
    dict(overlap="included"), dict(overlap="separate"), dict(overlap="unknown"),
    dict(overlap="other"), dict(overlap_m3=0), dict(overlap_m3=12),
    dict(overlap_m3=None), dict(overlap_m3=31), dict(cut_m3=3),
    dict(reusable_bank_m3=38), dict(material_class="asphalt"), dict(waste_m3=3),
    dict(C=0), dict(L=-1), dict(C=True), dict(L=1e308), dict(C=1e-308), dict(L=10**500),
    dict(cut_m3=False), dict(excavation_m3=float("inf")), dict(other_fill_m3=float("nan")),
    dict(overlap_m3="5"), dict(backfill_m3=-1), dict(cut_m3=1e308, excavation_m3=1e308)
])
def test_invalid_inputs_do_not_issue_quantities(changes):
    with pytest.raises(ValueError) as exc:
        calculate(project(material(**changes)), 8)
    str(exc.value).encode("cp949")


@pytest.mark.parametrize("data", [
    None, {}, project(), project({}), project(None), project(material()) | dict(ground_state="pre_demo"),
    project(material()) | dict(asphalt_m3=2), project(material(), material()),
    project(material("ripping_rock"), material("ripping"))
])
def test_ground_must_be_post_demo_and_materials_unique(data):
    with pytest.raises(ValueError):
        calculate(data, 16)


@pytest.mark.parametrize("net", [-1, "8", math.nan, math.inf, True])
def test_net_must_be_valid(net):
    with pytest.raises(ValueError):
        calculate(project(material()), net)


def test_confirmed_zero_is_distinct_from_unchecked_quantities():
    row = material(cut_m3=0, excavation_m3=0, overlap="separate", overlap_m3=0,
                   reusable_bank_m3=0, backfill_m3=0, other_fill_m3=0)
    out = calculate(project(row), 0)
    assert out["status"] == "계산" and all(v == 0 for v in out["totals"].values())


def test_totals_cannot_overflow_even_if_each_material_passes():
    rows = [material(name, cut_m3=1e308, L=1) for name in ("soil", "ripping")]
    with pytest.raises(ValueError, match="합계"):
        calculate(project(*rows), 16)
