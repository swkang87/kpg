# odx-report: ODX 3.8.7이 남기는 파일 형식(실제 처리 결과로 확인)을 합성해 검수 결과를 시험한다.
import json
from math import cos, sin, sqrt

import numpy as np
from pyproj import Transformer
import pytest

from conftest import csv_rows
from kpg.odx_report import header_crs, photo_centers
from test_verify_ab import ab, build  # noqa: F401  (fixture)

W, H = 128, 96   # 합성 사진 크기
CAMERA = "v2 dji m4e 128 96 brown 0.85"
# ODX가 쓴 사진 위치(위도, 경도, 타원체고)와 OpenSfM 기준점. 기준점에서 떨어져 있고 기준점 높이도 0이 아니어야
# 동·북을 바꿔 쓰거나 기준점 높이를 빠뜨린 계산이 드러난다.
REFERENCE = dict(latitude=38.0, longitude=129.0, altitude=12.0)
PHOTOS = {"가.JPG": (38.0003, 129.0005, 101.0), "나.jpeg": (37.9999, 129.0002, 99.0)}
ERRORS = {"기준A": dict(x=0.003, y=-0.004, z=0.010), "CHK-검사B": dict(x=0.03, y=0.04, z=-0.12)}


def center():
    """사진 위치 평균(기준점 둘레의 동·북·상). odx_report와 다른 방법(PROJ의 topocentric)으로 구한다."""
    pipe = Transformer.from_pipeline(
        "+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad +step +proj=cart +ellps=WGS84 "
        f"+step +proj=topocentric +ellps=WGS84 +lat_0={REFERENCE['latitude']} +lon_0={REFERENCE['longitude']} "
        f"+h_0={REFERENCE['altitude']}")
    return np.mean([pipe.transform(lon, lat, h) for lat, lon, h in PHOTOS.values()], axis=0)


def moving(shift, rotation=(0.05, -0.03, 0.02), scale=1.0002):
    """실제 B 처리에서 나온 것처럼 회전·축척이 섞인 편향 가운데, 사진 위치 평균을 정확히 shift(동, 북, 상)만큼 옮기는 것."""
    r = np.array(rotation)
    angle = np.linalg.norm(r)
    k = r / angle
    cross = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    turn = np.eye(3) + sin(angle) * cross + (1 - cos(angle)) * cross @ cross
    c = center()
    return dict(rotation=list(rotation), scale=scale, translation=(c + np.array(shift) - scale * turn @ c).tolist())


def odx_outputs(project, force_gps=False, shift=(0.0, 0.0, 0.0), gps_mean_h=0.0, errors=None, bias=None):
    """ODX가 처리를 끝낸 뒤 남기는 파일을 프로젝트 폴더에 만든다."""
    lines = (project / "gcp_list.txt").read_text(encoding="utf-8").splitlines()
    to_wgs = Transformer.from_crs(lines[0].strip(), "EPSG:4326", always_xy=True)
    points, positions = {}, {}
    for line in lines[1:]:
        f = line.split()
        name = " ".join(f[6:])
        points.setdefault(name, []).append((f[5], float(f[3]), float(f[4])))
        lon, lat = to_wgs.transform(float(f[0]), float(f[1]))
        positions[name] = dict(latitude=lat, longitude=lon, altitude=float(f[2]))
    images = sorted({image for obs in points.values() for image, _, _ in obs})
    # 실제 log.json: --gcp/--geo를 주지 않으면 옵션은 null이고, 단계마다 시작 시각만 있다(마지막 단계만 endTime·totalTime).
    log = dict(engine="ODX", version="3.8.7", success=True, totalTime=321.5, images=len(images),
               startTime="2026-12-07T09:00:00", endTime="2026-12-07T09:05:21",
               options=dict(force_gps=force_gps, use_exif=False, gps_accuracy=3, gcp=None, geo=None, name=project.name,
                            project_path=f"/datasets/{project.name}", pc_quality="high", feature_quality="high",
                            pc_classify=True),
               stages=[dict(name="dataset", startTime="2026-12-07T09:00:01.500000", messages=[
                   dict(message="Found image geolocation file", type="info"),
                   dict(message=f"Updated {len(images)} image positions", type="info"),
                   dict(message=f"Found {len(images)} usable images", type="info")]),
                   dict(name="opensfm", startTime="2026-12-07T09:00:03", messages=[]),
                   dict(name="odm_postprocess", startTime="2026-12-07T09:05:20.750000",
                        endTime="2026-12-07T09:05:21", totalTime=0.2, messages=[])])
    (project / "log.json").write_text(json.dumps(log), encoding="utf-8")
    osfm = project / "opensfm"
    (osfm / "stats").mkdir(parents=True)
    (osfm / "exif").mkdir()
    (osfm / "reference_lla.json").write_text(json.dumps(REFERENCE), encoding="utf-8")
    for image in images:
        lat, lon, h = PHOTOS[image]
        (osfm / "exif" / f"{image}.exif").write_text(json.dumps(dict(
            camera=CAMERA, gps=dict(latitude=lat, longitude=lon, altitude=h))), encoding="utf-8")
    config = ["bundle_use_gcp: yes"] + (["bundle_compensate_gps_bias: yes"] if force_gps else ["bundle_use_gps: no"])
    (osfm / "config.yaml").write_text("\n".join(config), encoding="utf-8")
    # 실제 ground_control_points.json: 좌표는 WGS84, 마킹은 긴 변으로 나눈 정규화 좌표(사진 중심이 0).
    gcps = dict(crs="WGS84", points=[
        dict(id=name, role="checkpoint" if name.startswith("CHK-") else "gcp", position=positions[name],
             observations=[dict(shot_id=image, projection=[(px - (W - 1) / 2) / W, (py - (H - 1) / 2) / W])
                           for image, px, py in obs])
        for name, obs in points.items()])
    (osfm / "ground_control_points.json").write_text(json.dumps(gcps, ensure_ascii=False), encoding="utf-8")
    errors = {**ERRORS, **(errors or {})}
    details = [dict(id=name, role="checkpoint" if name.startswith("CHK-") else "gcp", coordinates=[0, 0, 0],
                    error=errors[name], n_inliers=len(obs), n_total=len(obs), sigma={},
                    observations=[dict(shot_id=image, annotated=[px / W, py / H],
                                       reprojected=[(px + 0.5) / W, (py - 0.25) / H]) for image, px, py in obs])
               for name, obs in points.items()]
    if bias is None:        # A 시험의 실제 stats.json에는 추정하지 않은 편향(회전 0, 이동 0, 축척 1)이 적힌다
        bias = moving(shift) if force_gps else dict(rotation=[-0.0, -0.0, -0.0], translation=[0.0, 0.0, 0.0], scale=1.0)
    stats = dict(
        gcp_errors=dict(details=details),
        gps_errors=dict(mean=dict(x=0.01, y=-0.02, z=gps_mean_h), std=dict(x=0.01, y=0.01, z=0.02),
                        error=dict(x=0.02, y=0.02, z=abs(gps_mean_h) + 0.02), average_error=0.05),
        camera_errors={CAMERA: dict(bias=bias)},
        reconstruction_statistics=dict(components=1, initial_shots_count=len(images), reconstructed_shots_count=len(images),
                                       reconstructed_points_count=1000))
    (osfm / "stats" / "stats.json").write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")


def edit(path, change):
    data = json.loads(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def say(project, message, stage=0):
    """ODX 로그의 그 단계에 메시지 한 줄을 넣는다."""
    edit(project / "log.json", lambda log: log["stages"][stage]["messages"].insert(0, dict(message=message, type="warning")))


def found(out, level="ERROR"):
    return {r["code"]: r["message"] for r in csv_rows(out / "diagnostics.csv") if r["level"] == level}


def report(out):
    return json.loads((out / "odx_report.json").read_text(encoding="utf-8"))


@pytest.fixture
def verified(ab):
    site, cand, a, b, gcp = ab
    run = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp)
    return site, a, b, run


def test_report_a(verified):
    site, a, b, run = verified
    odx_outputs(a)
    out = site.run("odx-report", "--project", a, "--verified", run)
    data = report(out)
    assert data["test"] == "A" and data["log"]["total_time_s"] == 321.5
    assert (data["log"]["updated_positions"], data["log"]["usable_images"]) == (2, 2)
    # 단계별 시간은 다음 단계의 시작 시각과의 차다. 마지막 단계는 로그에 적힌 값(0.2)을 쓴다(끝 시각과의 차는 0.25).
    assert [(s["name"], s["seconds"]) for s in data["log"]["stages"]] == [
        ("dataset", 1.5), ("opensfm", 317.75), ("odm_postprocess", 0.2)]
    assert data["opensfm_config"]["bundle_use_gps"] is False
    assert data["points"] == {"기준A": dict(role="gcp", marks=1), "CHK-검사B": dict(role="checkpoint", marks=2)}
    check = data["results"]["check"]
    assert (check["points"], check["rmse_horizontal_m"], check["rmse_h_m"], check["rmse_3d_m"]) == (1, 0.05, 0.12, 0.13)
    assert (check["rmse_e_m"], check["rmse_n_m"], check["mean_e_m"], check["mean_n_m"], check["mean_h_m"]) == (
        0.03, 0.04, 0.03, 0.04, -0.12)
    assert (check["mean_residual_x_px"], check["mean_residual_y_px"], check["marks"]) == (0.5, -0.25, 2)
    rows = {r["point"]: r for r in csv_rows(out / "point_errors.csv")}
    row = rows["CHK-검사B"]       # 오차는 (ODX 위치 - 측량 위치)의 동, 북, 높이 순서다
    assert (row["role"], row["error_e_m"], row["error_n_m"], row["error_h_m"], row["horizontal_m"]) == (
        "checkpoint", "0.03", "0.04", "-0.12", "0.05")
    assert rows["기준A"]["used_marks"] == "1" and rows["기준A"]["mean_residual_px"] == "0.56"
    marks = csv_rows(out / "mark_residuals.csv")
    assert len(marks) == 3 and marks[0]["marked_px"] == "63.123" and marks[0]["residual_x_px"] == "0.5"
    assert marks[0]["marked_py"] == "45.01" and marks[0]["residual_y_px"] == "-0.25"
    assert not [r for r in csv_rows(out / "diagnostics.csv") if r["level"] in ("ERROR", "WARNING")]


def test_rmse_is_not_the_mean(site):
    # 검사점 둘의 오차 부호가 다르면 RMSE와 평균이 갈린다.
    site.survey("기준A,GCP,600000.1234,200000.2346,71.2345", "검사B,검사점,600010,200020,73", "검사C,검사점,600005,200010,72")
    site.marks("가.JPG,기준A,63.1234567890,45.01000,0.3456", "가.JPG,검사B,2,2,0.5", "나.jpeg,검사B,60,45,0.6",
               "가.JPG,검사C,30,40,0.5", "나.jpeg,검사C,35,42,0.5")
    project, _ = build(site, site.run("make-geo"), "시험A")
    odx_outputs(project, errors={"CHK-검사C": dict(x=-0.05, y=0.12, z=0.06)})
    check = report(site.run("odx-report", "--project", project))["results"]["check"]
    assert (check["points"], check["with_error"]) == (2, 2)
    assert check["rmse_e_m"] == round(sqrt((0.03 ** 2 + 0.05 ** 2) / 2), 4) and check["mean_e_m"] == -0.01
    assert check["rmse_n_m"] == round(sqrt((0.04 ** 2 + 0.12 ** 2) / 2), 4) and check["mean_n_m"] == 0.08
    assert check["rmse_h_m"] == round(sqrt((0.12 ** 2 + 0.06 ** 2) / 2), 4) and check["mean_h_m"] == -0.03
    assert check["rmse_horizontal_m"] == 0.0985                     # 수평 오차 0.05, 0.13의 RMS(평균이면 0.09)
    assert check["max_horizontal_m"] == 0.13 and check["max_abs_h_m"] == 0.12


def test_photo_centers_match_an_independent_conversion(verified):
    site, a, b, run = verified
    odx_outputs(a)
    assert photo_centers(a)[CAMERA] == pytest.approx(center(), abs=1e-6)
    assert center() == pytest.approx([30.75, 11.1, 88.0], abs=0.05)       # 동 약 31 m, 북 약 11 m, 기준점보다 88 m 위


def test_report_b_shows_hidden_height_bias(verified):
    site, a, b, run = verified
    odx_outputs(b, force_gps=True, shift=(0.0, 0.0, -27.9))
    out = site.run("odx-report", "--project", b, "--verified", run)
    data = report(out)
    assert data["test"] == "B" and data["opensfm_config"]["bundle_compensate_gps_bias"] is True
    rows = [r for r in csv_rows(out / "diagnostics.csv") if r["code"] == "gps_bias"]
    assert len(rows) == 1 and rows[0]["level"] == "WARNING" and "상 -27.900 m" in rows[0]["message"]
    assert data["results"]["gps_bias"][CAMERA]["shift_at_photos_m"] == pytest.approx([0.0, 0.0, -27.9], abs=1e-4)


def test_report_b_reads_bias_at_the_photos_not_its_translation_part(verified):
    # 실제 B 처리(사진 4장 한 줄): 편향의 이동 성분은 북 4.5 m였지만 사진 위치는 3 mm도 움직이지 않았다.
    site, a, b, run = verified
    odx_outputs(b, force_gps=True)
    out = site.run("odx-report", "--project", b, "--verified", run)
    bias = report(out)["results"]["gps_bias"][CAMERA]
    assert max(abs(v) for v in bias["translation"]) > 2             # 이동 성분만 읽으면 몇 m로 보인다
    assert bias["shift_at_photos_m"] == pytest.approx([0, 0, 0], abs=1e-4)
    assert not found(out, "WARNING")

    # 동·북·상이 모두 다른 이동: 축이 바뀌거나 부호가 뒤집히면 드러난다.
    edit(b / "opensfm" / "stats" / "stats.json",
         lambda stats: stats["camera_errors"][CAMERA].update(bias=moving((0.31, -0.42, -27.9))))
    out = site.run("odx-report", "--project", b, "--verified", run)
    assert report(out)["results"]["gps_bias"][CAMERA]["shift_at_photos_m"] == pytest.approx([0.31, -0.42, -27.9], abs=1e-4)
    warnings = found(out, "WARNING")
    assert set(warnings) == {"gps_bias"} and "동 0.310, 북 -0.420, 상 -27.900 m" in warnings["gps_bias"]

    # 높이는 맞고 수평만 어긋난 경우도 알린다.
    edit(b / "opensfm" / "stats" / "stats.json",
         lambda stats: stats["camera_errors"][CAMERA].update(bias=moving((0.0, -0.8, 0.0))))
    assert set(found(site.run("odx-report", "--project", b, "--verified", run), "WARNING")) == {"gps_bias"}
    # 사진 위치를 못 읽으면 이동 성분을 그대로 쓰되, 그렇다고 알린다.
    (b / "opensfm" / "reference_lla.json").unlink()
    out = site.run("odx-report", "--project", b, "--verified", run)
    assert set(found(out, "WARNING")) == {"gps_bias", "bias_center"}


def test_report_b_without_an_estimated_bias_is_not_a_b_test(verified):
    # ODX가 재구성을 합치면 편향이 사라진다: B인데 편향은 0으로 적히고, 사진 높이 오류는 GPS 오차 평균에만 남는다.
    site, a, b, run = verified
    odx_outputs(b, force_gps=True, gps_mean_h=-25.15, bias=dict(rotation=[-0.0, -0.0, -0.0], translation=[0.0, 0.0, 0.0], scale=1.0))
    out = site.run("odx-report", "--project", b, "--verified", run, ok=False)
    errors = found(out)
    assert set(errors) == {"bias_missing", "gps_offset"} and "상 -25.150 m" in errors["gps_offset"]
    # 편향이 추정된 B라도 보정 뒤 평균이 크면 사진 위치와 GCP가 어긋난 채 함께 쓰인 것이다.
    edit(b / "opensfm" / "stats" / "stats.json", lambda stats: stats["camera_errors"][CAMERA].update(bias=moving((0, 0, 0))))
    assert set(found(site.run("odx-report", "--project", b, "--verified", run, ok=False))) == {"gps_offset"}
    edit(b / "opensfm" / "stats" / "stats.json", lambda stats: stats.pop("camera_errors"))
    assert set(found(site.run("odx-report", "--project", b, "--verified", run, ok=False))) == {"gps_offset", "bias_missing"}


def test_report_a_shows_gps_offset(verified):
    site, a, b, run = verified
    odx_outputs(a, gps_mean_h=27.9)
    out = site.run("odx-report", "--project", a, "--verified", run)          # A는 사진 위치를 쓰지 않으므로 경고다
    assert "상 27.900 m" in found(out, "WARNING")["gps_offset"]
    edit(a / "opensfm" / "stats" / "stats.json", lambda stats: stats["gps_errors"]["mean"].update(x=-0.8, z=0.0))
    assert "동 -0.800" in found(site.run("odx-report", "--project", a, "--verified", run), "WARNING")["gps_offset"]
    edit(a / "opensfm" / "stats" / "stats.json", lambda stats: stats["gps_errors"]["mean"].update(x=None))
    assert set(found(site.run("odx-report", "--project", a, "--verified", run), "WARNING")) == {"gps_mean"}


def test_report_pair_must_differ_only_in_force_gps(verified):
    site, a, b, run = verified
    odx_outputs(a)
    odx_outputs(b, force_gps=True)

    def errors(*extra, ok=False):
        out = site.run("odx-report", "--project", b, "--verified", run, *extra, ok=ok)
        return found(out), out

    result, out = errors("--pair", a, ok=True)                   # 실제 로그처럼 name·project_path만 다르다
    assert not result
    assert report(out)["log"]["pair"] == dict(project=str(a), errors=[], options_differ=[])

    def options(project, **changes):
        edit(project / "log.json", lambda log: log["options"].update(changes))

    # 결과를 바꾸지 않는 실행 관리용 값은 달라도 된다.
    options(a, max_concurrency=4, rerun_all=True, copy_to="/datasets/사본", gcp=f"/datasets/{a.name}/gcp_list.txt")
    options(b, max_concurrency=16, end_with="odm_report", geo=f"/datasets/{b.name}/geo.txt")
    assert not errors("--pair", a, ok=True)[0]
    options(a, smrf_window=18.0)
    options(b, smrf_window=9.0)
    result, _ = errors("--pair", a)
    assert set(result) == {"pair_options"} and "smrf_window(이 처리 9.0, 짝 18.0)" in result["pair_options"]
    assert "max_concurrency" not in result["pair_options"]
    options(b, smrf_window=18.0)
    options(a, gps_accuracy=5)                                   # 사진 위치 가중이 다르면 같은 조건이 아니다
    assert "gps_accuracy(이 처리 3, 짝 5)" in errors("--pair", a)[0]["pair_options"]
    options(a, gps_accuracy=3, matcher_neighbors=8)              # 한쪽 로그에만 있는 옵션
    assert "matcher_neighbors(이 처리 None, 짝 8)" in errors("--pair", a)[0]["pair_options"]
    edit(a / "log.json", lambda log: log["options"].pop("matcher_neighbors"))
    options(a, force_gps=True)                                   # 짝도 B: 짝 자체의 설정 검사(config_gps)에도 걸린다
    result, _ = errors("--pair", a)
    assert set(result) == {"pair_same_test", "pair_invalid"} and "config_gps" in result["pair_invalid"]
    options(a, force_gps=False)
    for key, value in (("version", "3.8.8"), ("images", 3), ("engine", "ODM")):
        before = json.loads((a / "log.json").read_text(encoding="utf-8"))[key]
        edit(a / "log.json", lambda log: log.update({key: value}))
        result, _ = errors("--pair", a)
        assert set(result) == {"pair_differs"} and str(value) in result["pair_differs"], key
        edit(a / "log.json", lambda log: log.update({key: before}))
    assert not errors("--pair", a, ok=True)[0]
    assert "--pair" in (site.run("odx-report", "--project", b, "--pair", b, ok=False) / "diagnostics.csv").read_text(encoding="utf-8")
    assert "--pair" in found(site.run("odx-report", "--project", b, "--pair", a / "없는 폴더", ok=False))["input_error"]


@pytest.mark.parametrize(("fault", "codes"), [
    ("failed", "odx_failed"),                 # 짝이 실패한 처리
    ("no_geo", "geo_not_applied"),            # 짝이 geo.txt 없이 돈 처리
    ("cache", "images_cache"),
    ("only_checkpoints", "only_checkpoints"),
    ("no_gcp", "config_gcp, odx_missing"),
    ("geo_changed", "input_changed"),         # 짝의 입력이 verify-ab 확인본과 다름
    ("no_log", "odx_missing"),
])
def test_report_pair_must_itself_be_valid(verified, fault, codes):
    site, a, b, run = verified
    odx_outputs(a)
    odx_outputs(b, force_gps=True)
    if fault == "failed":
        edit(a / "log.json", lambda log: log.update(success=False, error=dict(code=1, message="boom")))
    elif fault == "no_geo":
        edit(a / "log.json", lambda log: log["stages"][0].update(messages=log["stages"][0]["messages"][2:]))
    elif fault == "cache":
        say(a, "Loading images database: /datasets/x/images.json")
    elif fault == "only_checkpoints":
        say(a, "Only checkpoints in this GCP file. Enabling --force-gps")
    elif fault == "no_gcp":
        (a / "opensfm" / "ground_control_points.json").unlink()
        (a / "opensfm" / "config.yaml").write_text("bundle_use_gps: no\n", encoding="utf-8")
    elif fault == "geo_changed":
        with (a / "geo.txt").open("a", encoding="utf-8") as stream:
            stream.write("\n")
    elif fault == "no_log":
        (a / "log.json").unlink()
    out = site.run("odx-report", "--project", b, "--verified", run, "--pair", a, ok=False)
    errors = found(out)
    assert set(errors) == {"pair_invalid"} and f": {codes}. " in errors["pair_invalid"]
    assert report(out)["log"]["pair"]["errors"] == codes.split(", ")


def test_report_pair_must_reconstruct_the_same_photos(verified):
    site, a, b, run = verified
    odx_outputs(a)
    odx_outputs(b, force_gps=True)
    edit(a / "opensfm" / "stats" / "stats.json", lambda stats: stats["reconstruction_statistics"].update(reconstructed_shots_count=1))
    errors = found(site.run("odx-report", "--project", b, "--verified", run, "--pair", a, ok=False))
    assert set(errors) == {"pair_invalid", "pair_differs"} and "shots_lost" in errors["pair_invalid"]
    assert "이 처리 2장, 짝 1장" in errors["pair_differs"]
    # 빠진 사진을 설정으로 받아들여도, 두 시험이 재구성한 사진 수가 다르면 짝이 아니다.
    site.cfg["odx"] = {"max_lost_photos": 1}
    assert set(found(site.run("odx-report", "--project", b, "--verified", run, "--pair", a, ok=False))) == {"pair_differs"}


def test_report_quality_follows_config_and_warns_without_classes(verified):
    site, a, b, run = verified
    odx_outputs(a)
    edit(a / "log.json", lambda log: log["options"].update(pc_quality="medium", pc_classify=False))
    site.cfg["odx"] = {"expected_pc_quality": "medium"}          # 연습 처리: 설정으로 조건을 바꾼다
    out = site.run("odx-report", "--project", a)
    assert report(out)["log"]["pc_quality"] == "medium"
    codes = {r["code"] for r in csv_rows(out / "diagnostics.csv")}
    assert "pc_classify" in codes and "pc_quality" not in codes and "no_verified" in codes
    edit(a / "log.json", lambda log: log.update(version="3.8.8"))
    assert "3.8.8" in found(site.run("odx-report", "--project", a), "WARNING")["odx_version"]
    site.cfg["odx"] = {"expected_pc_quality": "medium", "expected_version": "3.8.8"}
    assert "odx_version" not in found(site.run("odx-report", "--project", a), "WARNING")
    site.cfg["odx"] = {"expected_pc_quality": "best"}
    assert "expected_pc_quality" in (site.run("odx-report", "--project", a, ok=False) / "diagnostics.csv").read_text(encoding="utf-8")
    for value in (-1, 1.5, True, "많이"):
        site.cfg["odx"] = {"max_lost_photos": value}
        assert "odx.max_lost_photos" in found(site.run("odx-report", "--project", a, ok=False))["input_error"]


def test_lost_photos_are_an_error_unless_accepted_in_config(verified):
    site, a, b, run = verified
    odx_outputs(a)
    edit(a / "opensfm" / "stats" / "stats.json", lambda stats: stats["reconstruction_statistics"].update(reconstructed_shots_count=1))
    errors = found(site.run("odx-report", "--project", a, "--verified", run, ok=False))
    assert set(errors) == {"shots_lost"} and "입력 2장 중 1장만" in errors["shots_lost"]
    site.cfg["odx"] = {"max_lost_photos": 1}
    out = site.run("odx-report", "--project", a, "--verified", run)
    assert set(found(out, "WARNING")) == {"shots_lost"}


def log_edit(change):
    return lambda a: edit(a / "log.json", change)


def stats_edit(change):
    return lambda a: edit(a / "opensfm" / "stats" / "stats.json", change)


def points_edit(change):
    return lambda a: edit(a / "opensfm" / "ground_control_points.json", lambda data: change(data["points"]))


def write(relative, text):
    return lambda a: (a / relative).write_text(text, encoding="utf-8")


def more_photos(log):
    log["stages"][0]["messages"][1:] = [dict(message="Updated 3 image positions", type="info"),
                                        dict(message="Found 3 usable images", type="info")]


FAULTS = {
    # log.json: 실행 결과와 옵션
    "failed": (log_edit(lambda log: log.update(success=False, error=dict(code=1, message="boom"))), {"odx_failed"}),
    "use_exif": (log_edit(lambda log: log["options"].update(use_exif=True)), {"use_exif"}),
    "pc_quality": (log_edit(lambda log: log["options"].update(pc_quality="medium")), {"pc_quality"}),
    "feature_quality": (log_edit(lambda log: log["options"].update(feature_quality="medium")), {"feature_quality"}),
    "gcp_elsewhere": (log_edit(lambda log: log["options"].update(gcp="/datasets/예전/gcp_list.txt")), {"input_path"}),
    "geo_elsewhere": (log_edit(lambda log: log["options"].update(geo="/datasets/시험A/다른 geo.txt")), {"input_path"}),
    # log.json: ODX가 남긴 메시지(문구는 ODX 소스 그대로)
    "partial_geo": (log_edit(lambda log: log["stages"][0]["messages"][1].update(message="Updated 1 image positions")), {"geo_partial"}),
    "no_geo": (log_edit(lambda log: log["stages"][0]["messages"].pop(1)), {"geo_not_applied"}),
    "gps_dop": (lambda a: say(a, "Forcing GPS DOP to 3 for all images"), {"gps_accuracy"}),
    "only_checkpoints": (lambda a: say(a, "Only checkpoints in this GCP file. Enabling --force-gps"), {"only_checkpoints"}),
    "geo_missing": (lambda a: say(a, "Image geolocation file /datasets/시험A/geo.txt does not exist"), {"geo_missing"}),
    "gcp_image": (lambda a: say(a, "Cannot find 가.JPG in image list, it will not be used as ground control point."),
                  {"gcp_image_missing"}),
    "corrupted": (lambda a: say(a, "나.jpeg seems corrupted and will not be used"), {"photo_corrupted"}),
    "cache": (lambda a: say(a, "Loading images database: /datasets/시험A/images.json"), {"images_cache"}),
    "reused_setup": (lambda a: say(a, "/datasets/시험A/opensfm/image_list.txt already exists, not rerunning OpenSfM setup", 1),
                     {"outputs_reused"}),
    "reused_exif": (lambda a: say(a, "/datasets/시험A/opensfm/exif already exists, not rerunning photo to metadata", 1),
                    {"outputs_reused"}),
    "reused_features": (lambda a: say(a, "Detect features already done: /datasets/시험A/opensfm/features exists", 1), {"outputs_reused"}),
    "reused_matches": (lambda a: say(a, "Match features already done: /datasets/시험A/opensfm/matches exists", 1), {"outputs_reused"}),
    "reused_tracks": (lambda a: say(a, "Found a valid OpenSfM tracks file in: /datasets/시험A/opensfm/tracks.csv", 1), {"outputs_reused"}),
    "reused_reconstruction": (lambda a: say(a, "Found a valid OpenSfM reconstruction file in: /datasets/시험A/opensfm/reconstruction.json", 1),
                              {"outputs_reused"}),
    "reused_stats": (lambda a: say(a, "Found existing reconstruction stats /datasets/시험A/opensfm/stats/stats.json", 1), {"outputs_reused"}),
    "merged": (lambda a: say(a, "Multiple reconstructions detected (2), this might be an indicator that some areas "
                                "did not have sufficient overlap", 1), {"reconstructions_merged"}),
    "photo_count": (log_edit(more_photos), {"photo_count"}),
    # opensfm/config.yaml
    "config_gps": (write("opensfm/config.yaml", "bundle_use_gcp: yes\n"), {"config_gps"}),
    "config_gcp": (write("opensfm/config.yaml", "bundle_use_gps: no\n"), {"config_gcp"}),
    # ODX가 읽은 점이 gcp_list.txt와 값까지 같은가
    "dropped_mark": (points_edit(lambda points: points[1]["observations"].pop()), {"gcp_not_reflected"}),
    "height_differs": (points_edit(lambda points: points[1]["position"].update(altitude=points[1]["position"]["altitude"] + 0.01)),
                       {"gcp_not_reflected"}),
    "plane_differs": (points_edit(lambda points: points[0]["position"].update(longitude=points[0]["position"]["longitude"] + 1e-7)),
                      {"gcp_not_reflected"}),                                      # 경도 1e-7도는 약 9 mm
    "pixel_differs": (points_edit(lambda points: points[1]["observations"][0]["projection"].__setitem__(1, 0.0)), {"gcp_not_reflected"}),
    "role_differs": (points_edit(lambda points: points[0].update(role="checkpoint")), {"point_role", "point_count"}),
    "no_gcp_list": (lambda a: (a / "gcp_list.txt").unlink(), {"gcp_list_missing", "input_moved"}),
    "input_changed": (lambda a: (a / "geo.txt").write_text((a / "geo.txt").read_text(encoding="utf-8") + "\n", encoding="utf-8"),
                      {"input_changed"}),
    # opensfm/stats/stats.json
    "no_stats": (lambda a: (a / "opensfm" / "stats" / "stats.json").unlink(), {"odx_missing"}),
    "check_lost": (stats_edit(lambda stats: stats["gcp_errors"]["details"][1].update(error=None, n_inliers=0, observations=[])),
                   {"point_not_triangulated"}),
    "check_absent": (stats_edit(lambda stats: stats["gcp_errors"]["details"].pop(1)), {"point_not_triangulated"}),
    "components": (stats_edit(lambda stats: stats["reconstruction_statistics"].update(components=2)), {"components"}),
    # 구조가 예상과 다른 파일: 프로그램 오류로 죽지도, 확인한 것 없이 성공하지도 않는다
    "log_null": (write("log.json", "null"), {"odx_format"}),
    "log_cut": (lambda a: (a / "log.json").write_text((a / "log.json").read_text(encoding="utf-8")[:300], encoding="utf-8"),
                {"odx_format"}),
    "log_stages_null": (log_edit(lambda log: log.update(stages=None)), {"geo_not_applied", "photo_count"}),
    "log_options_list": (log_edit(lambda log: log.update(options=[1])), {"odx_format"}),
    "config_list": (write("opensfm/config.yaml", "- a\n"), {"odx_format"}),
    "config_cut": (write("opensfm/config.yaml", "align_method: [auto\n"), {"odx_format"}),
    "config_empty": (write("opensfm/config.yaml", ""), {"odx_format"}),
    "points_no_marks": (points_edit(lambda points: points[0].pop("observations")), {"odx_format"}),
    "stats_empty": (write("opensfm/stats/stats.json", "{}"), {"odx_format"}),
    "stats_list": (write("opensfm/stats/stats.json", "[]"), {"odx_format"}),
    "stats_no_reprojection": (stats_edit(lambda stats: stats["gcp_errors"]["details"][0]["observations"][0].pop("reprojected")),
                              {"odx_format"}),
    "stats_error_text": (stats_edit(lambda stats: stats["gcp_errors"]["details"][0].update(error="none")), {"odx_format"}),
    "stats_bias_text": (stats_edit(lambda stats: stats["camera_errors"][CAMERA].update(bias="none")), {"odx_format"}),
}


@pytest.mark.parametrize("fault", FAULTS)
def test_report_faults(verified, fault):
    site, a, b, run = verified
    odx_outputs(a)
    change, codes = FAULTS[fault]
    change(a)
    out = site.run("odx-report", "--project", a, "--verified", run, ok=False)
    assert set(found(out)) == codes
    assert (out / "odx_report.json").exists()          # 문제가 있어도 보고서는 남긴다
    assert (out / "point_errors.csv").exists()


def test_gcp_that_odx_could_not_triangulate_is_a_warning(verified):
    # 검사점이면 판정할 수 없어 오류지만(위 표), GCP 하나가 삼각측량되지 않은 것은 결과를 볼 수 있으므로 경고다.
    site, a, b, run = verified
    odx_outputs(a)
    edit(a / "opensfm" / "stats" / "stats.json",
         lambda stats: stats["gcp_errors"]["details"][0].update(error=None, n_inliers=0, observations=[]))
    out = site.run("odx-report", "--project", a, "--verified", run)
    assert set(found(out, "WARNING")) == {"point_not_triangulated"}
    assert report(out)["results"]["gcp"] == dict(points=1, with_error=0)
    edit(a / "opensfm" / "stats" / "stats.json", lambda stats: stats["gcp_errors"]["details"].pop(0))
    out = site.run("odx-report", "--project", a, "--verified", run)
    assert set(found(out, "WARNING")) == {"point_not_triangulated"}
    assert {r["point"]: r["note"] for r in csv_rows(out / "point_errors.csv")}["기준A"] == "stats.json에 없음"


def test_unreadable_log_does_not_guess_the_test(verified):
    # log.json을 못 읽으면 A인지 B인지 모른다. B 프로젝트를 A로 여겨 엉뚱한 오류를 보태지 않는다.
    site, a, b, run = verified
    odx_outputs(b, force_gps=True, shift=(0.0, 0.0, -27.9))
    (b / "log.json").write_text("{", encoding="utf-8")
    out = site.run("odx-report", "--project", b, "--verified", run, ok=False)
    assert set(found(out)) == {"odx_format"} and report(out)["test"] is None
    assert report(out)["results"]["check"]["rmse_h_m"] == 0.12          # 읽을 수 있는 것은 그대로 남긴다


def test_explicit_paths_to_the_project_files_are_accepted(verified):
    site, a, b, run = verified
    odx_outputs(a)
    edit(a / "log.json", lambda log: log["options"].update(gcp=f"/datasets/{a.name}/gcp_list.txt", geo=f"/datasets/{a.name}/geo.txt"))
    assert not found(site.run("odx-report", "--project", a, "--verified", run))


def test_points_without_checkpoints_cannot_be_judged(verified):
    # make-gcp는 검사점 없는 입력을 만들지 않는다. 손으로 만든 gcp_list.txt로 처리했을 때의 일이다.
    site, a, b, run = verified
    lines = (a / "gcp_list.txt").read_text(encoding="utf-8").splitlines()
    (a / "gcp_list.txt").write_text("\n".join(line for line in lines if "CHK-" not in line) + "\n", encoding="utf-8")
    odx_outputs(a)
    out = site.run("odx-report", "--project", a)
    assert set(found(out, "WARNING")) == {"no_checkpoints", "no_verified"} and report(out)["results"]["check"]["points"] == 0


def test_verified_must_be_a_verify_ab_run(verified):
    site, a, b, run = verified
    odx_outputs(a)
    assert "ab_manifest.json이 없습니다" in found(site.run("odx-report", "--project", a, "--verified", a, ok=False))["input_error"]
    (a / "ab_manifest.json").write_text("[]", encoding="utf-8")
    assert "형식" in found(site.run("odx-report", "--project", a, "--verified", a, ok=False))["input_error"]
    (a / "ab_manifest.json").write_text("{", encoding="utf-8")
    assert "읽을 수 없습니다" in found(site.run("odx-report", "--project", a, "--verified", a, ok=False))["input_error"]


@pytest.mark.parametrize(("header", "epsg"), [
    ("EPSG:5187", 5187), ("WGS84 UTM 52N", 32652), ("wgs84 utm 17s", 32717),
    ("+proj=utm +zone=52 +datum=WGS84 +units=m +no_defs", 32652), ("부산 좌표계", None), ("", None),
])
def test_gcp_list_header_forms(header, epsg):
    crs = header_crs(header)
    if epsg is None:
        assert crs is None
    else:
        assert crs.equals(f"EPSG:{epsg}", ignore_axis_order=True)


def test_unknown_gcp_header_still_compares_heights(verified):
    site, a, b, run = verified
    odx_outputs(a)
    text = (a / "gcp_list.txt").read_text(encoding="utf-8")
    (a / "gcp_list.txt").write_text(text.replace("EPSG:5187", "부산 좌표계", 1), encoding="utf-8")
    out = site.run("odx-report", "--project", a)
    assert set(found(out, "WARNING")) == {"gcp_crs", "no_verified"}
    edit(a / "opensfm" / "ground_control_points.json", lambda data: data["points"][0]["position"].update(altitude=0.0))
    assert set(found(site.run("odx-report", "--project", a, ok=False))) == {"gcp_not_reflected"}
