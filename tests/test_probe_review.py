# Review probes: each asserts the CURRENT behaviour (success where a silent error may hide).
# P1, P2는 고쳐서 test_gcp.py, test_geo.py의 "오류로 멈춰야 통과" 검사로 옮겼다.
from PIL import Image, TiffImagePlugin
from conftest import BASIC, csv_rows, jpeg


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
