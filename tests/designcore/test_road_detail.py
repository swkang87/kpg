"""평면에서 측선, 보완 지반, 측구, 사면, 공종 및 기준 야장을 함께 검산한다."""
from pathlib import Path
import csv
import json
import shutil

import ezdxf
from openpyxl import load_workbook
import pytest

from kpg import design_road, design_task


@pytest.fixture
def site(tmp_path):
    base = Path(__file__).resolve().parents[2] / "examples/design"
    for name in ("road_points.csv", "road_alignment.json"):
        shutil.copy(base / name, tmp_path)
    config = json.loads((base / "road_detail.json").read_bytes())

    def run(**kw):
        path = tmp_path / "설계.json"
        path.write_text(json.dumps(config | kw), encoding="utf8")
        return design_road.run(path, tmp_path / "결과")

    return config, run


def test_detail_replay(site, tmp_path):
    _, run = site
    out, result = run()
    assert result["quantity_complete"] and result["review_notice"]
    assert (out / "work_items.xlsx").is_file() and (out / "work_items.csv").is_file()
    assert (out / "ground_changes.csv").is_file()
    totals = result["work_item_totals"]
    assert totals["removal_m3"] == pytest.approx(.12 * 2 * 120)
    assert totals["pavement_m3"] == pytest.approx(.35 * 6 * 120)
    assert totals["subgrade_m3"] + totals["embankment_m3"] == pytest.approx(totals["fill_m3"])
    assert totals["cut_m3"] == pytest.approx(191.037989)
    assert totals["fill_m3"] == pytest.approx(161.582760)
    assert result["summaries"][0]["cut_m3"] == pytest.approx(totals["cut_m3"])
    row = result["sections"][1]
    assert row["feature_ids"] == ["합성 경계석"]
    assert [z for x, z in row["ground"] if x == 1.75] == [50.085, 50.285]
    assert row["original_ground"] != row["ground"]
    assert row["design"][0] == row["stripped"][0]
    assert row["design"][-1] == row["stripped"][-1]
    assert not result["sections"][3]["feature_ids"]
    replay, _ = design_task.run(out / "design.json", tmp_path / "야장 검산")
    assert (replay / "result.json").read_bytes() == (out / "result.json").read_bytes()
    assert not ezdxf.readfile(out / "road.dxf").audit().has_errors


def test_reference_cannot_change_earthwork(site, tmp_path):
    cfg, run = site
    first, baseline = run()
    shutil.copy(first / "fieldbook.csv", tmp_path / "기준.csv")
    out, result = run(reference=dict(path="기준.csv"))
    assert baseline["work_item_totals"] == result["work_item_totals"]
    assert (first / "result.json").read_bytes() == (out / "result.json").read_bytes()
    assert (out / "overlay.png").is_file() and (out / "overlay.dxf").is_file()
    with (out / "overlay.csv").open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert rows[1]["ground_source"] == "trial"
    assert float(rows[1]["ground_max_abs_dz_m"]) == pytest.approx(.12)
    with pytest.raises(ValueError, match="별도"):
        run(reference=dict(path=cfg["terrain"]["path"]))


def test_extra_survey_outside_slope_limit_not_required(site):
    cfg, run = site
    _, normal = run()
    for edge in cfg["templates"][cfg["template"]]["edges"].values():
        edge["slope"]["max_width_m"] = 12
    _, long = run()
    assert long["quantity_complete"]
    assert long["work_item_totals"] == pytest.approx(normal["work_item_totals"])


def test_missing_hit_or_terrain_no_partial_totals(site):
    cfg, run = site
    cfg["templates"][cfg["template"]]["edges"]["left"]["slope"]["max_width_m"] = .01
    folder, missing = run()
    assert not missing["quantity_complete"] and missing["work_item_totals"] is None
    assert any("사면 미교차" in r["issue"] for r in missing["sections"])
    assert not (folder / "fieldbook.csv").exists()
    # 산정한 구간은 이름이 다른 파일에만 남고, 그 파일의 전체 수량 칸은 비어 있다.
    assert {p.name for p in folder.glob("*.xlsx")} <= {"earthwork_partial.xlsx"}
    for path in folder.glob("*.xlsx"):
        sheet = load_workbook(path)["산정 구간"]
        assert sheet["B2"].value == sheet["B3"].value == "미산정" and "전체 수량이 아닙니다" in sheet["A1"].value
    assert not (folder / "work_items.csv").exists()


def test_single_control_is_scheduled_and_can_be_on_one_face(site):
    cfg, run = site
    f = cfg["ground_features"][0]
    f["profiles"] = [dict(station_m=18.25,points=f["profiles"][0]["points"])]
    f["face"] = "after"
    with pytest.raises(ValueError, match="changes"):
        run()
    cfg["changes"] = [dict(station_m=18.25,template=cfg["template"])]
    _, result = run()
    rows = [r for r in result["sections"] if r["station_m"] == 18.25]
    assert [r["ground_source"] for r in rows] == ["terrain","trial"]
    assert rows[1]["length_m"] == rows[1]["cut_m3"] == rows[1]["fill_m3"] == 0
    with pytest.raises(ValueError, match="목록"):
        run(stations=[0,120],changes=[])


def test_unused_control_never_silently_skipped(site):
    cfg, run = site
    cfg["ground_features"][0]["profiles"][-1]["station_m"] = 175
    with pytest.raises(ValueError, match="측점"):
        run()
