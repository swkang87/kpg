# Review probes: each asserts the CURRENT behaviour (success where a silent error may hide).
from PIL import Image, TiffImagePlugin
from conftest import BASIC, csv_rows, jpeg


def test_P1_axis_swap_passes_without_controls(site):
    # Busan-like truth: X(N)=293051, Y(E)=206812. Columns swapped by mistake.
    site.cfg.pop("height"); site.cfg.pop("rtk")
    site.cfg["crs"] = {"bounds_check": dict(e_min=100000, e_max=400000, n_min=100000, n_max=700000)}
    site.survey("기준A,GCP,206812.9,293051.1,70", "검사B,검사점,206830,293060,73")
    out = site.run("make-gcp")            # succeeds
    line = (out / "gcp_list.txt").read_text(encoding="utf-8").splitlines()[1]
    print("P1 swapped line:", line)       # photos are at E200000 N600000 -> GCP ~300 km away, unnoticed


def test_P2_mixed_xmp_exif_coordinate_sources_pass(site):
    rat = TiffImagePlugin.IFDRational
    info = Image.Exif()
    info[34853] = {3: "E", 4: (rat(128), rat(30), rat(0))}   # EXIF lon 128.5 (wrong), XMP lon absent
    jpeg(site.photos / "가.JPG", {**BASIC, "GpsLongitude": None}, exif=info)
    out = site.run("make-geo")            # succeeds
    r = csv_rows(out / "geo_detail.csv")[0]
    print("P2", r["latitude_source"], r["longitude_source"], r["easting_m"])


def test_P3_dewarp_and_mixed_camera_pass(site):
    jpeg(site.photos / "가.JPG", {**BASIC, "DewarpFlag": "1", "ImageSource": "ZoomCamera"})
    out = site.run("make-geo")
    assert (out / "geo.txt").exists()
    site.cfg.pop("height"); site.cfg.pop("rtk")
    assert (site.run("make-gcp") / "gcp_list.txt").exists()


def test_P4_inputs_changed_between_A_and_B_each_pass(site):
    cand = site.run("make-geo")
    proc = site.stage(cand)
    a = site.run("make-gcp", "--selection", cand, "--processing-dir", proc)
    site.marks("가.JPG,기준A,70,45,0.3", "가.JPG,검사B,2,2,0.5", "나.jpeg,검사B,60,45,0.6")  # edited between runs
    b = site.run("make-gcp", "--selection", cand, "--processing-dir", proc)
    ga, gb = ((x / "gcp_list.txt").read_text(encoding="utf-8") for x in (a, b))
    print("P4 identical gcp_list:", ga == gb)
    assert ga != gb


def test_P5_marks_and_survey_hash_not_recorded_in_outputs(site):
    site.cfg.pop("height"); site.cfg.pop("rtk")
    out = site.run("make-gcp")
    names = sorted(p.name for p in out.iterdir())
    print("P5 make-gcp outputs:", names)
    assert "selection.json" not in names
