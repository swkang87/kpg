# odx-report: ODX 3.8.7이 남기는 파일 형식(소스에서 확인)을 합성해 검수 결과를 시험한다.
import json
from math import cos, sin

import pytest

from conftest import csv_rows
from test_verify_ab import ab, build  # noqa: F401  (fixture)

W, H = 128, 96   # 합성 사진 크기


CAMERA = "v2 dji m4e 128 96 brown 0.85"
PHOTO_HEIGHT = 89.0


def tilted(bias_h, angle=0.05, scale=1.0002):
    """실제 B 처리에서 나온 것처럼 회전이 섞인 편향. 사진 위치(기준점 바로 위 89 m)에서의 실제 이동은 높이 bias_h뿐이다."""
    return dict(rotation=[angle, 0, 0], scale=scale,
                translation=[0.0, scale * PHOTO_HEIGHT * sin(angle), PHOTO_HEIGHT - scale * PHOTO_HEIGHT * cos(angle) + bias_h])


def odx_outputs(project, force_gps=False, bias_h=0.0, gps_mean_h=0.0, updated=2, bias=None):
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
               # 실제 log.json은 단계마다 시작 시각만 있고, 마지막 단계에만 endTime·totalTime이 있다.
               stages=[dict(name="dataset", startTime="2026-12-07T09:00:01.500000", messages=[
                   dict(message="Found image geolocation file", type="info"),
                   dict(message=f"Updated {updated} image positions", type="info"),
                   dict(message="Found 2 usable images", type="info")]),
                   dict(name="opensfm", startTime="2026-12-07T09:00:03", messages=[]),
                   dict(name="odm_postprocess", startTime="2026-12-07T09:05:20.750000",
                        endTime="2026-12-07T09:05:21", totalTime=0.25, messages=[])])
    (project / "log.json").write_text(json.dumps(log), encoding="utf-8")
    osfm = project / "opensfm"
    (osfm / "stats").mkdir(parents=True)
    # ODX가 실제로 쓴 사진 위치. 모든 사진을 기준점 바로 위에 둔다.
    (osfm / "exif").mkdir()
    (osfm / "reference_lla.json").write_text(json.dumps(dict(latitude=35.19, longitude=128.9, altitude=0.0)), encoding="utf-8")
    for image in sorted({image for obs in points.values() for image, _, _ in obs}):
        (osfm / "exif" / f"{image}.exif").write_text(json.dumps(dict(
            camera=CAMERA, gps=dict(latitude=35.19, longitude=128.9, altitude=PHOTO_HEIGHT))), encoding="utf-8")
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
        camera_errors={CAMERA: dict(bias=bias or dict(rotation=[0, 0, 0], translation=[0.0, 0.0, bias_h], scale=1.0))},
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
    # 단계별 시간은 다음 단계의 시작 시각과의 차다. 마지막 단계는 로그에 적힌 값을 쓴다.
    assert [(s["name"], s["seconds"]) for s in report["log"]["stages"]] == [
        ("dataset", 1.5), ("opensfm", 317.75), ("odm_postprocess", 0.25)]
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
    assert report["results"]["gps_bias"][CAMERA]["shift_at_photos_m"] == [0.0, 0.0, -27.9]


def test_report_b_reads_bias_at_the_photos_not_its_translation_part(verified):
    # 실제 B 처리(사진 4장 한 줄): 편향의 이동 성분은 북 4.5 m였지만 사진 위치는 3 mm도 움직이지 않았다.
    site, a, b, run = verified
    odx_outputs(b, force_gps=True, bias=tilted(0.0))
    out = site.run("odx-report", "--project", b, "--verified", run)
    report = json.loads((out / "odx_report.json").read_text(encoding="utf-8"))
    bias = report["results"]["gps_bias"][CAMERA]
    assert bias["translation"][1] == pytest.approx(4.449, abs=0.001)
    assert bias["shift_at_photos_m"] == pytest.approx([0, 0, 0], abs=1e-4)
    assert not [r for r in csv_rows(out / "diagnostics.csv") if r["level"] == "WARNING"]

    stats_path = b / "opensfm" / "stats" / "stats.json"
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    stats["camera_errors"][CAMERA]["bias"] = tilted(-27.9)
    stats_path.write_text(json.dumps(stats), encoding="utf-8")
    out = site.run("odx-report", "--project", b, "--verified", run)
    rows = [r for r in csv_rows(out / "diagnostics.csv") if r["level"] == "WARNING"]
    assert [r["code"] for r in rows] == ["gps_bias"] and "상 -27.900 m" in rows[0]["message"]

    # 사진 위치를 못 읽으면 이동 성분을 그대로 쓰되, 그렇다고 알린다.
    (b / "opensfm" / "reference_lla.json").unlink()
    out = site.run("odx-report", "--project", b, "--verified", run)
    assert {r["code"] for r in csv_rows(out / "diagnostics.csv") if r["level"] == "WARNING"} == {"gps_bias", "bias_center"}


def test_report_pair_must_differ_only_in_force_gps(verified):
    site, a, b, run = verified
    odx_outputs(a)
    odx_outputs(b, force_gps=True)

    def errors(*extra, ok=False):
        out = site.run("odx-report", "--project", b, "--verified", run, *extra, ok=ok)
        return {r["code"]: r["message"] for r in csv_rows(out / "diagnostics.csv") if r["level"] == "ERROR"}, out

    found, out = errors("--pair", a, ok=True)                   # 실제 로그처럼 name·project_path만 다르다
    assert not found
    assert json.loads((out / "odx_report.json").read_text(encoding="utf-8"))["log"]["pair"]["options_differ"] == []

    def edit(project, **changes):
        log = json.loads((project / "log.json").read_text(encoding="utf-8"))
        log["options"].update(changes)
        (project / "log.json").write_text(json.dumps(log), encoding="utf-8")

    edit(a, smrf_window=18.0, name="시험A", project_path="/datasets/시험A", max_concurrency=4)
    edit(b, smrf_window=9.0, name="시험B", project_path="/datasets/시험B", max_concurrency=16)
    found, _ = errors("--pair", a)
    assert set(found) == {"pair_options"} and "smrf_window(이 처리 9.0, 짝 18.0)" in found["pair_options"]
    assert "max_concurrency" not in found["pair_options"]       # 결과를 바꾸지 않는 값은 달라도 된다
    edit(b, smrf_window=18.0)
    edit(a, force_gps=True)
    assert set(errors("--pair", a)[0]) == {"pair_same_test"}
    edit(a, force_gps=False)
    log = json.loads((a / "log.json").read_text(encoding="utf-8"))
    log.update(version="3.8.8", images=3)
    (a / "log.json").write_text(json.dumps(log), encoding="utf-8")
    found, _ = errors("--pair", a)
    assert set(found) == {"pair_differs"}
    assert "--pair" in (site.run("odx-report", "--project", b, "--pair", b, ok=False) / "diagnostics.csv").read_text(encoding="utf-8")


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
