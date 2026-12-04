import math
import struct

from PIL import Image, TiffImagePlugin
from pyproj import Transformer, network
import pytest

from conftest import BASIC, csv_rows, jpeg
from kpg.config import Config, InputError
from kpg.crs import Plane
from kpg.geoid import TextGrid


def test_parser_contract_and_grid_height(site):
    out = site.run("make-geo")
    header, *lines = (out / "geo.txt").read_text(encoding="utf-8").splitlines()
    assert header == "EPSG:5187" and len(lines) == 2
    # Read it as nine positional tokens, independently of the writer and its validator.
    name, e, n, z, yaw, pitch, roll, horizontal, vertical = lines[0].split()
    assert name == "가.JPG"
    assert (float(e), float(n), float(z)) == (200000, 600000, 70)
    assert all(math.isnan(float(v)) for v in (yaw, pitch, roll))
    assert tuple(map(float, (horizontal, vertical))) == (0.02, 0.03)
    reverse = Transformer.from_crs(5187, 4326, always_xy=True)
    assert reverse.transform(float(e), float(n), float(z)) == pytest.approx((129, 38, 70), abs=1e-10, rel=0)
    assert (out / "selected_photos.txt").read_text(encoding="utf-8").splitlines() == ["가.JPG", "나.jpeg"]
    assert "다.jpg\texclude RtkFlag=34" in (out / "excluded_photos.txt").read_text(encoding="utf-8")
    d = csv_rows(out / "geo_detail.csv")
    for row in d:
        assert [float(row[k]) for k in ("h_ellipsoid_m", "geoid_N_m", "H_orthometric_m")] == [100, 30, 70]
    assert d[2]["included"] == "no" and d[2]["horizontal_accuracy_m"] == ""
    assert network.is_network_enabled() is False


@pytest.mark.parametrize("bad", [None, "0", "-1", "nan", "Infinity", "?", "-inf"])
@pytest.mark.parametrize("policy", ["exclude", "downweight"])
def test_invalid_std_uses_policy_before_floor(site, bad, policy):
    jpeg(site.photos / "가.JPG", {**BASIC, "RtkStdLat": bad})
    site.cfg["rtk"]["non_fixed_policy"] = policy
    out = site.run("make-geo")
    rows = {r["image"]: r for r in csv_rows(out / "geo_detail.csv")}
    a, float_photo = rows["가.JPG"], rows["다.jpg"]
    assert "RtkStdLat" in a["reason"] and "RtkFlag=34" in float_photo["reason"]
    if policy == "exclude":
        assert a["included"] == float_photo["included"] == "no"
    else:
        for r in (a, float_photo):
            assert r["included"] == "yes"
            assert float(r["horizontal_accuracy_m"]) == float(r["vertical_accuracy_m"]) == 5.0


def test_rss_floor_and_alternate_modes(site):
    jpeg(site.photos / "가.JPG", {**BASIC, "RtkStdLat": 0.03, "RtkStdLon": 0.04, "RtkStdHgt": 0.0001})
    site.cfg["rtk"]["horizontal_accuracy_method"] = "rss"
    site.cfg["height"]["mode"] = "ellipsoidal"
    site.cfg["survey"]["height_type"] = "ellipsoidal"
    out = site.run("make-geo")
    p = csv_rows(out / "geo_detail.csv")[0]
    assert float(p["horizontal_accuracy_m"]) == pytest.approx(0.05)
    assert float(p["vertical_accuracy_m"]) == 0.01
    assert p["H_orthometric_m"] == p["geoid_N_m"] == "" and float(p["z_output_m"]) == 100
    site.cfg["height"].update(mode="constant_n", constant_n_m=20)
    site.cfg["survey"]["height_type"] = "orthometric"
    out = site.run("make-geo")
    assert float(csv_rows(out / "geo_detail.csv")[0]["z_output_m"]) == 80
    assert "시험 확인용" in (out / "run_log.txt").read_text(encoding="utf-8")


@pytest.mark.parametrize(("section", "key", "value", "text"), [
    ("rtk", "non_fixed_policy", None, "non_fixed_policy"),
    ("height", "photo_altitude_is_ellipsoidal", False, "true"),
    ("height", "photo_altitude_is_ellipsoidal", "true", "true"),
    ("height", "photo_height_evidence", None, "photo_height_evidence"),
    ("survey", "height_type", "ellipsoidal", "orthometric"),
    ("survey", "vertical_reference", None, "vertical_reference"),
    ("survey", "geoid_model_name", "다른버전", "모델"),
    ("height", "geoid_grid_file", "missing.gtx", "missing.gtx"),
    ("height", "grid_checks", [], "grid_checks"),
    ("height", "expected_altitude_type", "Orthometric", "충돌"),
    ("height", "n_sanity_range", [40, 50], "범위"),
    ("rtk", "min_accuracy_m", 0, "양수"),
])
def test_missing_or_inconsistent_settings(site, section, key, value, text):
    site.cfg[section][key] = value
    out = site.run("make-geo", ok=False)
    assert text in (out / "run_log.txt").read_text(encoding="utf-8")
    assert not (out / "geo.txt").exists() and (out / "geo_detail.csv").is_file()


@pytest.mark.parametrize("tags", [
    {"AltitudeType": "GpsFusionAlt"}, {"AltitudeType": None}, {"AbsoluteAltitude": None}, {"AbsoluteAltitude": "NaN"},
    {"GpsLatitude": 40}, {"GpsLongitude": "inf"}, {"GpsLongitude": None}, {"RtkFlag": "inf"},
])
def test_downweight_requires_valid_reference_height_and_coords(site, tags):
    site.cfg["rtk"]["non_fixed_policy"] = "downweight"
    jpeg(site.photos / "다.jpg", {**BASIC, "RtkFlag": 34, **tags})
    out = site.run("make-geo", ok=False)
    detail = csv_rows(out / "geo_detail.csv")[-1]
    assert detail["included"] == "error" and detail["reason"]
    assert not (out / "geo.txt").exists()


def test_all_missing_altitude_types_need_independent_evidence(site):
    for path in site.photos.iterdir():
        jpeg(path, {**BASIC, "AltitudeType": None})
    site.cfg["height"]["expected_altitude_type"] = None
    site.run("make-geo")
    del site.cfg["height"]["expected_altitude_type"]
    assert "expected_altitude_type" in (site.run("make-geo", ok=False) / "run_log.txt").read_text(encoding="utf-8")


def test_model_cross_checks_and_unsupported_format(site):
    check = site.cfg["height"]["grid_checks"][0]
    check["geoid_n_m"] = -30
    assert "조회값 불일치" in (site.run("make-geo", ok=False) / "run_log.txt").read_text(encoding="utf-8")
    check["geoid_n_m"] = 30
    check["H_orthometric_m"] = 65
    assert "기준점" in (site.run("make-geo", ok=False) / "run_log.txt").read_text(encoding="utf-8")
    (site.base / "격자.bin").write_bytes(b"unknown")
    site.cfg["height"]["geoid_grid_file"] = "격자.bin"
    assert "지원하지 않는" in (site.run("make-geo", ok=False) / "run_log.txt").read_text(encoding="utf-8")


def test_bilinear_corners_edges_holes_nodata():
    grid = TextGrid("39 130 48\n37 128 8\n39 128 24\n37 130 16")
    assert grid.at(128.5, 38.5) == 25.0  # 1.5 + 1 + 13.5 + 9
    assert grid.at(130, 39) == 48 and grid.at(129, 39) == 36
    with pytest.raises(InputError, match="범위 밖"):
        grid.at(127.9999, 39)
    with pytest.raises(InputError, match="직사각"):
        TextGrid("39 130 48\n37 128 8\n39 128 24")
    with pytest.raises(InputError, match="중복"):
        TextGrid("39 130 48\n39 130 47")
    missing = TextGrid("39 130 -9999\n37 128 8\n39 128 24\n37 130 16", nodata=-9999)
    assert missing.at(128, 37) == 8
    with pytest.raises(InputError, match="결측"):
        missing.at(129, 38)


@pytest.mark.parametrize("ext", ["gtx", "tif"])
def test_local_proj_grid_files_with_spaces(site, ext, monkeypatch):
    monkeypatch.setenv("PROJ_NETWORK", "ON")
    path = site.base / ("한글 격자." + ext)
    if ext == "gtx":
        path.write_bytes(struct.pack(">4d2i4f", 37, 128, 2, 2, 2, 2, 15, 25, 35, 45))
    else:
        image = Image.new("F", (2, 2))
        image.putdata([35, 45, 15, 25])  # north row first
        tags = TiffImagePlugin.ImageFileDirectory_v2()
        tags[277] = 1  # Explicit SamplesPerPixel required by PROJ
        tags[33550] = (2.0, 2.0, 0.0)
        tags[33922] = (0.0, 0.0, 0.0, 128.0, 39.0, 0.0)
        tags[34735] = (1, 1, 0, 3, 1024, 0, 1, 2, 1025, 0, 1, 2, 2048, 0, 1, 4326)
        image.save(path, tiffinfo=tags)
    site.cfg["height"]["geoid_grid_file"] = path.name
    out = site.run("make-geo")
    assert float(csv_rows(out / "geo_detail.csv")[0]["geoid_N_m"]) == pytest.approx(30)
    assert network.is_network_enabled() is False
    jpeg(site.photos / "가.JPG", {**BASIC, "GpsLongitude": 135})
    out = site.run("make-geo", ok=False)
    assert not (out / "geo.txt").exists()


def test_epsg5187_origin_and_alternative_crs(site):
    plane = Plane(Config.load(site.save()))
    assert plane.forward(129, 38) == pytest.approx((200000, 600000), abs=0.001, rel=0)
    # PUSN record 12, NGII notice 2008-259. Apply the 2010 false origin to
    # published unshifted easting +6812.916 and northing -306948.860 metres.
    busan = plane.forward(129 + 4 / 60 + 29.4402 / 3600, 35 + 14 / 60 + 2.1759 / 3600)
    assert busan == pytest.approx((206812.916, 293051.140), abs=0.001, rel=0)
    site.cfg["crs"] = {"horizontal": "EPSG:5186"}
    site.cfg["survey"]["horizontal_crs"] = "EPSG:5186"
    assert Plane(Config.load(site.save())).forward(127, 38) == pytest.approx((200000, 600000), abs=0.001, rel=0)


def test_all_photos_excluded_leaves_reasons(site):
    site.cfg["rtk"]["fixed_flag_values"] = [99]
    out = site.run("make-geo", ok=False)
    assert len((out / "excluded_photos.txt").read_text(encoding="utf-8").splitlines()) == 3
    assert "empty_selection" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    assert not (out / "selection.json").exists() and not (out / "selected_photos.txt").exists()


def test_proj_grid_nodata_is_not_a_height(site):
    path = site.base / "결측.gtx"
    path.write_bytes(struct.pack(">4d2i4f", 37, 128, 2, 2, 2, 2, *[-88.8888] * 4))
    site.cfg["height"]["geoid_grid_file"] = path.name
    out = site.run("make-geo", ok=False)
    assert not (out / "geo.txt").exists() and (out / "diagnostics.csv").is_file()


def test_geoid_grid_missing_independent_check_is_rejected(site):
    site.cfg["height"]["grid_checks"][0].pop("tolerance_m")
    out = site.run("make-geo", ok=False)
    assert "tolerance_m" in (out / "run_log.txt").read_text(encoding="utf-8")


def test_mixed_xmp_exif_coordinate_sources_stop_make_geo(site):
    rat = TiffImagePlugin.IFDRational
    info = Image.Exif()
    info[34853] = {3: "E", 4: (rat(128), rat(30), rat(0))}   # EXIF 경도 128.5, XMP 경도 없음
    jpeg(site.photos / "가.JPG", {**BASIC, "GpsLongitude": None}, exif=info)
    out = site.run("make-geo", ok=False)
    rows = {r["image"]: r for r in csv_rows(out / "geo_detail.csv")}
    assert (rows["가.JPG"]["latitude_source"], rows["가.JPG"]["longitude_source"]) == ("XMP", "EXIF")
    assert rows["가.JPG"]["included"] == "error" and "경도 EXIF" in rows["가.JPG"]["reason"]
    assert not (out / "geo.txt").exists()
    # inspect-photos는 출처를 기록만 한다.
    rows = {r["image"]: r for r in csv_rows(site.run("inspect-photos") / "photos_meta.csv")}
    assert rows["가.JPG"]["longitude_source"] == "EXIF"
    # RTK 정책으로 제외되는 사진은 좌표 출처가 섞여도 제외 사유에 기록만 한다.
    jpeg(site.photos / "가.JPG", {**BASIC, "GpsLongitude": None, "RtkFlag": 34}, exif=info)
    jpeg(site.photos / "다.jpg", {**BASIC, "RtkFlag": 50})
    out = site.run("make-geo")
    detail = {r["image"]: r for r in csv_rows(out / "geo_detail.csv")}
    assert detail["가.JPG"]["included"] == "no" and "좌표·높이 미사용" in detail["가.JPG"]["reason"]
