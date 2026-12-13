"""합성 원곡선 도로와 두 블록 단지를 손계산한 단면·체적에 대조한다."""
from copy import deepcopy
import json
from math import pi, sqrt
from pathlib import Path

import pytest

from kpg.design_document import Document
from kpg.design_history import restore_history


pytestmark = pytest.mark.unit
EXAMPLES = Path(__file__).resolve().parents[1] / "examples/design"


def _check_sections(rows, stations, cuts, fills):
    """시점에서 새로 누계하고 10 m 구간에만 양단면평균법을 적용한다."""
    for i, (row, station, cut, fill) in enumerate(zip(rows, stations, cuts, fills, strict=True)):
        assert not row["issue"]
        assert row["station_m"] == pytest.approx(station)
        assert (row["cut_m2"], row["fill_m2"]) == pytest.approx((cut, fill))
        if i == 0:
            assert row["length_m"] is row["cut_m3"] is row["fill_m3"] is None
        else:
            assert row["length_m"] == pytest.approx(10)
            assert row["cut_m3"] == pytest.approx(5 * (cuts[i-1] + cut))
            assert row["fill_m3"] == pytest.approx(5 * (fills[i-1] + fill))


def _road(record, edited):
    rows = record["sections"]
    assert all(r["face"] == "single" and r["ground_z_m"] == pytest.approx(30) for r in rows)
    # 30 m 직선 + 반지름 80/π의 직각 좌회전 + 30 m 직선.
    radius = 80 / pi
    x = radius / sqrt(2)
    assert (rows[5]["e_m"], rows[5]["n_m"]) == pytest.approx((30 + x, radius - x))
    assert (rows[-1]["e_m"], rows[-1]["n_m"]) == pytest.approx((30 + radius, 30 + radius))
    # 포장 하부 양끝과 지반의 높이차. 이 두 판은 모든 단면이 한쪽 부호다.
    height = ([-1, -.75, -.5, -.25, 0, .25, .4, .55, .7, .85, 1] if edited else
              [-1, -.8, -.6, -.4, -.2, 0, .2, .4, .6, .8, 1])
    cuts = [-8*h - .4 + h*h if h < 0 else 0 for h in height]
    fills = [8*h + .4 + 1.5*h*h if h >= 0 else 0 for h in height]
    _check_sections(rows, range(0, 101, 10), cuts, fills)


def _site(record, edited):
    north, south = record["rows"][:6], record["rows"][6:]
    assert record["stations_m"] == list(range(0, 81, 10))
    for name, rows in (("북측", north), ("남측", south)):
        assert all(r["block_id"] == name for r in rows)
        assert [r["face"] for r in rows] == ["after", *["single"]*4, "before"]
    # 북측은 폭이 다른 양 끝의 단면과 1:1 삼각형 사면 두 개를 더한다.
    h = .5 if edited else 1
    cuts = [width*h + h*h for width in (10, 18, 18, 18, 18, 10)]
    _check_sections(north, range(10, 61, 10), cuts, [0]*6)
    # 남측은 사면 없이 15 m 폭의 양 끝에서 각각 0.85 m, 1.15 m 성토한다.
    _check_sections(south, range(20, 71, 10), [0]*6, [15]*6)
    assert {s["block_id"]: s["area_m2"] for s in record["summaries"]} == {"북측": 820, "남측": 750}


@pytest.mark.parametrize("name,field,index,elevation,before,after,check", [
    ("road", "profile", 1, 30.75, (199, 247.5), (159.75, 319.5625), _road),
    ("site", "blocks", 0, 29.5, (870, 750), (422.5, 750), _site),
])
def test_trial_preview_saved_revision_and_ledger(tmp_path, name, field, index, elevation,
                                                 before, after, check):
    path = EXAMPLES / f"trial_{name}.json"
    doc = Document(path)
    state = deepcopy(doc.initial)
    state.project[field][index]["elevation_m"] = elevation
    for edited, project, expected in ((False, doc.initial, before), (True, state, after)):
        record = doc.preview(project)
        assert record["quantity_complete"]
        assert (record["cut_m3"], record["fill_m3"]) == pytest.approx(expected)
        check(record, edited)

    saved, report = doc.save(state, tmp_path / "검산 결과", note="계획고 조정")
    reopened, _, preview, _, _ = restore_history(saved / "history.json")
    check(reopened.baseline, False)
    check(preview, True)
    output = saved / "output"
    assert (output / "ledger.xlsx").is_file()
    base = json.loads((output / "ledger_previous.json").read_bytes())
    new = json.loads((output / "ledger.json").read_bytes())
    assert base["status"] == new["status"] == "review"
    for key, old_value, new_value in zip(("cut_m3", "fill_m3"), before, after, strict=True):
        assert base["totals"][key] == pytest.approx(old_value)
        assert new["totals"][key] == pytest.approx(new_value)
        assert report[key]["delta"] == pytest.approx(new_value - old_value)
        assert new["changes"]["totals"][key] == pytest.approx(new_value - old_value)
