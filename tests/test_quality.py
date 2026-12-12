"""실측 자료나 ODX 실행 없이 verify-ab → odx-report → 품질보고서 전 과정을 확인한다."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
import json
import os
import re
import shutil
import subprocess
import sys
from threading import Event

from PIL import Image
import pytest

from conftest import csv_rows
from examples.quality_demo import generate
from kpg import quality, quality_pdf
from kpg.config import InputError
from kpg.report import sha256, write_csv
from test_odx_report import ab, edit, odx_outputs, verified  # noqa: F401 (fixtures)


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    return generate(tmp_path_factory.mktemp("demo") / "검수 실습")


@pytest.fixture
def demo(original, tmp_path):
    return shutil.copytree(original, tmp_path / "합성 검수")


@pytest.fixture
def out(tmp_path):
    folder = tmp_path / "결과"
    folder.mkdir()
    return folder


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    widgets = pytest.importorskip("PySide6.QtWidgets")
    return widgets.QApplication.instance() or widgets.QApplication([])


@pytest.fixture
def tables(monkeypatch):
    """PDF를 그릴 필요 없는 수치·입력 검증은 PySide6 없이도 실행한다."""
    monkeypatch.setattr(quality_pdf, "publish", lambda *args: None)


def _pages(folder, expected):
    raw = (folder / "quality.pdf").read_bytes()
    assert raw.startswith(b"%PDF-") and raw.strip().endswith(b"%%EOF")
    assert len(re.findall(rb"/Type\s*/Page\b", raw)) == expected
    with Image.open(folder / "quality.png") as preview:
        assert preview.size == (1191, 1685)
        assert preview.getpixel((50, 1)) == (8, 117, 104)
        assert preview.getpixel((20, 50)) == (255, 255, 255)


def test_cli_without_display_or_existing_application(demo, out):
    pytest.importorskip("PySide6")
    env = {k: v for k, v in os.environ.items() if k not in ("QT_QPA_PLATFORM", "DISPLAY", "WAYLAND_DISPLAY")}
    cmd = [sys.executable, "-m", "kpg", "quality-report", "--source", str(demo/"report"), "--output", str(out)]
    subprocess.run(cmd, env=env, check=True, timeout=60)
    folder, = out.iterdir()
    _pages(folder, 3)
    s = json.loads((folder / "task.json").read_text(encoding="utf-8"))["summary"]
    assert s["status"] == "허용 오차 미지정" and s["vertical"] is s["horizontal"] is None
    assert not s["project_checked"] and not s["alignment"]["missing_images"]
    assert s["alignment"]["missing"] == 1 and s["synthetic"]
    assert not (folder / "quality_reference.csv").exists()
    assert all(row["alignment"] == "개별 미확인" for row in csv_rows(folder / "quality_photos.csv"))


def test_a_pdf_from_worker_and_coordinate_comparison(app, demo, out):
    def original_hashes():
        return {p: sha256(p) for p in demo.rglob("*") if p.is_file()}

    before = original_hashes()
    with ThreadPoolExecutor(1) as executor:
        task = executor.submit(quality.build, demo / "report", out, project=demo / "project",
                               reference=demo / "reference.csv", horizontal=.05, vertical=.08)
        s = task.result(timeout=30)
    assert original_hashes() == before
    assert s["files"]["reference"] == before[demo / "reference.csv"]
    assert s["test"] == "A" and s["paired"] and s["synthetic"]
    assert s["pdf"] == "quality.pdf" and s["preview"] == "quality.png"
    _pages(out, 4)
    assert s["check"]["points"] == 4 and s["gcp"]["points"] == 3
    assert s["check"]["rmse_horizontal_m"] == pytest.approx(.048244067)
    assert s["check"]["rmse_h_m"] == pytest.approx(.06946222)
    assert s["check"]["mean_h_m"] == pytest.approx(.0175)
    assert s["check"]["mean_residual_x_px"] == pytest.approx(.295)
    assert s["status"] == "초과 1점" and s["exceeded"] == 1
    assert s["reference_kind"] == "좌표" and s["reference"]["points"] == 4
    for axis, value in zip("enh", [.012, -.016, .03]):
        assert s["reference"][f"mean_{axis}_m"] == pytest.approx(value, abs=1e-6)
    assert s["alignment"]["missing_images"] == ["합성_05.JPG"]
    assert s["marks"] == s["residuals"] == 28 and s["flagged_marks"] == 1
    assert s["candidates"] == 5
    assert len(list(out.glob("*.csv"))) == 5
    for file in out.glob("*.csv"):
        assert file.read_bytes().startswith(b"\xef\xbb\xbf")
        assert {r["sample"] for r in csv_rows(file)} == {"합성 실습용"}
    comparison = csv_rows(out / "quality_reference.csv")
    assert float(comparison[0]["delta_horizontal_m"]) == pytest.approx(-.03, abs=1e-6)
    assert float(comparison[0]["delta_error_h_m"]) == pytest.approx(.09, abs=1e-6)
    points = {r["point"]: r for r in csv_rows(out / "quality_points.csv")}
    assert not points["CHK-검사01"]["exceeded"]  # 허용값과 같으면 초과로 세지 않는다.
    assert points["CHK-검사03"]["exceeded"] == "수평 / 높이"
    mark, = [r for r in csv_rows(out / "quality_marks.csv") if r["review"]]
    assert mark["point"] == "CHK-검사03" and mark["image"] == "합성_03.JPG"
    assert float(mark["residual_px"]) == pytest.approx(3.996248)
    assert mark["marked_px"] == mark["input_px"]
    photos = csv_rows(out / "quality_photos.csv")
    assert photos[2]["gcp"] == "3" and photos[2]["check"] == "4"
    assert "평균 잔차" in photos[2]["review"] and "insufficient inliers" in photos[4]["evidence"]


def test_invalid_korean_font_stops_pdf_export(app, tmp_path, monkeypatch):
    from kpg.quality_pdf import _korean_family
    monkeypatch.setenv("KPG_FONT_FILE", str(tmp_path / "없는 글꼴.ttf"))
    with pytest.raises(InputError, match="KPG_FONT_FILE"):
        _korean_family()


def test_preview_error_is_not_success(app, demo, out, monkeypatch):
    from PySide6.QtGui import QImage
    monkeypatch.setattr(QImage, "save", lambda *args: False)
    with pytest.raises(InputError, match="미리보기"):
        quality.build(demo / "report", out)


def test_b_original_odx_fixture(verified, out, tables):
    site, a, b, confirmation = verified
    odx_outputs(b, force_gps=True, shift=(.03, -.01, .04))
    source = site.run("odx-report", "--project", b, "--verified", confirmation)
    s = quality.build(source, out, project=b, vertical=.1)
    assert s["test"] == "B" and not s["paired"] and not s["synthetic"]
    assert s["exceeded"] == 1 and s["check"]["mean_h_m"] == -.12
    assert s["alignment"]["evidence"] == "reconstruction.json 없음"
    assert all("사용 관측 3개 미만" in r["review"] for r in csv_rows(out / "quality_points.csv"))


def test_cp949_error_vectors_without_following_paths(demo, out, tables):
    # 폴더를 옮겨도 JSON에 기록된 과거 프로젝트·verify-ab 폴더를 열지 않는다.
    source = demo / "report"
    edit(source / "odx_report.json", lambda d: d.update(project="없는 폴더", verified="없는 기록"))
    ref = demo / "동북상.csv"
    ref.write_text("point,error_e_m,error_n_m,error_h_m\n" +
                   "".join(f"CHK-검사0{i},.03,-.04,-.06\n" for i in range(4, 0, -1)), encoding="cp949")
    s = quality.build(source, out, reference=ref, horizontal=.1)
    assert s["status"] == "지정 항목 이내" and s["reference_kind"] == "오차"
    assert s["reference"]["rmse_horizontal_m"] == pytest.approx(.05)
    assert s["reference"]["mean_h_m"] == -.06
    assert not s["project_checked"]


@pytest.mark.parametrize("edit_report", [
    lambda d: d.update(version=2), lambda d: d.update(verified=None),
    lambda d: d["log"]["options"].update(force_gps=True),
    lambda d: d["log"].update(pc_quality="medium"),
    lambda d: d["log"]["pair"].update(options_differ=["feature_quality"]),
    lambda d: d["results"]["check"].update(rmse_h_m=.002),
    lambda d: d["results"]["check"].update(mean_e_m=float("nan")),
    lambda d: d["points"]["CHK-검사01"].update(role="gcp"),
    lambda d: d["results"]["reconstruction"].update(reconstructed_shots_count=6),
])
def test_unverified_or_inconsistent_result(demo, out, edit_report):
    edit(demo / "report/odx_report.json", edit_report)
    with pytest.raises(InputError):
        quality.build(demo / "report", out)
    assert not list(out.iterdir())


@pytest.mark.parametrize(("file", "key", "value"), [
    ("mark_residuals", "residual_x_px", "-2.3"), ("mark_residuals", "image", "../합성_01.JPG"),
    ("point_errors", "horizontal_m", "0.15"), ("point_errors", "mean_residual_px", "0.002"),
    ("diagnostics", "level", "ERROR"), ("diagnostics", "code", "no_verified"),
])
def test_bad_table(demo, out, file, key, value):
    path = demo / f"report/{file}.csv"
    rows = csv_rows(path)
    rows[0][key] = value
    write_csv(path, tuple(rows[0]), rows)
    with pytest.raises(InputError):
        quality.build(demo / "report", out)


@pytest.mark.parametrize(("key", "value"), [("point", "기준01"), ("point", "CHK-검사02"),
                                            ("crs", "EPSG:5186"), ("height", "nan")])
def test_reject_external_nonmatching_input(demo, out, key, value):
    ref = demo / "reference.csv"
    rows = csv_rows(ref)
    rows[0][key] = value
    write_csv(ref, tuple(rows[0]), rows)
    with pytest.raises(InputError):
        quality.build(demo / "report", out, project=demo / "project", reference=ref)


def test_missing_or_different_project(demo, out):
    source, project = demo / "report", demo / "project"
    with pytest.raises(InputError, match="ODX 프로젝트"):
        quality.build(source, out, reference=demo / "reference.csv")
    with pytest.raises(InputError, match="ODX 프로젝트"):
        quality.build(source, out, project=demo / "project_B")
    edit(project / "opensfm/reconstruction.json", lambda d: d[0]["shots"].pop("합성_01.JPG"))
    with pytest.raises(InputError, match="정렬 사진"):
        quality.build(source, out, project=project)
    gcp = project / "gcp_list.txt"
    gcp.write_text(gcp.read_text(encoding="utf-8").replace("170 200", "171 200"), encoding="utf-8")
    with pytest.raises(InputError, match="마킹"):
        quality.build(source, out, project=project)


def test_no_checkpoint_and_systematic_pixel_bias(ab, out, tables):
    site, _, a, b, _ = ab
    # make-gcp는 검사점 없는 입력 생성을 거부한다. 외부에서 준비한 A/B 입력도 안전하게 읽는다.
    for folder in (a, b):
        path = folder / "gcp_list.txt"
        path.write_text(path.read_text(encoding="utf-8").replace("CHK-검사B", "검사B"), encoding="utf-8")
    confirmation = site.run("verify-ab", "--a", a, "--b", b)
    odx_outputs(a, errors={"검사B": dict(x=.12, y=.02, z=.04)})
    source = site.run("odx-report", "--project", a, "--verified", confirmation)
    s = quality.build(source, out, project=a, horizontal=.01)
    assert s["status"] == "검사점 없음" and s["exceeded"] == 0
    assert s["check"]["rmse_horizontal_m"] is None
    assert any(r["category"] == "잔차 방향" for r in csv_rows(out / "quality_candidates.csv"))


def test_absent_control_statistics_preserve_marking_and_note(verified, out, tables):
    site, a, b, confirmation = verified
    odx_outputs(a)
    edit(a / "opensfm/stats/stats.json", lambda d: d["gcp_errors"].update(
        details=[p for p in d["gcp_errors"]["details"] if p["role"] == "checkpoint"]))
    source = site.run("odx-report", "--project", a, "--verified", confirmation)
    s = quality.build(source, out, project=a)
    assert s["gcp"]["points"] == 1 and s["gcp"]["with_error"] == 0
    assert s["marks"] == 3 and s["residuals"] == 2
    gcp, = [r for r in csv_rows(out / "quality_marks.csv") if r["role"] == "gcp"]
    assert gcp["input_px"] and not gcp["marked_px"] and "통계에 없음" in gcp["review"]


def test_imported_against_statistical_pixels(verified, out, tables):
    site, a, b, confirmation = verified
    odx_outputs(a)
    def change(d):
        control = next(p for p in d["gcp_errors"]["details"] if p["role"] == "gcp")
        control["observations"][0]["annotated"][0] += .5/128
    edit(a / "opensfm/stats/stats.json", change)
    source = site.run("odx-report", "--project", a, "--verified", confirmation)
    quality.build(source, out, project=a)
    review, = [r for r in csv_rows(out / "quality_marks.csv") if r["review"]]
    assert "마킹 좌표 차이" in review["review"]


def test_skip_unrelated_log(demo, out, tables):
    root = demo / "project"
    edit(root / "log.json", lambda log: log["stages"][0]["messages"][-1].update(message="비슷한합성_05.JPG 오류"))
    quality.build(demo / "report", out, project=root)
    assert csv_rows(out / "quality_photos.csv")[-1]["evidence"] == "원인 미기록"


def test_empty_folder_and_cancel(original, out):
    event = Event()
    event.set()
    with pytest.raises(CancelledError):
        quality.build(original / "report", out, cancel=event)
    for value in (0, -1., float("nan"), float("inf"), True):
        with pytest.raises(InputError):
            quality.build(original / "report", out, horizontal=value)
    (out / "quality.pdf").write_bytes(b"existing")
    with pytest.raises(InputError, match="빈 폴더"):
        quality.build(original / "report", out)
    assert (out / "quality.pdf").read_bytes() == b"existing"


def test_input_changed_during_rendering(demo, out, monkeypatch):
    def replace(*args):
        (demo / "report/diagnostics.csv").write_text("changed", encoding="utf-8")
    monkeypatch.setattr(quality_pdf, "publish", replace)
    with pytest.raises(InputError, match="바뀌었습니다"):
        quality.build(demo / "report", out)
