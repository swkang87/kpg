import shutil

from PIL import Image
import pytest

from conftest import BASIC, csv_rows, jpeg
from kpg import __version__


def test_format_precision_first_mark_prefix_cp949_preview(site):
    site.cfg.pop("height")
    site.cfg.pop("rtk")
    out = site.run("make-gcp", "--preview")
    data = (out / "gcp_list.txt").read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    header, *lines = data.decode("utf-8").splitlines()
    assert header == "EPSG:5187"
    assert len(lines) == 4 and all(len(line.split()) == 7 for line in lines)
    assert lines[0].split() == ["200000.235", "600000.123", "71.234", "63.1234567890", "45.01000", "가.JPG", "기준A"]
    assert all(l.endswith(" CHK-검사B") for l in lines[1:])
    assert csv_rows(out / "gcp_check.csv")[0]["accuracy_px"] == "0.3456"
    assert {r["output"]: r["marked_images"] for r in csv_rows(out / "point_name_map.csv")} == {"기준A": "1", "CHK-검사B": "3"}
    log = (out / "run_log.txt").read_text(encoding="utf-8")
    assert f"kpg {__version__}  make-gcp" in log
    assert "cp949" in log and "mtime_ns=" in log and site.config.read_text(encoding="utf-8") in log
    previews = [r for r in csv_rows(out / "preview_index.csv") if r["point"] == "CHK-검사B"]
    assert len(previews) == 3 and previews[0]["image"] == "나.jpeg"
    for row in previews:
        with Image.open(out / row["file"]) as image:
            assert image.format == "PNG"
            assert any(color == (255, 35, 35) for count, color in image.getcolors(100000))


@pytest.mark.parametrize(("survey", "fragment"), [
    (["chk-G,GCP,600000,200000,10"], "예약 접두어"),
    (["a,CP,600000,200000,10", "chk-a,CP,600010,200010,10"], "출력 점명 충돌"),
    (["기준A,GCP,600000.0001,200000,70", "검사B,CP,600000.0002,200000,70"], "E/N/H 동일"),
    ([" a ,GCP,600000,200000,10", "A,CP,600010,200010,10"], "중복 측량 점명"),
    (["기준A,미정,600000,200000,10"], "매핑에 없는 역할"),
    (["기준A,GCP,,200000,10"], "유한한 숫자"),
    (["기준A,GCP,문자,200000,10"], "유한한 숫자"),
    (["기준A,GCP,600000,200000,NaN"], "유한한 숫자"),
    (["기준A,GCP,600000,Infinity,100"], "유한한 숫자"),
    (["검사B,CP,600000,200000,10"], "missing_gcp"),
    (["기준A,GCP,600000,200000,10"], "missing_check"),
])
def test_survey_failures(site, survey, fragment):
    site.cfg["names"] = {"point_case_sensitive": False}
    site.survey(*survey)
    out = site.run("make-gcp", ok=False)
    assert fragment in (out / "gcp_check.csv").read_text(encoding="utf-8")
    assert not (out / "gcp_list.txt").exists()


def test_mark_failures_reported_together(site):
    site.marks("가.JPG,없는점,0,1,0.50", "없는.jpg,기준A,2,3,0.50", "가.JPG,기준A,128,2,0.50",
               "가.JPG,기준A,3,3,0.50", "나.jpeg,검사B,1,NaN,0.7", "나.jpeg,검사B,1,1,-Infinity")
    out = site.run("make-gcp", ok=False)
    rows = csv_rows(out / "gcp_check.csv")
    assert {"missing_point", "missing_image", "pixel_bounds", "duplicate_mark", "mark_number"} <= {r["code"] for r in rows}
    assert any(r["accuracy_px"] == "-Infinity" for r in rows)


def test_axis_reversal_inside_broad_ranges_and_crs_mismatch(site):
    site.cfg["crs"] = {"bounds_check": dict(e_min=100000, e_max=400000, n_min=100000, n_max=700000),
                       "survey_controls": {"기준A": dict(easting_m=210000, northing_m=295000, tolerance_m=0.02)}}
    site.survey("기준A,GCP,210000,295000,70", "검사B,CP,295010,210020,73")
    out = site.run("make-gcp", ok=False)
    assert "독립 현장 기준점과 불일치" in (out / "gcp_check.csv").read_text(encoding="utf-8")
    site.survey("기준A,GCP,295000,210000,70", "검사B,CP,295010,210020,73")
    site.move_photos(210000, 295000)
    site.run("make-gcp")
    site.cfg["survey"]["horizontal_crs"] = "EPSG:5186"
    out = site.run("make-gcp", ok=False)
    assert "CRS" in (out / "gcp_check.csv").read_text(encoding="utf-8")


def test_manual_columns_offsets_paths_and_safe_preview(site):
    site.survey("CON,GCP,600000,200000,30", "chk-../점,CP,600005,200005,40", encoding="utf-8-sig")
    site.cfg["names"] = {"image_case_sensitive": False, "point_case_sensitive": False}
    site.cfg["marks"].update(delimiter="tab", has_header=True, pixel_offset_x=0.5, pixel_offset_y=-0.25,
                             columns=dict(point="점", image="사진", px="x", py="y", accuracy_px="정확도"))
    site.marks("점\t사진\tx\ty\t정확도", "con\tD:\\현장 사진\\가.jpg\t10.1250\t2.7500\t1",
               "chk-../점\t가.JPG\t1\t2\t1", "chk-../점\t나.jpeg\t63\t48\t1")
    out = site.run("make-gcp", "--preview")
    lines = (out / "gcp_list.txt").read_text(encoding="utf-8").splitlines()
    assert lines[1].endswith("10.6250 2.5000 가.JPG CON") and lines[2].endswith(" CHK-../점")
    mapping = csv_rows(out / "point_name_map.csv")
    assert len({r["preview_dir"] for r in mapping}) == 2
    for r in mapping:
        assert r["preview_dir"].startswith("_점_")
        assert (out / "preview" / r["preview_dir"]).is_dir()
    assert "utf-8-sig" in (out / "run_log.txt").read_text(encoding="utf-8")


def test_columns_one_based_and_full_filename_case(site):
    site.cfg["marks"]["columns"] = {"image": 0, "point": 2, "px": 3, "py": 4, "accuracy_px": 5}
    out = site.run("make-gcp", ok=False)
    assert "1부터" in (out / "gcp_check.csv").read_text(encoding="utf-8")
    del site.cfg["marks"]["columns"]
    site.marks("가.jpg,기준A,30,30,0.5", "나.jpeg,검사B,30,30,0.5")
    out = site.run("make-gcp", ok=False)
    assert "missing_image" in (out / "gcp_check.csv").read_text(encoding="utf-8")


def test_rotated_marks_and_failed_rerun_isolation(site):
    old = site.run("make-gcp")
    original = (old / "gcp_list.txt").read_bytes()
    jpeg(site.photos / "가.JPG", BASIC, orientation=6)
    out = site.run("make-gcp", "--preview", ok=False)
    assert old != out and (old / "gcp_list.txt").read_bytes() == original
    assert not (out / "gcp_list.txt").exists() and not (out / "preview").exists()
    assert "orientation" in (out / "gcp_check.csv").read_text(encoding="utf-8")


@pytest.mark.parametrize("command", ["make-gcp", "make-geo"])
@pytest.mark.parametrize("filename", ["가.JPG", "가.jpg", "공백 사진.jpg"])
def test_recursive_filename_collisions_and_space(site, command, filename):
    site.cfg["photos"]["recursive"] = True
    other = site.photos / "다른 폴더" / filename
    other.parent.mkdir()
    shutil.copyfile(site.photos / "가.JPG", other)
    out = site.run(command, ok=False)
    assert filename in (out / "run_log.txt").read_text(encoding="utf-8")
    assert not (out / ("geo.txt" if command == "make-geo" else "gcp_list.txt")).exists()


def test_headerless_variant_and_offset_precision(site):
    site.cfg["marks"].update(pixel_offset_x="0.1", pixel_offset_y=0)
    px = "12.1234567890123456789012345678901234"
    site.marks(f"가.JPG,기준A,{px},3,0.50,현장메모", "가.JPG,검사B,2,5,1,동일점", "나.jpeg,검사B,3,4,0.5,동일점")
    failed = site.run("make-gcp", ok=False)
    assert "row_width" in (failed / "gcp_check.csv").read_text(encoding="utf-8")
    site.cfg["marks"]["field_count"] = 6
    out = site.run("make-gcp")
    assert (out / "gcp_list.txt").read_text(encoding="utf-8").splitlines()[1].split()[3] == "12.2234567890123456789012345678901234"


def test_site_bounds_enforced_for_both_writers(site):
    site.cfg["crs"] = {"bounds_check": dict(e_min=120000, e_max=180000, n_min=570000, n_max=620000)}
    for cmd in ("make-gcp", "make-geo"):
        out = site.run(cmd, ok=False)
        assert "현장 범위 밖" in (out / "run_log.txt").read_text(encoding="utf-8")


def test_axis_swap_caught_by_photo_positions_without_controls(site):
    # 부산 부근 참값 X(N)=293051, Y(E)=206812. 측량표의 X·Y 열을 바꿔 적은 경우.
    site.cfg["crs"] = {"bounds_check": dict(e_min=100000, e_max=400000, n_min=100000, n_max=700000)}
    site.move_photos(206812.9, 293051.1)
    site.survey("기준A,GCP,206812.9,293051.1,70", "검사B,검사점,206830,293060,73")
    out = site.run("make-gcp", ok=False)
    rows = [r for r in csv_rows(out / "gcp_check.csv") if r["code"] == "photo_distance"]
    assert len(rows) == 4 and "X·Y 열 순서" in rows[0]["message"]
    assert not (out / "gcp_list.txt").exists()
    site.survey("기준A,GCP,293051.1,206812.9,70", "검사B,검사점,293060,206830,73")
    out = site.run("make-gcp")
    distances = {r["output"]: float(r["max_photo_distance_m"]) for r in csv_rows(out / "point_name_map.csv")}
    assert distances["기준A"] < 1 and 19 < distances["CHK-검사B"] < 21


def test_photo_distance_limit_and_missing_position(site):
    site.cfg["crs"] = {"max_photo_distance_m": 10}
    out = site.run("make-gcp", ok=False)
    rows = [r for r in csv_rows(out / "gcp_check.csv") if r["code"] == "photo_distance"]
    assert {r["point"] for r in rows} == {"검사B"} and "허용 10 m" in rows[0]["message"]
    site.cfg["crs"] = {"max_photo_distance_m": 0}
    out = site.run("make-gcp", ok=False)
    assert "양수" in (out / "gcp_check.csv").read_text(encoding="utf-8")
    del site.cfg["crs"]
    jpeg(site.photos / "나.jpeg", {**BASIC, "GpsLongitude": None, "GpsLatitude": None})
    out = site.run("make-gcp", ok=False)
    rows = [r for r in csv_rows(out / "gcp_check.csv") if r["code"] == "photo_position"]
    assert [r["image"] for r in rows] == ["나.jpeg"] and "XMP" in rows[0]["message"]


def test_check_baseline_recorded_and_weak_geometry_warned(site):
    from conftest import lonlat
    site.cfg.pop("height"); site.cfg.pop("rtk")
    # 검사B를 본 두 사진: 가.JPG는 (200000, 600000), 나.jpeg는 동쪽 6 m. 고도 12.3 m -> 비 0.49
    lon, lat = lonlat(200006, 600000)
    jpeg(site.photos / "나.jpeg", {**BASIC, "GpsLongitude": lon, "GpsLatitude": lat})
    site.marks("가.JPG,기준A,63,45,0.3", "가.JPG,검사B,2,2,0.5", "나.jpeg,검사B,60,45,0.6")
    out = site.run("make-gcp")
    row = {r["output"]: r for r in csv_rows(out / "point_name_map.csv")}["CHK-검사B"]
    assert (row["max_baseline_m"], row["base_height_ratio"]) == ("6.0", "0.49")
    assert "weak_check_geometry" not in (out / "gcp_check.csv").read_text(encoding="utf-8")
    site.cfg["marks"]["min_check_base_height_ratio"] = 0.6
    out = site.run("make-gcp")
    rows = [r for r in csv_rows(out / "gcp_check.csv") if r["code"] == "weak_check_geometry"]
    assert [r["point"] for r in rows] == ["CHK-검사B"] and "6.0 m" in rows[0]["message"]
