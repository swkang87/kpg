"""합성 IP·VPI 제원과 항목별 검토·편집·재열기 회귀 검사. 실제 과업 승인과 무관하다."""
import csv
from copy import deepcopy
import json
from math import pi
from pathlib import Path
import shutil

import pytest

pytest.importorskip("jsonschema")

from designcore.alignment import build_alignment
from designcore.project import resource
from designcore.road_review import changes, review_rows
from kpg import design_road
from kpg.design_checks import acknowledge
from kpg.design_document import Document

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "design"
OPTIONS = dict(reviewer="합성 검토자", scope="시험 노선", road_type="합성 도로",
               design_speed_kmh=60, confirmed=True)


def axis(*points, start=0):
    return build_alignment([dict(zip(("e_m", "n_m", "radius_m"), p)) for p in points], start)


def data(*profile):
    return dict(alignment_id="A", horizontal_crs="합성", vertical_datum="합성",
                profile=[dict(zip(("station_m", "elevation_m", "curve_length_m"), p)) for p in profile])


def check(d, plan, **options):
    rows = review_rows(d, plan, [])
    row, = rows
    assert row["status"] == "미검토" and not row["stale"]
    acknowledge(d, rows, row["uid"], **(OPTIONS | options))
    assert rows == [row] and row["status"] == "미검토"
    return review_rows(d, plan, [])[0]


@pytest.mark.parametrize("sign", (1, -1))
@pytest.mark.parametrize("delta,expected", [(-.01, "하한 미달"), (0, "하한 충족"), (.01, "하한 충족")])
def test_horizontal_from_real_quarter_arc(sign, delta, expected):
    r = 140 + delta
    line = axis((0, 0), (250, 0, r), (250, sign*250))
    row = check(data((0, 1), (500, 1)), line, max_superelevation_pct=6)
    assert row["status"] == expected and row["source"] == "IP"
    assert row["radius_m"] == r
    assert row["start_m"] == pytest.approx(250-r)
    assert row["end_m"]-row["start_m"] == pytest.approx(pi*r/2)
    assert row["standard"]["clause"] == "제19조"


@pytest.mark.parametrize("g,limit", [(1, 50), (1.25, 50), (2, 80)])
@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("delta,expected", [(-.01, "하한 미달"), (0, "하한 충족"), (.01, "하한 충족")])
def test_vertical_floor_and_change_per_percent(g, limit, sign, delta, expected):
    d = data((0, 10), (100, 10+sign*g, limit+delta), (200, 10))
    row = check(d, axis((0, 0), (200, 0)))
    assert row["status"] == expected and row["source"] == "VPI"
    assert row["vcl_m"] == limit + delta
    assert (row["grade_in_pct"], row["grade_out_pct"]) == (sign*g, -sign*g)
    assert row["geometry"]["direction"] == ("볼록" if sign > 0 else "오목")
    assert row["standard"]["clause"] == "제27조"


@pytest.mark.parametrize("values,status", [
    (dict(confirmed=False), "미검토"),
    (dict(exception_reason="별도 검토 필요"), "예외 검토"),
    (dict(design_speed_kmh=70), "미검토"),
    (dict(max_superelevation_pct=8), "미검토"),
])
def test_confirmation_is_not_a_general_approval(values, status):
    line = axis((0, 0), (250, 0, 139), (250, 250))
    row = check(data((0, 1), (500, 1)), line, **({"max_superelevation_pct": 6} | values))
    assert row["status"] == status


def test_changed_length_and_actual_location_when_id_is_stable():
    d = data((0, 5), (100, 6, 50), (200, 5))
    plan = axis((0, 0), (200, 0))
    initial = check(d, plan)
    moved = review_rows(d, axis((0, 1), (200, 1)), [])[0]
    assert initial["station_m"] == moved["station_m"] and moved["uid"] == initial["uid"]
    assert moved["status"] == "재검토 필요" and moved["calculated_status"] == "하한 충족"
    d["profile"][1]["curve_length_m"] = 49.99
    revised = review_rows(d, plan, [])[0]
    assert revised["stale"] and revised["calculated_status"] == "하한 미달"
    assert revised["history"][-1]["before"]["vcl_m"] == 50


def test_upstream_radius_change_does_not_stale_unaffected_upstream_items():
    d = data((0, 1), (50, 2, 20), (100, 1), (2000, 1))
    points = [(0, 0), (300, 0, 140), (300, 500, 140), (800, 500, 140), (800, 900)]
    first = review_rows(d, axis(*points), [])
    points[2] = (300, 500, 145)
    after = review_rows(d, axis(*points), [], first)
    assert [item["stale"] for item in after] == [False, True, True, False, False]
    assert first[2]["radius_m"] == after[2]["radius_m"]
    assert first[2]["start_m"] != after[2]["start_m"]
    assert [e["uid"] for e in changes(first, after)] == [first[1]["uid"], first[2]["uid"]]
    shifted = review_rows(d, axis(*points, start=1), [], after)
    assert shifted[0]["stale"] and shifted[0]["start_m"] == after[0]["start_m"] + 1


def test_new_removed_and_renumbered_vertical_elements():
    plan = axis((0, 0), (400, 0))
    d = data((0, 0), (200, 2, 50), (400, 0))
    initial = check(d, plan, exception_reason="확인 필요", review_note="메모")
    # 기존 VPI 앞쪽의 같은 경사 구간에 점을 추가해도 기존 형상은 그대로다.
    d["profile"].insert(1, dict(station_m=100, elevation_m=1))
    unchanged, = review_rows(d, plan, [])
    assert unchanged["uid"] == initial["uid"] and unchanged["index"] == 2
    assert unchanged["status"] == "예외 검토" and not unchanged["stale"]
    d["profile"][1]["elevation_m"] = 4
    new, adjacent = review_rows(d, plan, [])
    assert new["status"] == "미검토" and new["vcl_m"] == 0 and not new["review_note"]
    assert adjacent["stale"] and adjacent["review_note"] == "메모"
    after = review_rows(data((0, 0), (400, 0)), plan, [], [new, adjacent])
    assert after == []
    removed = changes([new, adjacent], after)
    assert [item["reason"] for item in removed] == ["삭제", "삭제"]
    assert removed[1]["before"]["exception_reason"] == "확인 필요"


@pytest.fixture
def road(tmp_path):
    pytest.importorskip("scipy")
    for p in EXAMPLE.glob("road_edit*"):
        shutil.copyfile(p, tmp_path/p.name)
    return tmp_path / "road_edit.json"


def approve_pair(doc):
    radius, vertical = doc.baseline["reviews"]
    a = doc.review(doc.initial, radius["uid"], max_superelevation_pct=6,
                   review_note="보존할 메모", exception_reason="모의 예외", **OPTIONS)
    return doc.review(a, vertical["uid"], review_note="종단 기록", **OPTIONS)


def read(path):
    return json.loads(path.read_bytes())


def test_edit_save_replay_reconfirm_and_cancel(road, tmp_path):
    doc = Document(road)
    original = deepcopy(doc.initial)
    accepted = approve_pair(doc)
    saved = doc.preview(accepted)
    assert doc.initial == original
    old_r, old_v = saved["reviews"]
    assert old_r["status"] == "예외 검토" and old_v["status"] == "하한 충족"
    revised = deepcopy(accepted)
    revised.project["templates"]["기본"]["left"]["width_m"] += .1
    assert doc.preview(revised)["reviews"] == saved["reviews"]
    revised.project["profile"][1]["curve_length_m"] = 48
    r, v = doc.preview(revised)["reviews"]
    assert old_r == r and v["stale"] and v["calculated_status"] == "하한 미달"
    assert doc.preview(accepted) == saved
    root, _ = doc.save(revised, tmp_path)
    record = read(root/"output"/"road.json")
    assert record["reviews"] == [r, v]
    assert read(root/"changes.json")["review_changes"] == read(root/"output"/"review_changes.json")
    with (root/"output"/"geometry_reviews.csv").open(encoding="utf-8-sig") as f:
        assert [a["status"] for a in csv.DictReader(f)] == ["예외 검토", "재검토 필요"]
    loaded = Document(root/"input"/"road.json")
    assert loaded.baseline == doc.preview(revised)
    reviewed = loaded.review(loaded.initial, v["uid"], **OPTIONS)
    updated = loaded.preview(reviewed)["reviews"]
    assert updated[0] == old_r
    assert not updated[1]["stale"] and updated[1]["status"] == "하한 미달"
    assert updated[1]["review_note"] == "종단 기록"
    assert updated[1]["history"][-1]["before"]["status"] == "재검토 필요"
    path, report = loaded.save(reviewed, tmp_path)
    change, = report["review_changes"]
    assert change["uid"] == old_v["uid"] and change["reason"] == "담당자 확인"
    assert Document(path/"input"/"road.json").baseline["reviews"] == updated


def test_selected_edition_only_and_direct_road_replay(road, tmp_path):
    doc = Document(road)
    state = approve_pair(doc)
    root, _ = doc.save(state, tmp_path)
    path = root/"input"/"road.json"
    data = read(path)
    data["standards"][1]["edition"] = "가상 변경 판본"
    path.write_text(json.dumps(data), encoding="utf-8")
    out, result = design_road.run(path, tmp_path)
    radius, vertical = result["reviews"]
    assert radius == doc.preview(state)["reviews"][0]
    assert vertical["stale"] and vertical["calculated_status"] == "미검토"
    assert "근거" in vertical["reason"]
    change, = read(out/"review_changes.json")
    assert change["before"]["standard"]["edition"] != change["after"]["standard"]["edition"]
    assert Document(path).baseline["reviews"] == result["reviews"]


def test_manual_checks_are_independent_and_shared_standard_is_copied(road, tmp_path):
    data = read(road)
    rules = resource("resources/rules.json")
    standard = {k: rules[k] for k in ("title", "source", "edition")}
    standard.update(standard_id="H", clause="제19조", applicability_confirmed=True, scope="합성",
                    reviewer="시험자", review_note="공유 메모", exception_reason="합성 예외")
    data.update(standards=[standard], geometry_checks=[
        dict(alignment_id="본선", station_id=station, kind="radius", standard_id="H",
             radius_m=160, design_speed_kmh=60, max_superelevation_pct=6) for station in ("S90", "S120")])
    road.write_text(json.dumps(data), encoding="utf-8")
    doc = Document(road)
    r, v, a, b = doc.baseline["reviews"]
    assert a["status"] == b["status"] == "예외 검토" and b["face"] == "both"
    unrelated = deepcopy(doc.initial)
    unrelated.project["profile"][1]["elevation_m"] += .05
    assert doc.preview(unrelated)["reviews"][2:] == [a, b]
    edited = deepcopy(doc.initial)
    edited.alignment["ips"][1]["radius_m"] = 180
    records = doc.preview(edited)["reviews"]
    assert records[2]["stale"] and records[2]["radius_m"] == 180
    assert records[2]["manual"]["radius_m"] == 160
    new = doc.review(edited, a["uid"], max_superelevation_pct=6, exception_reason="",
                     review_note="이번에만", **OPTIONS)
    assert new.project["standards"][0] == standard
    assert len(new.project["standards"]) == 2
    x, y = doc.preview(new)["reviews"][2:]
    assert x["status"] == "하한 충족" and x["manual"]["radius_m"] == 180
    assert y["stale"] and y["review_note"] == "공유 메모"
    folder, _ = doc.save(new, tmp_path)
    assert read(folder/"input"/"road.json")["geometry_checks"] == [x["manual"]]
    assert Document(folder/"input"/"road.json").baseline["reviews"][2:] == [x, y]


def test_invalid_or_unresolved_input_is_not_reapproved(road):
    data = read(road)
    data["geometry_checks"] = [dict(kind="radius", station_id="S0", alignment_id="본선", radius_m=160)]
    road.write_text(json.dumps(data), encoding="utf-8")
    doc = Document(road)
    row = doc.baseline["reviews"][-1]
    assert row["status"] == "미검토"
    with pytest.raises(ValueError, match="대응"):
        doc.review(doc.initial, row["uid"], max_superelevation_pct=6, **OPTIONS)
    for wrong in [dict(reviewer=" "), dict(scope=""), dict(road_type=""),
                  dict(design_speed_kmh=True), dict(confirmed="true"), dict(max_superelevation_pct=False)]:
        with pytest.raises(ValueError):
            doc.review(doc.initial, doc.baseline["reviews"][0]["uid"],
                       **(OPTIONS | {"max_superelevation_pct": 6} | wrong))
    assert doc.initial.project == data


def test_first_manual_entry_stale_next_entry_retained_in_original_order(road, tmp_path):
    project = read(road)
    vertical = dict(kind="vertical", station_id="S90", alignment_id="본선", vcl_m=90)
    radius = dict(kind="radius", station_id="S120", alignment_id="본선", radius_m=160)
    project["geometry_checks"] = [vertical, radius]
    road.write_text(json.dumps(project), encoding="utf-8")
    doc = Document(road)
    changed = deepcopy(doc.initial)
    changed.project["profile"][1]["curve_length_m"] = 70
    folder, _ = doc.save(changed, tmp_path)
    loaded = Document(folder/"input"/"road.json")
    before, after = loaded.baseline["reviews"][-2:]
    assert before["manual"] == vertical and before["stale"]
    assert after["manual"] == radius and not after["stale"]
    assert loaded.initial.project["geometry_checks"] == [radius]
    assert loaded.baseline == doc.preview(changed)


def test_dxf_arc_uses_actual_radius_and_direction(tmp_path):
    import ezdxf
    from kpg.design_dxf import load_alignment

    dxf = ezdxf.new()
    dxf.modelspace().add_arc((0, 0), 140, 20, 260, dxfattribs={"layer": "AXIS"})
    path = tmp_path / "원호.dxf"
    dxf.saveas(path)
    d = data((0, 0), (600, 0))
    row = check(d, load_alignment(path, "AXIS", 0), max_superelevation_pct=6)
    assert row["source"] == "DXF" and row["radius_m"] == 140
    assert row["geometry"]["direction"] == "left"
    reversed_arc, = review_rows(d, load_alignment(path, "AXIS", 0, reverse=True), [])
    assert reversed_arc["geometry"]["direction"] == "right" and reversed_arc["stale"]
