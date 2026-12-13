"""도로 도서의 단면·구간·수록 장 변경 및 이전 발행 파일 무결성."""
from copy import deepcopy
import json

import pytest

from designcore.revisions import fingerprint
from kpg.report import sha256
from kpg.road_drawing_changes import compare

pytestmark = pytest.mark.unit


def _data():
    sections = [(0, "single"), (10, "before"), (10, "after"), (20, "single"), (30, "single")]
    rows = []
    for i, (s, face) in enumerate(sections):
        rows.append(dict(station_id=f"P{s}", station_m=s, face=face, length_m=s-sections[i-1][0] if i else None,
                         sheet_id=f"S{i+1:04}", sheet_label=f"{s} {face}", e_m=s, n_m=0, design_z_m=3,
                         ground_z_m=3, cut_m3=0, fill_m3=0, plan_pages=["plan_001"], profile_pages=["profile_001"],
                         section_page="sheet-001.png", fingerprint=fingerprint((s, face)),
                         interval_fingerprint=fingerprint(s) if i else None))
    return dict(format="KPG-road-drawings/1", project_id=fingerprint("합성"), stations=rows,
                layout_sha256=fingerprint("서식"), plan_pages=[dict(preview="plan_001.png")],
                profile_pages=[dict(preview="profile_001.png")], section_pages=["sheet-001.png"])


def _publish(tmp_path, data):
    for name in ("plan_world.dxf", "stations.csv", "plan/plan.dxf", "plan/plan.pdf", "plan/plan_001.png",
                 "profile/profile.dxf", "profile/profile.pdf", "profile/profile_001.png",
                 "sections/sheets.dxf", "sections/sheets.pdf", "sections/sheet-001.png"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(name.encode())
    path = tmp_path / "road_sheets.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    hashes = [f"{sha256(p)}  {p.relative_to(tmp_path).as_posix()}\n" for p in tmp_path.rglob("*") if p.is_file()]
    (tmp_path/"road_sheets.sha256").write_text("".join(hashes), encoding="ascii")
    return path


@pytest.mark.parametrize("index, impacted", [(1, []), (2, ["S0004"])])
def test_zero_length_is_a_boundary(tmp_path, index, impacted):
    data = _data()
    path = _publish(tmp_path, data)
    row = data["stations"][index]
    row["fingerprint"] = fingerprint("수정")
    row["design_z_m"] = 4
    if index == 1:
        data["stations"][2]["cut_m3"] = None
    snapshot = deepcopy(data)
    changes = compare(path, data)
    assert [r["sheet_id"] for r in changes] == [row["sheet_id"], *impacted]
    assert [r["status"] for r in changes] == ["변경"] + ["구간 영향"]*len(impacted)
    assert "계획고" in changes[0]["reason"]
    assert changes[0]["delta_design_z_m"] == 1
    assert snapshot == data


@pytest.mark.parametrize("delete", [True, False])
def test_repagination_does_not_rename_a_physical_section(tmp_path, delete):
    full, short = _data(), _data()
    del short["stations"][3]
    short["stations"][-1].update(length_m=20, sheet_id="S0004")
    old, new = (full, short) if delete else (short, full)
    changes = compare(_publish(tmp_path, old), new)
    assert [r["status"] for r in changes] == ["삭제" if delete else "추가", "구간 영향"]
    assert changes[0]["sheet_id"] == ("" if delete else "S0004")
    assert "구간 시작 단면" in changes[1]["reason"]
    assert changes[1]["delta_cut_m3"] is None


def test_layout_and_curve_are_distinct_from_station_changes(tmp_path):
    data = _data()
    path = _publish(tmp_path, data)
    (tmp_path/"검토 메모.txt").write_text("별도 보관", encoding="utf-8")
    assert compare(path, data) == []
    data["stations"][1]["interval_fingerprint"] = fingerprint("곡선 변경")
    data["stations"][3]["section_page"] = "sheet-002.png"
    data["stations"][4]["fill_m3"] = 1
    interval, moved, quantity = compare(path, data)
    assert interval["status"] == "구간 영향" and "구간 선형" in interval["reason"]
    assert moved["status"] == "배치 변경" and "횡단 001 -> " in moved["pages"] and "횡단 002" in moved["pages"]
    assert quantity["reason"] == "구간 성토량"
    assert quantity["delta_fill_m3"] == 1
    data = _data()
    data["layout_sha256"] = fingerprint("표제 수정")
    assert [r["status"] for r in compare(path, data)] == ["배치 변경"] * 5


@pytest.mark.parametrize("name", ["road_sheets.json", "sections/sheets.dxf", "plan/plan.pdf", "profile/profile_001.png"])
def test_editing_a_published_file_invalidates_the_set(tmp_path, name):
    data = _data()
    path = _publish(tmp_path, data)
    (tmp_path / name).write_bytes(b"edited")
    with pytest.raises(ValueError, match="지문"):
        compare(path, data)


@pytest.mark.parametrize("action", ["omit", "traversal", "duplicate"])
def test_digest_manifest_must_be_complete_and_local(tmp_path, action):
    data = _data()
    path = _publish(tmp_path, data)
    checks = tmp_path/"road_sheets.sha256"
    lines = checks.read_text().splitlines(keepends=True)
    if action == "omit":
        lines = [s for s in lines if "profile_001.png" not in s]
    elif action == "traversal":
        lines.append("0"*64+"  ../file\n")
    else:
        lines.append(lines[0])
    checks.write_text("".join(lines), encoding="ascii")
    with pytest.raises(ValueError, match="지문"):
        compare(path, data)


def test_alignment_and_station_identity_must_match(tmp_path):
    data = _data()
    path = _publish(tmp_path, data)
    with pytest.raises(ValueError, match="노선"):
        compare(path, data | {"project_id": fingerprint("다른 노선")})
    data["stations"][2]["face"] = "before"
    with pytest.raises(ValueError, match="측점 ID"):
        compare(path, data)
