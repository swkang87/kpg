# P4·P5: make-gcp 입력 기록(gcp_manifest.json)과 A/B 프로젝트 대조(verify-ab)
import json
import shutil

import pytest

from conftest import csv_rows
from test_workflow import digest


def build(site, cand, side):
    """선정 사진을 새 프로젝트에 복사하고, 그 폴더로 make-geo·make-gcp를 실행해 입력을 넣는다."""
    project = site.base / "ODX 비교" / side
    images = project / "images"
    images.mkdir(parents=True)
    for name in (cand / "selected_photos.txt").read_text(encoding="utf-8").splitlines():
        shutil.copyfile(site.photos / name, images / name)
    args = ["--selection", cand, "--processing-dir", images]
    geo = site.run("make-geo", *args)
    gcp = site.run("make-gcp", *args)
    shutil.copyfile(geo / "geo.txt", project / "geo.txt")
    shutil.copyfile(gcp / "gcp_list.txt", project / "gcp_list.txt")
    return project, gcp


@pytest.fixture
def ab(site):
    cand = site.run("make-geo")
    a, gcp_a = build(site, cand, "시험A")
    b, gcp_b = build(site, cand, "시험B")
    return site, cand, a, b, gcp_a


def test_gcp_manifest_records_inputs(ab):
    site, cand, a, b, gcp = ab
    m = json.loads((gcp / "gcp_manifest.json").read_text(encoding="utf-8"))
    assert m["outputs"]["gcp_list.txt"] == digest(gcp / "gcp_list.txt")
    assert m["marks"]["sha256"] == digest(site.base / "마킹.txt")
    assert m["survey"]["sha256"] == digest(site.base / "측량.csv")
    assert m["config"]["sha256"] == digest(site.config)
    assert m["selection"]["geo.txt"] == digest(cand / "geo.txt")
    assert m["images"] == {p.name: digest(p) for p in (a / "images").iterdir()}
    assert m["pixel_offset"] == ["0.0", "0.0"]


def test_verify_ab_success(ab):
    site, cand, a, b, gcp = ab
    out = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp)
    m = json.loads((out / "ab_manifest.json").read_text(encoding="utf-8"))
    assert m["files"]["geo.txt"] == digest(a / "geo.txt") == digest(b / "geo.txt")
    assert m["counts"] == dict(photos=2, observations=3, gcp=1, check=1)
    # 출처 대조 없이도 실행되지만 경고를 남긴다.
    out = site.run("verify-ab", "--a", a, "--b", b)
    codes = {r["code"] for r in csv_rows(out / "diagnostics.csv") if r["level"] == "WARNING"}
    assert codes == {"no_selection", "no_gcp_run"}


@pytest.mark.parametrize(("fault", "codes"), [
    ("thumbs", {"windows_junk"}),
    ("stale", {"stale_project"}),
    ("image_bytes", {"ab_image_bytes"}),
    ("geo", {"ab_geo", "geo_format"}),
    ("missing_gcp", {"input_missing"}),
    ("extra_photo", {"ab_images", "geo_images"}),
])
def test_verify_ab_faults(ab, fault, codes):
    site, cand, a, b, gcp = ab
    if fault == "thumbs":
        (b / "images" / "Thumbs.db").write_bytes(b"x")
    elif fault == "stale":
        (a / "opensfm").mkdir()
    elif fault == "image_bytes":
        (b / "images" / "나.jpeg").write_bytes(b"other")
    elif fault == "geo":
        with (b / "geo.txt").open("a", encoding="utf-8") as stream:
            stream.write("\n")
    elif fault == "missing_gcp":
        (b / "gcp_list.txt").unlink()
    elif fault == "extra_photo":
        shutil.copyfile(site.photos / "다.jpg", b / "images" / "다.jpg")
    out = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp, ok=False)
    assert {r["code"] for r in csv_rows(out / "diagnostics.csv") if r["level"] == "ERROR"} == codes
    assert not (out / "ab_manifest.json").exists()


def test_marks_edited_between_a_and_b(site):
    # 재현 검사였던 P4: A와 B 사이에 마킹이 바뀌면 두 gcp_list가 달라 대조에서 멈춘다.
    cand = site.run("make-geo")
    a, gcp_a = build(site, cand, "시험A")
    site.marks("가.JPG,기준A,70,45,0.3", "가.JPG,검사B,2,2,0.5", "나.jpeg,검사B,60,45,0.6")
    b, gcp_b = build(site, cand, "시험B")
    out = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp_a, ok=False)
    assert "ab_gcp_list" in {r["code"] for r in csv_rows(out / "diagnostics.csv")}


def test_gcp_run_without_selection_is_rejected(ab):
    site, cand, a, b, gcp = ab
    site.cfg.pop("height"); site.cfg.pop("rtk")
    standalone = site.run("make-gcp")
    out = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", standalone, ok=False)
    codes = {r["code"] for r in csv_rows(out / "diagnostics.csv")}
    assert "gcp_run_selection" in codes


def test_height_precheck(ab):
    # 합성 자료: 사진 Z 70 m(= h 100 - N 30), RelativeAltitude 12.3 m -> 이륙 지점 57.7 m.
    # 측량점 H 71.234, 73 -> 중앙값 72.117, 차이 -14.417 m(기준 15 m 이내)
    site, cand, a, b, gcp = ab
    out = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp)
    m = json.loads((out / "ab_manifest.json").read_text(encoding="utf-8"))
    assert m["height_precheck"]["takeoff_median_m"] == 57.7
    assert m["height_precheck"]["difference_m"] == -14.417
    assert "height_reference" not in (out / "diagnostics.csv").read_text(encoding="utf-8")
    site.cfg["height"]["precheck_warn_m"] = 10
    out = site.run("verify-ab", "--a", a, "--b", b, "--selection", cand, "--gcp-run", gcp)
    rows = [r for r in csv_rows(out / "diagnostics.csv") if r["code"] == "height_reference"]
    assert len(rows) == 1 and "지오이드" in rows[0]["message"]
