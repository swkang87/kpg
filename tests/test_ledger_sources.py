"""합성 설계 세 종류를 실행하여 원판의 단면적·구간량과 통합 수량표를 대조한다."""
from copy import deepcopy
from pathlib import Path
import json
import shutil

import pytest

from designcore.ledger import calculate
from designcore.revisions import fingerprint
from kpg import design_road, design_road_drawing, design_site, design_task
from kpg.ledger_sources import convert

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).resolve().parents[1] / "examples/design"


@pytest.fixture(autouse=True)
def skip_drawing(monkeypatch):
    monkeypatch.setattr(design_road_drawing, "draw", lambda *args: None)
    monkeypatch.setattr(design_site, "_draw", lambda *args: None)


def _ledger(record):
    before = deepcopy(record)
    project = convert(record)
    assert project["format"] == "KPG-ledger/1"
    assert project["policy"]["rounding"] == "none"
    assert project["policy"]["digits"] == 3
    assert json.loads(json.dumps(project)) == project
    report = calculate(project["sections"], project["policy"], kind=project["kind"])
    source = record.get("sections") or record["rows"]
    for old, new in zip(source, report["rows"], strict=True):
        assert old["length_m"] == new["distance_m"]
        for name in ("cut", "fill"):
            assert old[name+"_m2"] == new[name+"_m2"]
            amount = old[name+"_m3"]
            actual = new["amounts"][name+"_m3"]
            if amount is None:
                assert actual is None
            else:
                assert actual == pytest.approx(amount, rel=1e-12, abs=0)
    if record["quantity_complete"]:
        for key in ("cut_m3", "fill_m3"):
            assert report["totals"][key] == pytest.approx(
                sum(t[key] for t in record["summaries"]), rel=1e-12, abs=0)
    assert record == before
    return project, report


@pytest.mark.parametrize("example", ["road", "road_detail"])
def test_road_keeps_cut_after_removal_and_does_not_assume_materials(tmp_path, example):
    folder, raw = design_road.run(EXAMPLE / (example+".json"), tmp_path)
    path = folder / "road.json"
    original = path.read_bytes()
    data = json.loads(original)
    project, report = _ledger(data)
    assert convert(raw) == project
    assert path.read_bytes() == original
    assert project["policy"]["ground_state"] == "post_demo"
    assert project["kind"] == "road"
    assert "materials" not in project and "pipe" not in project
    assert "soil_m3" not in report["totals"]
    for old, row in zip(data["sections"], project["sections"], strict=True):
        for name in ("station_id", "face", "ground_z_m", "design_z_m"):
            assert row[name] == old[name]
    if example == "road_detail":
        assert data["review_notice"] in project["source_issues"]
        for key in ("subgrade_m3", "embankment_m3", "removal_m3", "topsoil_m3"):
            assert report["totals"][key] == pytest.approx(data["work_item_totals"][key], rel=1e-12)
        data["work_item_totals"]["topsoil_m3"] += 1
        with pytest.raises(ValueError, match="공종 합계"):
            convert(data)
    else:
        assert "removal_m3" not in report["totals"]
        assert any(r["distance_m"] == 0 for r in project["sections"])
        data["sections"][0]["stripped"][0][1] += 1
        with pytest.raises(ValueError, match="형상"):
            convert(data)
    # 도로 실행이 함께 기록한 야장 결과에는 좌표계가 sources에 있다.
    book = convert(json.loads((folder / "result.json").read_bytes()))
    assert book["horizontal_crs"] == project["horizontal_crs"]


def test_missing_slope_preserves_empty_intervals_and_issues(tmp_path):
    for name in ("road_points.csv", "road_alignment.json"):
        shutil.copy(EXAMPLE / name, tmp_path)
    data = json.loads((EXAMPLE / "road_detail.json").read_bytes())
    data["templates"][data["template"]]["edges"]["left"]["slope"]["max_width_m"] = .01
    path = tmp_path / "input.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    _, record = design_road.run(path, tmp_path)
    project, report = _ledger(record)
    assert any("사면 미교차" in issue for issue in project["source_issues"])
    assert all(v is None for v in report["totals"].values())
    missing = next(row for row in record["sections"] if row["issue"])
    missing["work_items"]["removal_m2"] = 0
    with pytest.raises(ValueError, match="미산정 사유"):
        convert(record)


def test_site_keeps_independent_boundaries_and_detects_modified_amounts(tmp_path):
    _, data = design_site.run(EXAMPLE / "site.json", tmp_path)
    project, report = _ledger(data)
    assert project["kind"] == "site" and project["policy"]["ground_state"] == "unknown"
    first = [r for r in report["rows"] if r["distance_m"] is None]
    assert len(first) == len(data["summaries"]) > 1
    assert all(r["face"] == "after" and r["design_z_m"] is None for r in first)
    assert len({r["source"] for r in report["rows"]}) == len(data["rows"])
    data["rows"][1]["cut_m3"] += 1
    with pytest.raises(ValueError, match="구간량"):
        convert(data)
    data["rows"][1]["cut_m3"] -= 1
    data["fill_m3"] += 1
    with pytest.raises(ValueError, match="전체 합계"):
        convert(data)


def test_site_triangle_tip_is_measured_zero(tmp_path):
    data = json.loads((EXAMPLE / "site.json").read_bytes())
    block, _ = data["blocks"]
    block.pop("slope")
    block["boundary"].pop()
    data["blocks"] = [block]
    record = design_site.preview(EXAMPLE / "site.json", data)
    _, result = _ledger(record)
    tip = result["rows"][0]
    assert tip["cut_m2"] == tip["fill_m2"] == 0
    assert result["totals"]["cut_m3"] > 0


@pytest.mark.parametrize("example", ["design", "design-v2"])
def test_book_includes_only_selected_transitions_and_checks_fingerprint(tmp_path, example):
    folder, raw = design_task.run(EXAMPLE / (example+".json"), tmp_path)
    record = json.loads((folder / "result.json").read_bytes())
    project, _ = _ledger(record)
    assert convert(raw) == project
    assert project["horizontal_crs"] == "미확인"
    assert any("좌표계" in s for s in project["source_issues"])
    assert any(s["station_id"].startswith("TR_") for s in project["sections"]) == (example == "design-v2")
    assert "base_revision" not in project
    record["rows"][0]["section"]["station_id"] = "임의변경"
    with pytest.raises(ValueError, match="판 지문"):
        convert(record)
    record.pop("revision_sha256")
    record["project"]["sources"][0]["sha256"] = "0" * 64
    record["revision_sha256"] = fingerprint(record)
    with pytest.raises(ValueError, match="입력 지문"):
        convert(record)


def test_pair_preserves_branch_name_and_existing_section_keys(tmp_path):
    folder, _ = design_task.pair(EXAMPLE / "design-v2.json", tmp_path)
    before, after = [convert(json.loads((folder / side / "result.json").read_bytes()))
                     for side in ("reproduction", "improvement")]
    assert "base_revision" not in before and "base_revision" not in after
    assert "분기 시작판" in after["policy"]["note"]
    assert {s["source"] for s in before["sections"]} < {s["source"] for s in after["sections"]}


@pytest.mark.parametrize("data", [None, {}, {"format": "KPG-road-result/1"}, {"format": "KPG-ledger/1"}])
def test_invalid_source_is_rejected(data):
    with pytest.raises(ValueError):
        convert(data)
