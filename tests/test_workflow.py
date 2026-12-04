import hashlib
import os
import shutil
from pathlib import Path
import subprocess
import sys

import pytest

from conftest import BASIC, csv_rows, jpeg
from kpg.__main__ import main


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_common_selection_and_read_only_hashes(site):
    cfg = site.save()
    source_files = [p for p in site.base.rglob("*") if p.is_file()]
    before = {p: digest(p) for p in source_files}
    site.run("inspect-photos")
    candidate = site.run("make-geo")
    processing = site.stage(candidate)
    args = ["--selection", candidate, "--processing-dir", processing]
    geo = site.run("make-geo", *args)
    gcp = site.run("make-gcp", *args, "--preview")
    assert (candidate / "geo.txt").read_bytes() == (geo / "geo.txt").read_bytes()
    assert (geo / "selected_photos.txt").read_bytes() == (candidate / "selected_photos.txt").read_bytes()
    selected = set((geo / "selected_photos.txt").read_text(encoding="utf-8").splitlines())
    gcp_names = {l.split()[5] for l in (gcp / "gcp_list.txt").read_text(encoding="utf-8").splitlines()[1:]}
    assert gcp_names == selected == {p.name for p in processing.iterdir()}
    excluded = [r for r in csv_rows(gcp / "gcp_check.csv") if r["level"] == "EXCLUDED"]
    assert len(excluded) == 1 and excluded[0]["image"] == "다.jpg" and "34" in excluded[0]["message"]
    assert csv_rows(gcp / "point_name_map.csv")[1]["marked_images"] == "2"
    # ODX가 읽는 파일에는 BOM이 없고, Excel로 여는 CSV에는 BOM이 있다(없으면 Excel에서 한글이 깨진다).
    bom = b"\xef\xbb\xbf"
    assert not any(p.read_bytes().startswith(bom) for p in (geo / "geo.txt", gcp / "gcp_list.txt", geo / "selected_photos.txt"))
    assert all(p.read_bytes().startswith(bom) for p in (gcp / "gcp_check.csv", gcp / "point_name_map.csv", geo / "geo_detail.csv"))
    assert all(digest(p) == initial for p, initial in before.items())
    # Re-read by the package's real CLI in a fresh process for each command.
    # 한국어 Windows에서 출력을 파일로 넘길 때처럼 CP949로 쓰게 한다. 안내문은 CP949 글자만으로 되어 있어야 한다.
    for cmd in ("inspect-photos", "make-geo", "make-gcp"):
        result = subprocess.run([sys.executable, "-m", "kpg", cmd, "--config", str(cfg)],
                                cwd=Path(__file__).resolve().parents[1], capture_output=True,
                                env={**os.environ, "PYTHONIOENCODING": "cp949"})
        assert result.returncode == 0, result.stderr
        printed = result.stdout.decode("cp949")
        assert "성공: " in printed and "\\u" not in printed and "\\x" not in printed
    # CP949에 없는 글자가 섞여도 출력에서 죽지 않고 \uXXXX로 바꿔 쓴다.
    result = subprocess.run([sys.executable, "-m", "kpg", "make-geo", "--config", str(site.base / "없는—설정.yaml")],
                            cwd=Path(__file__).resolve().parents[1], capture_output=True,
                            env={**os.environ, "PYTHONIOENCODING": "cp949"})
    assert result.returncode == 2 and "\\u2014" in result.stderr.decode("cp949") and b"Traceback" not in result.stderr


@pytest.mark.parametrize("fault", ["missing", "extra", "extra_tif", "case", "different_bytes", "original_changed",
                                   "list_edited", "geo_edited", "last_gcp", "last_check", "single_check"])
def test_actual_directory_and_exclusion_fail_closed(site, fault):
    if fault == "last_gcp":
        site.marks("다.jpg,기준A,3,3,1", "가.JPG,검사B,3,3,1", "나.jpeg,검사B,3,3,1")
    if fault == "last_check":
        site.marks("가.JPG,기준A,3,3,1", "다.jpg,검사B,3,3,1")
    if fault == "single_check":
        site.marks("가.JPG,기준A,3,3,1", "다.jpg,검사B,3,3,1", "나.jpeg,검사B,3,3,1")
    candidate = site.run("make-geo")
    processing = site.stage(candidate)
    if fault == "missing":
        (processing / "가.JPG").unlink()
    elif fault == "extra":
        shutil.copyfile(site.photos / "다.jpg", processing / "다.jpg")
    elif fault == "extra_tif":
        (processing / "추가.tif").touch()
    elif fault == "case":
        (processing / "가.JPG").rename(processing / "임시")
        (processing / "임시").rename(processing / "가.jpg")
    elif fault == "different_bytes":
        (processing / "나.jpeg").write_bytes(b"a different file")
    elif fault == "original_changed":
        jpeg(site.photos / "가.JPG", {**BASIC, "RelativeAltitude": "13"})
    elif fault == "list_edited":
        (candidate / "selected_photos.txt").write_text("가.JPG\n", encoding="utf-8")
    elif fault == "geo_edited":
        with (candidate / "geo.txt").open("a", encoding="utf-8") as stream:
            stream.write("다.jpg 1 2 3 nan nan nan 1 1\n")
    for cmd in ("make-gcp", "make-geo"):
        if cmd == "make-geo" and fault in ("last_gcp", "last_check", "single_check"):
            continue
        out = site.run(cmd, "--selection", candidate, "--processing-dir", processing, ok=False)
        assert not (out / ("gcp_list.txt" if cmd == "make-gcp" else "geo.txt")).exists()
        assert (out / "run_log.txt").stat().st_size > 0
        if fault in ("last_gcp", "last_check", "single_check"):
            code = {"last_gcp": "missing_gcp", "last_check": "missing_check", "single_check": "no_multiview_check"}[fault]
            assert code in (out / "gcp_check.csv").read_text(encoding="utf-8")


def test_geo_recomputes_current_policy_and_height(site):
    candidate = site.run("make-geo")
    args = ["--selection", candidate, "--processing-dir", site.stage(candidate)]
    site.cfg["rtk"]["non_fixed_policy"] = "downweight"
    assert "현재 RTK 선정" in (site.run("make-geo", *args, ok=False) / "run_log.txt").read_text(encoding="utf-8")
    site.cfg["rtk"]["non_fixed_policy"] = "exclude"
    site.cfg["height"].update(mode="constant_n", constant_n_m=26)
    out = site.run("make-geo", *args, ok=False)
    assert not (out / "geo.txt").exists()
    site.cfg["survey"]["vertical_reference"] = "다른 수준점"
    out = site.run("make-gcp", *args, ok=False)
    assert "수직 기준" in (out / "gcp_check.csv").read_text(encoding="utf-8")


@pytest.mark.parametrize("out_dir", ["원본 사진", "원본 사진/생성", ".", "측량.csv"])
def test_refuses_output_overlap_before_writing(site, out_dir):
    site.cfg["project"]["output_dir"] = out_dir
    cfg = site.save()
    old = {p: digest(p) for p in site.base.rglob("*") if p.is_file()}
    assert main(["make-gcp", "--config", str(cfg)]) == 2
    assert {p: digest(p) for p in site.base.rglob("*") if p.is_file()} == old
    assert not (site.photos / "생성").exists()


def test_command_specific_requirements_and_error_tables(site):
    site.cfg.pop("height")
    site.cfg.pop("rtk")
    standalone = site.run("make-gcp")
    out = site.run("make-gcp", "--selection", standalone, ok=False)
    assert "함께" in (out / "gcp_check.csv").read_text(encoding="utf-8")
    site.cfg.pop("marks")
    out = site.run("make-gcp", ok=False)
    assert (out / "gcp_check.csv").is_file()
    (site.base / "측량.csv").unlink()
    site.cfg["survey"] = "다른 명령용 미완성 설정"
    site.run("inspect-photos")


def test_windows_junk_in_processing_dir_is_explained(site):
    candidate = site.run("make-geo")
    processing = site.stage(candidate)
    (processing / "Thumbs.db").write_bytes(b"x")
    for cmd in ("make-geo", "make-gcp"):
        out = site.run(cmd, "--selection", candidate, "--processing-dir", processing, ok=False)
        text = (out / ("gcp_check.csv" if cmd == "make-gcp" else "diagnostics.csv")).read_text(encoding="utf-8")
        assert "Thumbs.db" in text and "탐색기" in text
