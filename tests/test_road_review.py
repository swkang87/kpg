"""59-11~13. 계산에 쓰지 않은 야장, 한 측점의 수정과 양옆 구간을 분리해 본다."""
from copy import deepcopy
from pathlib import Path

import pytest

from designcore.fieldbook import COLUMNS
from kpg.design_document import Document
from kpg.design_overlay import Comparison
from kpg.design_section import with_edit
from kpg.road_review import Review, center, current_heights, profile_pairs, read_fieldbook

SOURCE = Path(__file__).resolve().parents[1] / "examples/design/road_edit.json"


@pytest.fixture
def road():
    doc = Document(SOURCE)
    i = next(i for i, r in enumerate(doc.baseline["sections"]) if r["station_m"] == 120 and r["face"] == "after")
    return doc, i


def test_read_only_fieldbook_after_first_calculation(road, tmp_path):
    doc, i = road
    old = deepcopy(doc.baseline)
    path = tmp_path/"야장.csv"
    path.write_text(",".join(COLUMNS)+"\n"+"".join(
        f"본선,STA120,120,{face},120,{role},{seq},{x},{z}\n"
        for face in ("before", "after") for role, z in (("ground", 52), ("design", 51))
        for seq, x in ((1, -3), (2, 4))), encoding="utf-8-sig")
    with pytest.raises(ValueError, match="표고 기준"):
        read_fieldbook(path, "본선", old["sections"], confirmed=False)
    with pytest.raises(ValueError, match="노선"):
        read_fieldbook(path, "다른 노선", old["sections"], confirmed=True)
    ref = read_fieldbook(path, "본선", old["sections"], confirmed=True)
    path.unlink()
    rows = old["sections"]
    pairs = list(profile_pairs(Comparison(old, ref), rows, "본선", "reference"))
    assert pairs[i-1] == pairs[i] == (52, 51)
    assert pairs[i+1] == (None, None)
    assert current_heights(rows[i], "reference")[1] == pytest.approx(rows[i]["design_z_m"]-.35)
    assert doc.preview(doc.initial) == doc.baseline == old
    assert "reference" not in doc.initial.project


def test_no_extrapolation_or_ambiguous_wall():
    assert center([(1, 3), (3, 1)]) is None
    assert center([(-1, 2), (0, 4), (0, 6), (1, 8)]) is None
    assert center([(-2, 4), (1, 1)]) == 2
    assert center([(0, 0), (1, 1)]) == 0


@pytest.mark.parametrize("values,area,volume", [
    ({"right_width_m": 4.75}, -.166553082248, -1.24914811686),
    ({"left_slope_pct": 3}, .628654141096, 4.71490605822),
    ({}, 0, 0),
])
def test_adjacent_intervals(road, values, area, volume):
    doc, i = road
    old = doc.baseline
    edited = with_edit(doc.initial, old["sections"][i], values)
    new = doc.preview(edited)
    review = Review(old, new)
    assert [x.delta[0] for x in review.changes(i)] == [0]*5
    assert [x.delta[1] for x in review.changes(i)] == pytest.approx([area, 0, 0, volume, volume], abs=1e-8)
    assert [x.delta[1] for x in review.changes(i-1)] == pytest.approx([0, 0, 0, volume, volume], abs=1e-8)
    assert list(review.changes(0))[1].reason == "구간 없음"
    assert list(review.changes(len(review.rows)-1))[-2].reason == "구간 없음"


def test_moved_station_missing_or_resegmented_is_not_zero(road):
    doc, i = road
    old = doc.baseline
    new = deepcopy(old)
    rows = new["sections"]
    rows[i]["right_n"] *= -1
    rows[i+1]["length_m"] += .5
    assert list(profile_pairs(Comparison(old), rows, "본선", "before"))[i] == (None, None)
    changes = list(Review(old, new).changes(i))
    assert changes[0].reason and changes[0].delta == (None, None)
    assert changes[3].reason and changes[3].delta == (None, None)
    rows[i+1]["fill_m2"] = None
    assert list(Review(old, new).changes(i+1))[0].display()[1] == "보류"
