"""사전 대상·초소량·철거·장거리 반올림 반례."""
import json
from pathlib import Path
from shutil import copyfile

from openpyxl import load_workbook
import pytest

from kpg import design_road, trial_protocol, trial_register
from kpg.design_task import _save
from kpg.design_audit_io import COLUMNS
from kpg.report import write_csv
from kpg.trial_compare import score

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1]/"examples/design"


def _case(values, **overrides):
    scope = [dict(station_m=0, face="single", extent=None)]
    rows = []
    for i, (ref, actual) in enumerate(values, 1):
        scope.append(dict(station_m=i, face="single", extent=1))
        rows.append(dict(alignment_id="A", item="cut", station_m=i, face="single",
                         reference_volume_m3=ref, kpg_volume_m3=actual, delta_volume_m3=actual-ref))
    rule = dict(volume_rate=1, max_abs_m3=5, max_total_m3=10, max_total_rate=10,
                max_rate=.2, small_below_m3=1, small_max_m3=.1)
    rule.update(overrides)
    summary, entries = score(dict(kind="road", scope={"A": scope}, limits=dict(extent_rate=1, cut=rule)), rows)
    return summary[0], entries[0]


def test_small_and_zero():
    for ref, value in ((.4, 3), (.5, 2)):
        result, row = _case([(ref, value)], small_max_m3=3)
        assert "구간 상대차 초과" in result["reasons"]
        assert row["delta_rate"] == pytest.approx((value-ref)/ref)
    result, row = _case([(.01, .03)])
    assert row["delta_rate"] == pytest.approx(2) and not row["check"]
    assert result["status"] == "수치 충족"
    result, row = _case([(0, .5)])
    assert result["delta_rate"] is row["delta_rate"] is None
    assert result["reasons"] == "소량 절대차 초과"


def test_rounding_preserves_raw_and_both_peak_positions():
    result, _ = _case([(75, 80), (75, 70)])
    assert result["delta_m3"] == 0 and result["absolute_m3"] == 10
    assert result["peak"] == "1 single, 2 single"
    series = [(1, 1.049)]*400
    assert "총량 절대차" in _case(series, max_total_m3=1)[0]["reasons"]
    result, row = _case(series, max_total_m3=1, rounding=dict(mode="nearest", digits=1, basis="합성 반올림"))
    assert result["status"] == "보류" and result["recorded_delta_m3"] == 0
    assert result["judged_delta_m3"] == pytest.approx(19.6)
    assert result["delta_m3"] == pytest.approx(19.6) and row["kpg_m3"] == 1.049
    assert _case([(1, 1.05)], rounding=dict(mode="nearest", digits=1, basis="합성"))[1]["adjusted_m3"] == 1.1
    assert _case([(1, 1.05)], rounding=dict(mode="truncate", digits=1, basis="합성"))[1]["adjusted_m3"] == 1


def _read(name):
    return json.loads((EXAMPLE/name).read_bytes())


@pytest.mark.parametrize("length,with_ref", [(20, True), (100, True), (100, False)])
def test_removal_end_to_end(tmp_path, length, with_ref):
    project = _read("trial_road.json")
    copyfile(EXAMPLE/"trial_points.csv", tmp_path/"trial_points.csv")
    alignment = _read("trial_alignment.json")
    alignment["ips"] = [dict(e_m=s, n_m=0) for s in (0, length)]
    _save(tmp_path/"trial_alignment.json", alignment)
    side = dict(width_m=3, slope_pct=0)
    template = dict(left=side, right=side, pavement_m=.3, removal=dict(left_m=1.5, right_m=1.5, depth_m=.105))
    project.update(profile=[dict(station_m=s, elevation_m=30) for s in (0, length)],
                   work_items={}, template="합성", templates={"합성": template})
    path = tmp_path/"road.json"
    _save(path, project)
    folder, result = design_road.run(path, tmp_path)
    line = project["alignment_id"]
    scope, refs, sections = [], [], []
    for s in range(0, length+1, 10):
        segment = 10 if s else None
        scope.append(dict(station_m=s, face="single", extent=segment))
        sections.append(dict(line=line, station_m=s, face="single", e_m=s, n_m=0, right_e=0, right_n=-1,
                             ground=[[-3, 30], [3, 30]], design=[[-3, 29.7], [3, 29.7]],
                             stripped=[[-3, 30], [-1.5, 30], [-1.5, 29.9], [1.5, 29.9], [1.5, 30], [3, 30]]))
        for item, area in (("cut", 1.5), ("fill", 0), ("removal", .3)):
            if with_ref or item != "removal":
                refs.append(dict(alignment_id=line, station_m=s, face="single", item=item, scope="same",
                                 area_m2=area, length_m=segment, volume_m3=area*segment if segment else None,
                                 source_cell=f"합성 {item} {s}"))
    _save(tmp_path/"sections.json", dict(horizontal_crs=project["horizontal_crs"], length_unit="m",
                                         vertical_datum=project["vertical_datum"], sections=sections))
    rule = dict(volume_rate=.95, max_abs_m3=.2, max_total_m3=1, max_total_rate=.02, max_rate=.06)
    plan = dict(_read("trial_protocol.json"), kind="road", design="road.json", field_id="합성 직선",
                reference="quantities.csv", sections="sections.json", scope={line: scope},
                section_limits=dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.01),
                removal_scope=dict(boundary="기존 포장 전폭", intervals=list(range(1, len(scope)))),
                limits=dict(extent_rate=.95, cut=rule, fill=rule, removal=rule))
    write_csv(tmp_path/plan["reference"], COLUMNS, refs)
    db = tmp_path/"road.db"
    trial_register.initialize(db, _read("trial_registry.json"))
    _save(tmp_path/"plan.json", plan)
    key = trial_protocol.freeze(db, tmp_path/"plan.json")["stream"]
    trial_protocol.submit(db, key, folder)
    out, trial = trial_protocol.unseal(db, key, tmp_path)
    cut, fill, removal = trial["summaries"]
    assert not any(s["holds"] for s in trial["sections"])
    assert not trial["field_approved"] and removal["status"] == "보류"
    assert cut["kpg_m3"] == pytest.approx(1.485*length) and fill["kpg_m3"] == 0
    assert trial["intervals"][-1]["kpg_m3"] == pytest.approx(3.15)
    if with_ref:
        assert removal["kpg_m3"] == pytest.approx(.315*length)
        assert "총량 차율 초과" in removal["reasons"]
        assert ("총량 절대차" in removal["reasons"]) == (length == 100)
        assert removal["delta_rate"] == pytest.approx(.05)
        assert removal["max_m3"] == pytest.approx(.15)
    else:
        assert "철거 기준 미입력" in removal["reasons"]
        assert removal["volume_rate"] is None
    book = load_workbook(out/"comparison.xlsx", read_only=True)
    try:
        assert book["비교 범위"]["B6"].value == "아스콘 철거"
        assert book["구간 대조"].max_row == (length//10)*3+2
    finally:
        book.close()


def test_raw_sum_is_decisive_and_allowance_is_explicit():
    from random import Random
    policy = dict(max_total_m3=1, max_total_rate=.02, max_rate=.1, max_abs_m3=.2)
    rounding = dict(mode="nearest", digits=1, basis="기입 근거", allowance_k=3)
    r, first = _case([(1, 1.049)]*400, rounding=rounding, **policy)
    assert not first["check"] and r["recorded_delta_m3"] == 0
    assert r["delta_rate"] == pytest.approx(.049) and r["allowance_m3"] == 0
    assert "총량 차율" in r["reasons"] and "총량 절대" in r["reasons"]
    assert r["direction"] == "증가 400 / 감소 0 / 대조 400"
    for seed in range(10):
        random = Random(seed)
        pairs = [(round(v, 1), v) for v in (random.uniform(1, 10) for _ in range(400))]
        s, _ = _case(pairs, rounding=rounding, **policy)
        assert s["allowance_m3"] == pytest.approx(3**.5) and s["status"] == "수치 충족"
    assert "총량 절대차" in _case(pairs, rounding=dict(rounding, allowance_k=0), **policy)[0]["reasons"]
    with pytest.raises(ValueError, match="통계 여유"):
        _case(pairs, rounding=dict(rounding, mode="truncate"), **policy)
    s, _ = _case([(1, 1.09)]*400, rounding=dict(mode="truncate", digits=1, basis="기입 근거"), **policy)
    assert s["status"] == "보류" and s["recorded_delta_m3"] == 0
