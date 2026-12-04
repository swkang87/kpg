# odx-report: ODX 3.8.7이 남기는 파일 형식(소스에서 확인)을 합성해 검수 결과를 시험한다.
import json

import pytest

from conftest import csv_rows
from test_verify_ab import ab, build  # noqa: F401  (fixture)

W, H = 128, 96   # 합성 사진 크기


def odx_outputs(project, force_gps=False, bias_h=0.0, gps_mean_h=0.0, updated=2):
    """ODX가 처리를 끝낸 뒤 남기는 파일을 프로젝트 폴더에 만든다."""
    lines = (project / "gcp_list.txt").read_text(encoding="utf-8").splitlines()[1:]
    points = {}
    for line in lines:
        f = line.split()
        points.setdefault(" ".join(f[6:]), []).append((f[5], float(f[3]), float(f[4])))
    log = dict(engine="ODX", version="3.8.7", success=True, totalTime=321.5, images=2,
               startTime="2026-12-07T09:00:00", endTime="2026-12-07T09:05:21",
               options=dict(force_gps=force_gps, use_exif=False, gps_accuracy=3, gcp=str(project / "gcp_list.txt"),
                            geo=str(project / "geo.txt"), pc_quality="high", feature_quality="high", pc_classify=True),
               stages=[dict(name="dataset", totalTime=1.5, messages=[
                   dict(message="Found image geolocation file", type="info"),
                   dict(message=f"Updated {updated} image positions", type="info"),
                   dict(message="Found 2 usable images", type="info")]),
                   dict(name="opensfm", totalTime=300, messages=[])])
    (project / "log.json").write_text(json.dumps(log), encoding="utf-8")
    osfm = project / "opensfm"
    (osfm / "stats").mkdir(parents=True)
    config = ["bundle_use_gcp: yes"] + (["bundle_compensate_gps_bias: yes"] if force_gps else ["bundle_use_gps: no"])
    (osfm / "config.yaml").write_text("\n".join(config), encoding="utf-8")
    gcps = dict(crs="WGS84", points=[
        dict(id=name, role="checkpoint" if name.startswith("CHK-") else "gcp", position={},
             observations=[dict(shot_id=image, projection=[0, 0]) for image, _, _ in obs])
        for name, obs in points.items()])
    (osfm / "ground_control_points.json").write_text(json.dumps(gcps, ensure_ascii=False), encoding="utf-8")
    errors = {"기준A": dict(x=0.003, y=-0.004, z=0.010), "CHK-검사B": dict(x=0.03, y=0.04, z=-0.12)}
    details = [dict(id=name, role="checkpoint" if name.startswith("CHK-") else "gcp", coordinates=[0, 0, 0],
                    error=errors[name], n_inliers=len(obs), n_total=len(obs), sigma={},
                    observations=[dict(shot_id=image, annotated=[px / W, py / H],
                                       reprojected=[(px + 0.5) / W, (py - 0.25) / H]) for image, px, py in obs])
               for name, obs in points.items()]
    stats = dict(
        gcp_errors=dict(details=details),
        gps_errors=dict(mean=dict(x=0.01, y=-0.02, z=gps_mean_h), std=dict(x=0.01, y=0.01, z=0.02),
                        error=dict(x=0.02, y=0.02, z=abs(gps_mean_h) + 0.02), average_error=0.05),
        camera_errors={"v2 dji m4e 128 96 brown 0.85": dict(
            bias=dict(rotation=[0, 0, 0], translation=[0.0, 0.0, bias_h], scale=1.0))},
        reconstruction_statistics=dict(components=1, initial_shots_count=2, reconstructed_shots_count=2,
                                       reconstructed_points_count=1000))
    (osfm / "stats" / "stats.json").write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")


@pytest.fixture
def verified(ab):
    site, cand, a, b, gcp = ab
    run = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp)
    return site, a, b, run


def test_report_a(verified):
    site, a, b, run = verified
    odx_outputs(a)
    out = site.run("odx-report", "--project", a, "--verified", run)
    report = json.loads((out / "odx_report.json").read_text(encoding="utf-8"))
    assert report["test"] == "A" and report["log"]["total_time_s"] == 321.5
    assert (report["log"]["updated_positions"], report["log"]["usable_images"]) == (2, 2)
    assert report["opensfm_config"]["bundle_use_gps"] is False
    check = report["results"]["check"]
    assert (check["points"], check["rmse_horizontal_m"], check["rmse_h_m"], check["rmse_3d_m"]) == (1, 0.05, 0.12, 0.13)
    assert (check["mean_residual_x_px"], check["mean_residual_y_px"], check["marks"]) == (0.5, -0.25, 2)
    rows = {r["point"]: r for r in csv_rows(out / "point_errors.csv")}
    assert (rows["CHK-검사B"]["role"], rows["CHK-검사B"]["error_h_m"], rows["CHK-검사B"]["horizontal_m"]) == (
        "checkpoint", "-0.12", "0.05")
    assert rows["기준A"]["used_marks"] == "1" and rows["기준A"]["mean_residual_px"] == "0.56"
    marks = csv_rows(out / "mark_residuals.csv")
    assert len(marks) == 3 and marks[0]["marked_px"] == "63.123" and marks[0]["residual_x_px"] == "0.5"
    assert not [r for r in csv_rows(out / "diagnostics.csv") if r["level"] in ("ERROR", "WARNING")]


def test_report_b_shows_hidden_height_bias(verified):
    site, a, b, run = verified
    odx_outputs(b, force_gps=True, bias_h=-27.9)
    out = site.run("odx-report", "--project", b, "--verified", run)
    report = json.loads((out / "odx_report.json").read_text(encoding="utf-8"))
    assert report["test"] == "B" and report["opensfm_config"]["bundle_compensate_gps_bias"] is True
    rows = [r for r in csv_rows(out / "diagnostics.csv") if r["code"] == "gps_bias"]
    assert len(rows) == 1 and "-27.900" in rows[0]["message"]


def test_report_quality_follows_config_and_warns_without_classes(verified):
    site, a, b, run = verified
    odx_outputs(a)
    log = json.loads((a / "log.json").read_text(encoding="utf-8"))
    log["options"].update(pc_quality="medium", pc_classify=False)
    (a / "log.json").write_text(json.dumps(log), encoding="utf-8")
    site.cfg["odx"] = {"expected_pc_quality": "medium"}          # 연습 처리: 설정으로 조건을 바꾼다
    out = site.run("odx-report", "--project", a)
    assert json.loads((out / "odx_report.json").read_text(encoding="utf-8"))["log"]["pc_quality"] == "medium"
    codes = {r["code"] for r in csv_rows(out / "diagnostics.csv")}
    assert "pc_classify" in codes and "pc_quality" not in codes
    site.cfg["odx"] = {"expected_pc_quality": "best"}
    assert "expected_pc_quality" in (site.run("odx-report", "--project", a, ok=False) / "diagnostics.csv").read_text(encoding="utf-8")


def test_report_a_shows_gps_offset(verified):
    site, a, b, run = verified
    odx_outputs(a, gps_mean_h=27.9)
    out = site.run("odx-report", "--project", a, "--verified", run)
    assert "gps_offset" in {r["code"] for r in csv_rows(out / "diagnostics.csv")}


@pytest.mark.parametrize(("fault", "code"), [
    ("partial_geo", "geo_partial"),
    ("use_exif", "use_exif"),
    ("pc_quality", "pc_quality"),
    ("feature_quality", "feature_quality"),
    ("config", "config_gps"),
    ("no_stats", "odx_missing"),
    ("cache", "images_cache"),
    ("dropped_mark", "gcp_not_reflected"),
    ("input_changed", "input_changed"),
    ("failed", "odx_failed"),
    ("check_lost", "point_not_triangulated"),
])
def test_report_faults(verified, fault, code):
    site, a, b, run = verified
    odx_outputs(a, updated=1 if fault == "partial_geo" else 2)
    log_path, osfm = a / "log.json", a / "opensfm"
    log = json.loads(log_path.read_text(encoding="utf-8"))
    if fault == "use_exif":
        log["options"]["use_exif"] = True
    elif fault in ("pc_quality", "feature_quality"):
        log["options"][fault] = "medium"
    elif fault == "config":
        (osfm / "config.yaml").write_text("bundle_use_gcp: yes\n", encoding="utf-8")
    elif fault == "no_stats":
        (osfm / "stats" / "stats.json").unlink()
    elif fault == "cache":
        log["stages"][0]["messages"].insert(0, dict(message="Loading images database: x/images.json", type="info"))
    elif fault == "dropped_mark":
        data = json.loads((osfm / "ground_control_points.json").read_text(encoding="utf-8"))
        data["points"][1]["observations"].pop()
        (osfm / "ground_control_points.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    elif fault == "input_changed":
        with (a / "geo.txt").open("a", encoding="utf-8") as stream:
            stream.write("\n")
    elif fault == "failed":
        log.update(success=False, error=dict(code=1, message="boom"))
    elif fault == "check_lost":
        stats = json.loads((osfm / "stats" / "stats.json").read_text(encoding="utf-8"))
        stats["gcp_errors"]["details"][1].update(error=None, n_inliers=0, observations=[])
        (osfm / "stats" / "stats.json").write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
    log_path.write_text(json.dumps(log), encoding="utf-8")
    out = site.run("odx-report", "--project", a, "--verified", run, ok=False)
    assert {r["code"] for r in csv_rows(out / "diagnostics.csv") if r["level"] == "ERROR"} == {code}
    assert (out / "odx_report.json").exists()          # 문제가 있어도 보고서는 남긴다
