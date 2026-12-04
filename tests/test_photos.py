import struct

from PIL import Image, TiffImagePlugin

from conftest import BASIC, csv_rows, jpeg
from kpg.dji_meta import photo_data


def test_dji_app1_and_independent_inspect(site, capsys):
    site.cfg = {k: site.cfg[k] for k in ("photos", "project")}
    (site.base / "마킹.txt").unlink()
    (site.base / "합성 격자.txt").unlink()
    jpeg(site.photos / "다.jpg", {**BASIC, "GpsLongitude": None, "RtkStdHgt": None, "NewDjiField": "abc"}, 6)
    out = site.run("inspect-photos")
    rows = {r["image"]: r for r in csv_rows(out / "photos_meta.csv")}
    assert len(rows) == 3
    p = rows["가.JPG"]
    assert (p["latitude"], p["longitude"], p["AbsoluteAltitude"]) == ("+38.0", "+129.0", "+100.0")
    assert (p["RtkFlag"], p["RtkStdLat"], p["RtkStdLon"], p["RtkStdHgt"]) == ("50", "0.012", "+0.020", "0.030")
    assert (p["latitude_source"], p["RelativeAltitude"], p["GimbalYawDegree"]) == ("XMP", "+12.30", "-12.3")
    assert (p["GimbalPitchDegree"], p["width"], p["height"], p["orientation"]) == ("-89.75", "128", "96", "1")
    assert (p["ImageSource"], p["SurveyingMode"], p["DewarpFlag"]) == ("WideCamera", "1", "0")
    assert (p["camera_model"], p["capture_time"]) == ("Synthetic camera", "2025:01:02 03:04:05")
    other = rows["다.jpg"]
    assert other["longitude"] == other["RtkStdHgt"] == ""
    assert {"GpsLongitude", "RtkStdHgt"} <= set(other["missing_dji_tags"].split("|"))
    assert other["unknown_dji_tags"] == "NewDjiField"
    stdout = capsys.readouterr().out
    assert "1이 아닌 사진 1장" in stdout and "최소 / 중앙 / 최대" in stdout


def test_m4e_mpo_original_is_read(tmp_path):
    path = tmp_path / "DJI_0001_V.JPG"
    jpeg(path, BASIC, mpo=True)
    with Image.open(path) as image:
        assert image.format == "MPO" and image.n_frames == 2
    row = photo_data(path)
    assert (row["width"], row["height"]) == (128, 96)
    assert (row["latitude"], row["latitude_source"], row["RtkFlag"]) == ("+38.0", "XMP", "50")


def test_exif_gps_and_xmp_priority(site):
    info = Image.Exif()
    rat = TiffImagePlugin.IFDRational
    info[34853] = {1: "S", 2: (rat(35), rat(15), rat(0)), 3: "W", 4: (rat(129), rat(30), rat(0))}
    path = site.photos / "EXIF.JPG"
    jpeg(path, {"GpsLatitude": "+38"}, exif=info)
    p = photo_data(path)
    assert (p["latitude"], p["latitude_source"], p["longitude"], p["longitude_source"]) == ("+38", "XMP", -129.5, "EXIF")
    jpeg(path, exif=info)
    p = photo_data(path)
    assert p["latitude"] == -35.25 and p["latitude_source"] == "EXIF"
    # Bytes outside a JPEG header APP1 are not metadata.
    with path.open("ab") as stream:
        stream.write(b'<rdf drone-dji:GpsLatitude="44" />')
    assert photo_data(path)["GpsLatitude"] is None


def test_bad_jpeg_leaves_diagnostics(site):
    (site.photos / "손상.JPG").write_bytes(b"not a jpeg")
    out = site.run("inspect-photos", ok=False)
    assert len(csv_rows(out / "photos_meta.csv")) == 4
    assert "photo_read" in (out / "diagnostics.csv").read_text(encoding="utf-8")
    assert "손상.JPG" in (out / "run_log.txt").read_text(encoding="utf-8")


def test_contradictory_packets_and_extended_xmp(site):
    path = site.photos / "가.JPG"
    old = path.read_bytes()
    a = old.index(b"http://ns.adobe.com/xap/")
    end = 4 + struct.unpack(">H", old[4:6])[0]
    packet = old[a:end].replace(b'RtkFlag="50"', b'RtkFlag="32"')
    for extra, msg in ((packet, "충돌"), (b"http://ns.adobe.com/xmp/extension/\0test", "확장")):
        path.write_bytes(old[:2] + b"\xff\xe1" + struct.pack(">H", len(extra) + 2) + extra + old[2:])
        out = site.run("inspect-photos", ok=False)
        assert msg in (out / "diagnostics.csv").read_text(encoding="utf-8")
