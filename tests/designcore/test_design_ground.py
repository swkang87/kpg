"""합성 TIN으로 표고 혼용, 경계 밖 불변, 역할 분리 및 새 입력 사본을 검산한다."""
import csv
import io
import json
from pathlib import Path
import shutil

import pytest

from kpg import design_ground as ground
from kpg.design_site import run as site_run
from kpg.report import write_csv

DEMO = Path(__file__).resolve().parents[2] / "examples/design"


def read(path):
    return list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "표고 검증"
    folder.mkdir()
    for name in ("ground.json", "ground_survey.csv", "site.json", "site_points.csv"):
        shutil.copyfile(DEMO/name, folder/name)
    return folder / "ground.json"


def update(project, **options):
    data = json.loads(project.read_bytes()) | options
    save(project, data)


def survey(project, fn):
    path = project.parent / "ground_survey.csv"
    records = read(path)
    for r in records:
        fn(r)
    write_csv(path, tuple(records[0]), records)


def run(project):
    return ground.run(project, project.parent/"결과")


def test_replica_uses_only_approved_patch_and_redoes_cross_sections(project):
    sources = {p: p.read_bytes() for p in project.parent.iterdir()}
    folder, record = run(project)
    assert record["status"] == "검토 가능" and record["transfer_ready"] and record["design"] == "input/site.json"
    assert record == json.loads((folder/"ground.json").read_bytes())
    assert all(p.read_bytes() == before for p, before in sources.items())
    assert (folder/"ground.png").read_bytes().startswith(b"\x89PNG")
    before = read(project.parent/"site_points.csv")
    after = read(folder/"input/terrain.csv")
    assert len(before) == len(after)
    for a, b in zip(before, after):
        assert a["id"] == b["id"]
        assert all(float(a[k]) == float(b[k]) for k in ("e_m", "n_m"))
        assert float(b["z_m"]) == (49.93 if a["id"] == "P34" else float(a["z_m"]))
    assert record["checks"][0]["median_m"] == 0
    assert record["checks"][0]["valid"] == 6
    assert record["sections"] == 16 and record["affected_sections"] == 1
    changed, = json.loads((folder/"section_lines.json").read_bytes())
    assert changed["block_id"] == "B1" and changed["station_m"] == 30
    assert changed["before"] != changed["after"]
    _, result = site_run(folder / record["design"], project.parent/"독립 재계산")
    assert result["quantity_complete"] and result["fill_m3"] == pytest.approx(836.3020742186678)
    assert result["cut_m3"] != pytest.approx(657.0417281669131)
    assert run(project)[0] != folder


def test_group_stats_do_not_score_control_or_supplement_points(project):
    path, result = run(project)
    a, b = [r for r in result["surfaces"] if r["surface"] == "초지"]
    assert a["valid"] == b["valid"] == 3 and b["rmse_m"] < a["rmse_m"]
    assert b["rmse_m"] == pytest.approx(.01704894913672)
    assert result["surfaces"][0]["max_step_abs_m"] == pytest.approx(.0992)
    assert result["surfaces"][-1]["missing_rate"] == .25
    assert any(p["id"] == "C11" and p["status"] == "결측" and p["terrain_m"] == ""
               for p in read(path/"observations.csv"))


@pytest.mark.parametrize("delta,status", [
    (5, "차단"), (-5, "차단"), (5.001, "차단"), (-5.001, "차단"),
    (4.999, "검토 가능"), (-4.999, "검토 가능"),
])
def test_equal_threshold_is_blocked_in_both_directions(project, delta, status):
    def shift(r):
        if r["role"] in ("gcp", "ground"):
            r["z_m"] = round(float(r["z_m"])-delta, 6)
    survey(project, shift)
    folder, result = run(project)
    assert result["checks"][0]["median_m"] == pytest.approx(delta)
    assert result["status"] == status
    if status == "차단":
        assert not (folder/"input").exists() and not result["edits"]
        assert not result["transfer_ready"] and result["design"] is None


@pytest.mark.parametrize("change", [
    {"survey_height": {"original": "h", "geoid_model": "TEST", "conversions": 2}},
    {"terrain_height": {"original": "h", "conversions": 1}},
    {"terrain_height": {}}, {"policy": {"min_samples": 4}}, {"policy": {"min_checks": 4}},
])
def test_invalid_or_insufficient_height_evidence_withholds_copy(project, change):
    update(project, **change)
    folder, record = run(project)
    assert record["status"] == "보류" and not (folder/"input").exists()


@pytest.mark.parametrize("bad", ["미확인", "unknown", None, "다른 수직기준"])
def test_matching_unnamed_datum_cannot_pass(project, bad):
    data = json.loads(project.read_bytes())
    data["survey"]["vertical_datum"] = bad
    save(project, data)
    if bad != "다른 수직기준":
        update(project.parent/"site.json", vertical_datum=bad)
    assert run(project)[1]["status"] == "보류"


@pytest.mark.parametrize("delta,status", [(.5, "보류"), (5., "차단")])
def test_zones_disagree_even_though_overall_bias_is_zero(project, delta, status):
    def vary(r):
        if r["role"] in ("ground", "gcp"):
            r["z_m"] = round(float(r["z_m"])+(delta if r["zone"] == "북" else -delta), 6)
    survey(project, vary)
    _, record = run(project)
    assert record["status"] == status and record["checks"][0]["median_m"] == pytest.approx(0)


@pytest.mark.parametrize("bad", [
    {"id": "G01"}, {"id": "P13"}, {"role": "check"}, {"target_id": "P35"},
    {"e_m": 33, "n_m": 12}, {"z_m": 55.05},
])
def test_roles_ids_xy_and_large_patch_changes_are_not_interchangeable(project, bad):
    survey(project, lambda r: r.update(bad) if r["id"] == "S01" else None)
    with pytest.raises(ValueError):
        run(project)
    assert not list((project.parent/"결과").iterdir())


@pytest.mark.parametrize("boundary", [
    [[1, 1], [8, 1], [8, 8], [1, 8]],
    [[29, 9], [31, 9], [31, 11], [29, 11]],
    [[19, -1], [41, -1], [41, 33], [19, 33]],
    [[19, -1], [41, 21], [41, -1], [19, 21]],
])
def test_rejects_outside_points_leaking_faces_holes_or_crossed_polygon(project, boundary):
    data = json.loads(project.read_bytes())
    data["patches"][0]["boundary"] = boundary
    save(project, data)
    with pytest.raises(ValueError, match="다각형"):
        run(project)


def test_breakline_is_immutable_and_other_side_stays_intact(project):
    design = project.parent/"site.json"
    meta = json.loads(design.read_bytes())
    meta["terrain"]["breaklines"] = [["P30", "P36"]]
    save(design, meta)
    with pytest.raises(ValueError, match="브레이크라인"):
        run(project)
    meta["terrain"]["breaklines"] = [["P40", "P46"]]
    save(design, meta)
    data = json.loads(project.read_bytes())
    data["patches"][0]["boundary"] = [[20, 0], [40, 0], [40, 20], [20, 20]]
    save(project, data)
    folder, record = run(project)
    assert record["transfer_ready"]
    outside = [r for r in read(folder/"observations.csv") if float(r["e_m"]) >= 40]
    for row in outside:
        assert len({r["terrain_m"] for r in outside if r["id"] == row["id"]}) == 1


def test_raw_camera_checks_and_runtime_are_recorded_separately(project):
    base = project.parent
    rows = read(base/"site_points.csv")
    for r in rows:
        r["z_m"] = float(r["z_m"])+.25
    write_csv(base/"raw.csv", tuple(rows[0]), rows)
    camera = base/"camera.csv"
    camera.write_text("id,e_m,n_m,z_m\nC01,28.3,9.4,50.072\n", encoding="utf-8")
    update(project, raw_terrain=dict(path="raw.csv", kind="tin", max_edge_m=15, max_slope_deg=70),
           camera_checks=dict(path="camera.csv"), minutes=dict(machine=12, operator=4))
    _, result = run(project)
    summary = result["camera_checks"]
    assert summary["horizontal_m"]["rmse_m"] == pytest.approx(.5)
    assert summary["dz_m"]["bias_m"] == pytest.approx(.1)
    assert result["surfaces"][0]["stage"] == "원자료"
    assert result["surfaces"][0]["bias_m"]-result["surfaces"][4]["bias_m"] == pytest.approx(.25)
    camera.write_text("id,e_m,n_m,z_m\nG01,7,7,50.021\n", encoding="utf-8")
    with pytest.raises(ValueError, match="검사점"):
        run(project)


def test_incomplete_design_keeps_diagnostics_and_withholds_copy(project):
    design = project.parent/"site.json"
    data = json.loads(design.read_bytes())
    data["blocks"][0]["slope"]["max_width_m"] = .001
    save(design, data)
    folder, result = run(project)
    assert result["status"] == "보류" and (folder/"sections.csv").is_file()
    assert not (folder/"input").exists()


def test_rejects_input_changed_while_writing(project, monkeypatch):
    from kpg import design_ground_plot
    monkeypatch.setattr(design_ground_plot, "draw", lambda *a: project.write_bytes(b"changed"))
    with pytest.raises(ValueError, match="원본"):
        run(project)
    assert not list((project.parent/"결과").iterdir())


def test_cli_emits_diagnostics_and_returns_3_when_on_hold(project, capsys):
    from kpg.__main__ import main
    update(project, terrain_height={})
    rc = main(["design-ground", "--project", str(project), "--output", str(project.parent/"실행")])
    assert rc == 3 and "보류" in capsys.readouterr().out
    folder, = (project.parent/"실행").iterdir()
    assert not (folder/"input").exists() and (folder/"observations.csv").is_file()


def test_transfer_road_inputs_and_recompute_without_edits(project):
    base = project.parent
    for name in ("road.json", "road_alignment.json"):
        shutil.copyfile(DEMO/name, base/name)
    path = base/"road_alignment.json"
    update(path, ips=[dict(e_m=0, n_m=0), dict(e_m=80, n_m=0)])
    update(base/"road.json", terrain=json.loads((base/"site.json").read_bytes())["terrain"])
    update(project, design=dict(path="road.json"), patches=[])
    survey(project, lambda r: r.update(role="ground", target_id="") if r["id"] == "S01" else None)
    folder, result = run(project)
    assert result["transfer_ready"] and result["design"] == "input/road.json"
    assert result["affected_sections"] == 0
    assert any(r["candidate"] == "검토값 초과" for r in read(folder / "observations.csv"))
    from kpg.design_road import run as road_run
    _, record = road_run(folder / result["design"], base/"검산")
    assert record["quantity_complete"]
