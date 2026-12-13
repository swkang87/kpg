"""판 비교용 합성 단면과 구간합 검산."""
from copy import deepcopy
import json

import pytest

from designcore.ledger import MEASURES, calculate
from designcore.ledger_changes import _FIELDS, compare


pytestmark = pytest.mark.unit


def section(i, cut=2, route="A", **items):
    return dict(alignment_id=route, station_id=str(i), station_m=i * 10, source="합성", cut_m2=cut, fill_m2=0,
                **items)


def result(revision, rows, **preferences):
    policy = dict(ground_state="post_demo", rounding="none", digits=2)
    policy.update(preferences)
    project = dict(format="KPG-ledger/1", project_id="검산", kind="road", revision=revision, name="합성",
                   horizontal_crs="로컬", vertical_datum="가상", policy=policy, sections=rows)
    return dict(format="KPG-ledger-result/1", version="1", project=project, input_sha256=revision * 64,
                pipe=None, balance=None, backfill_m3=0, changes=None, previous_sha256=None,
                **calculate(rows, policy))


def statuses(changes):
    return [r["status"] for r in changes["rows"]]


def test_only_adjacent_intervals_are_affected():
    assert MEASURES.keys() <= _FIELDS.keys()
    old = result("1", [section(i, sand_m2=1, clearing_m=1) for i in range(4)])
    new = result("2", [section(i, sand_m2=2 if i == 1 else 1, clearing_m=3 if i == 1 else 1) for i in range(4)])
    snapshot = deepcopy([old, new])
    changes = compare(old, new)
    assert [old, new] == snapshot
    assert json.loads(json.dumps(changes, allow_nan=False)) == changes
    assert statuses(changes) == ["unchanged", "changed", "affected", "unchanged"]
    assert [r["stale"] for r in changes["rows"]] == [False, True, True, False]
    assert "모래" in changes["rows"][1]["reasons"][0]
    assert [r["delta"]["sand_m3"] for r in changes["rows"]] == [None, 5, 5, 0]
    assert changes["totals"]["sand_m3"] == 10 and changes["totals"]["clearing_m2"] == 20
    assert changes["settlement"] == []


def test_before_after_and_separate_alignments_never_cross_propagate():
    def sections(before=2, after=3):
        return [section(0), section(1, before, face="before"), section(1, after, face="after"),
                section(2), section(0, route="B"), section(1, route="B")]

    old = result("1", sections())
    changes = compare(old, result("2", sections(before=1)))
    assert statuses(changes) == ["unchanged", "changed", "unchanged", "unchanged", "unchanged", "unchanged"]
    assert [r["delta"]["cut_m3"] for r in changes["rows"]] == [None, -5, 0, 0, None, 0]
    changes = compare(old, result("2", sections(after=4)))
    assert statuses(changes) == ["unchanged", "unchanged", "changed", "affected", "unchanged", "unchanged"]
    assert changes["rows"][2]["face"] == "after"
    assert changes["totals"]["cut_m3"] == 5


def test_insert_split_or_remove_merge_has_no_phantom_quantities():
    original = result("1", [section(0), section(2)])
    split = result("2", [section(0), section(1, cut=4), section(2)])
    for before, after, status, delta in ((original, split, "added", 20), (split, original, "removed", -20)):
        changes = compare(before, after)
        assert statuses(changes) == ["unchanged", status, "affected"]
        assert all(r["delta"]["cut_m3"] is None for r in changes["rows"])
        assert changes["totals"]["net_m3"] == delta
        assert changes["rows"][2]["before"]["cut_m3"] != changes["rows"][2]["after"]["cut_m3"]


def test_extensions_and_explicit_length_change_block_whole_totals():
    old = result("1", [section(0), section(1)])
    for rows in ([section(0), section(1), section(2)],
                 [section(0), section(1, distance_m=4)],
                 [section(0), section(1), section(0, route="B"), section(1, route="B")]):
        changes = compare(old, result("2", rows))
        assert changes["issues"] and all(n is None for n in changes["totals"].values())
        assert changes["rows"][-1]["delta"]["cut_m3"] is None


def test_position_is_not_a_join_key_or_authority_to_subtract():
    old = result("1", [section(0), section(1), section(2)])
    shifted = dict(section(1), station_m=11)
    changes = compare(old, result("2", [section(0), shifted, section(2)]))
    assert statuses(changes) == ["unchanged", "changed", "affected"]
    assert changes["rows"][1]["station_m"] == 11
    assert all(r["delta"]["cut_m3"] is None for r in changes["rows"])


def test_missing_vs_zero_and_floating_point_noise():
    old = result("1", [section(0, 0), section(1, 0)])
    for n in (None, 1e-16):
        changes = compare(old, result("2", [section(0, n), section(1, 0)]))
        assert statuses(changes) == ["changed", "affected"]
        assert changes["rows"][1]["before"]["cut_m3"] == 0
        assert changes["totals"]["cut_m3"] == (None if n is None else 5e-16)
    old = result("1", [section(0, 0.3), section(1)])
    equal = result("2", [section(0, 0.1 + 0.2), section(1)])
    assert statuses(compare(old, equal)) == ["unchanged", "unchanged"]


def test_display_precision_has_no_interval_effect_and_rounding_has():
    rows = [section(0, 0.12345), section(1)]
    old = result("1", rows)
    display = result("2", rows, total_digits=1, digits=1, reviewer="합성")
    changes = compare(old, display)
    assert changes["reasons"] and statuses(changes) == ["unchanged", "unchanged"]
    assert changes["totals"]["cut_m3"] == 0
    new = result("2", rows, rounding="truncate", digits=1)
    changes = compare(old, new)
    assert statuses(changes) == ["unchanged", "affected"]
    assert changes["totals"]["cut_m3"] == pytest.approx(-0.01725)


def test_settlement_is_independent_of_ledger_amounts():
    rows = [section(i, backfill_m2=1) for i in range(2)]
    old, new = result("1", rows), result("2", rows)
    for record, amount in ((old, 1), (new, 3)):
        record["project"].update(pipe={"gross_m3": 10, "method": str(amount)}, materials=[{"C": amount}])
        record.update(pipe=dict(deduction_m3=amount), backfill_m3=10-amount,
                      balance=dict(totals=dict(surplus_bank_m3=amount, import_bank_m3=None)))
    changes = compare(old, new)
    assert statuses(changes) == ["unchanged", "unchanged"] and len(changes["reasons"]) == 2
    assert changes["totals"]["backfill_m3"] == 0
    by_key = {q["key"]: q["delta"] for q in changes["settlement"]}
    assert by_key == {"deduction_m3": 2, "backfill_m3": -2, "surplus_bank_m3": 2}
    new.update(backfill_m3=None, balance=None)
    assert all(v["delta"] is None for v in compare(old, new)["settlement"] if v["key"] != "deduction_m3")


@pytest.mark.parametrize("key,value", [("project_id", "다른"), ("kind", "site"), ("revision", "1"),
                                      ("horizontal_crs", "공통"), ("vertical_datum", "다른 표고"),
                                      ("base_revision", "3"), ("format", "KPG-ledger/2")])
def test_wrong_lineage_and_datum_fail(key, value):
    rows = [section(0), section(1)]
    old, new = result("1", rows), result("2", rows)
    new["project"]["base_revision"] = "1"
    assert not compare(old, new)["issues"]
    new["project"][key] = value
    with pytest.raises(ValueError):
        compare(old, new)


def test_duplicate_identity_and_digest_fail():
    rows = [section(0), section(1)]
    old, new = result("1", rows), result("2", rows)
    new["input_sha256"] = old["input_sha256"]
    with pytest.raises(ValueError):
        compare(old, new)
    new["input_sha256"] = "2" * 64
    new["rows"].append(new["rows"][0])
    with pytest.raises(ValueError):
        compare(old, new)
