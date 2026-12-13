"""종단면의 누가거리·측선, 구간 중간 계획고, 전후 단면과 미산정 구간을 검산한다."""
from itertools import pairwise
from pathlib import Path

import pytest

from designcore.revisions import fingerprint
from designcore.road import build_profile
from kpg.config import InputError
from kpg.design_document import Document
from kpg.road_profile_sheets import Signature, build

pytestmark = pytest.mark.unit
EXAMPLES = Path(__file__).resolve().parents[1]/"examples"/"design"
CFG = dict(profile_paper="A3", profile_scale_x=500, profile_scale_y=100)


def _road(name):
    doc = Document(EXAMPLES/(name+".json"))
    rows = [dict(r, sheet_id=f"S{i:04d}") for i, r in enumerate(doc.baseline["sections"], 1)]
    return rows, doc.initial.project, doc.line


def test_profile_spans_join_with_same_station_and_distinct_faces():
    rows, project, line = _road("road_edit")
    issues = []
    left, right = build(rows, project, line, CFG, issues)
    assert not issues
    assert left.origins[-1]["station"] == right.origins[0]["station"]
    assert [o["station"] for o in left.origins+right.origins[1:]] == [r["sheet_id"] for r in rows]
    before, after = [o for o in right.origins if o["x_m"] == 120]
    assert before["paper_x_mm"] == after["paper_x_mm"]
    labels = {value: x for _, x, _, _, value in right.texts}
    assert labels["S0010 직전"] < labels["S0011 직후"]
    assert any("VCL 90.000 m" in v and "+1.500%" in v for v in labels)
    # 44.477 m와 45 m를 합치거나 측점의 도상 위치를 벌리지 않는다.
    a, b = left.origins[3:5]
    assert b["paper_x_mm"]-a["paper_x_mm"] == pytest.approx(2*(45-a["x_m"]))


def test_profile_samples_true_vertical_curve_without_intermediate_sections():
    rows, project, line = _road("road")
    ends = [rows[0], dict(rows[-1], length_m=120)]
    page, = build(ends, project, line, CFG, [])
    samples = max((points for layer, points in page.lines if layer == "DESIGN"), key=len)
    base, end = page.origins
    assert end["paper_x_mm"]-base["paper_x_mm"] == pytest.approx(240)
    assert end["paper_y_mm"]-base["paper_y_mm"] == pytest.approx(6)
    profile = build_profile(project["profile"])
    assert len(samples) > 5
    for (x, z), (xx, zz) in pairwise(samples):
        sta = ((x+xx)/2-base["paper_x_mm"])/2
        level = base["y_m"]+((z+zz)/2-base["paper_y_mm"])/10
        assert level == pytest.approx(profile.at(sta), abs=.002)


def test_profile_keeps_shifted_axis_and_breaks_across_missing_ground():
    rows, project, line = _road("trial_road")
    rows[5].update(ground_z_m=None, axis_station_m=50.123)
    issues = []
    page, = build(rows, project, line, CFG, issues)
    assert "S0006" in issues[0]
    text = [r[-1] for r in page.texts]
    assert "50.123" in text and "미산정" in text
    gap = page.origins[5]["paper_x_mm"]
    assert all(max(x for x, y in points) < gap or min(x for x, y in points) > gap
               for layer, points in page.lines if layer == "GROUND")


def test_profile_rejects_scale_overflow_or_mismatched_fh():
    rows, project, line = _road("trial_road")
    with pytest.raises(InputError, match="축척"):
        build(rows, project, line, dict(CFG, profile_scale_x=20), [])
    rows[2]["design_z_m"] += .1
    with pytest.raises(InputError, match="계획고"):
        build(rows, project, line, CFG, [])


def test_span_signature_detects_change_between_equal_endpoints_only():
    points = [dict(station_m=0, elevation_m=30), dict(station_m=50, elevation_m=31),
              dict(station_m=100, elevation_m=30)]
    before = Signature(dict(profile=points))
    points[1]["curve_length_m"] = 40
    after = Signature(dict(profile=points))
    assert before.span_signature(0, 30) == after.span_signature(0, 30)
    assert before.span_signature(70, 100) == after.span_signature(70, 100)
    assert before.span_signature(30, 70) != after.span_signature(30, 70)
    assert [50, 30.8] in after.span_signature(30, 70)
    assert after.span_signature(70, 70) == []
    points[1]["station_m"] = 50.0
    equivalent = Signature(dict(profile=points))
    assert fingerprint(after.span_signature(30, 70)) == fingerprint(equivalent.span_signature(30, 70))


def test_decimal_vertical_tangent_does_not_change_neighboring_spans():
    points = [dict(station_m=0, elevation_m=1), dict(station_m=45.7, elevation_m=2),
              dict(station_m=100, elevation_m=1)]
    before = Signature(dict(profile=points))
    points[1]["curve_length_m"] = 8.8
    after = Signature(dict(profile=points))
    assert before.span_signature(0, 41.3) == after.span_signature(0, 41.3)
    assert before.span_signature(50.1, 100) == after.span_signature(50.1, 100)
