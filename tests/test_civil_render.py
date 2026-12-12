"""합성 검토 도면의 종이 치수, 축척, 한글, 검토표와 작업 스레드 안전성."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
import re
from threading import Event

from PIL import Image
import pytest

pytest.importorskip("PySide6")
from conftest import csv_rows
from kpg.civil_render import render
from kpg.civil_sheets_layout import Page
from kpg.config import InputError


def page(name="plan_001", w=420., h=297.):
    sheet = Page(name, w, h)
    sheet.box(10, 10, w-10, h-10, "FRAME")
    sheet.text(w/2, h/2, "종단면도  검토용", layer="TITLE", h=5.)
    # 아래쪽 왼쪽에 길이 100 mm인 기준선. 방향·색상·축척을 확인한다.
    sheet.line("AXIS", (20., 20.), (120., 20.))
    sheet.line("DESIGN", (20., 30.), (120., 30.))
    sheet.line("GROUND", (20., 40.), (120., 40.))
    sheet.line("GRID", (20., 50.), (120., 50.))
    return sheet


def test_mixed_paper_sizes_actual_scale_font_and_non_gui_worker(tmp_path):
    dest = tmp_path / "한글 도면 인쇄"
    dest.mkdir()
    pages = [page(), page("profile_001", 841, 594), page("sections_001", 594, 420)]
    pages[0].text(70, 60, "지반고  123.45 m", layer="LEVEL")
    with ThreadPoolExecutor(max_workers=1) as pool:
        summary = pool.submit(render, pages, dest).result(timeout=60)
    assert summary["pdf"] == "civil_sheets.pdf" and summary["preview"] == "plan_001.png"
    assert summary["print_warnings"] == 0
    checks = csv_rows(dest / summary["print_check"])
    assert [r["paper"] for r in checks] == ["A3", "A1", "A2"]
    assert all(not r["issue"] and r["font"] for r in checks)
    assert not list(dest.glob("check_*.png"))
    pdf = (dest / summary["pdf"]).read_bytes()
    assert pdf.startswith(b"%PDF") and pdf.rstrip().endswith(b"%%EOF")
    sizes = re.findall(rb"/MediaBox\s*\[\s*0(?:\.0+)?\s+0(?:\.0+)?\s+([\d.]+)\s+([\d.]+)", pdf)
    assert len(sizes) == 3
    # 용지 단위는 1/72 inch로 정수 포인트 반올림을 허용한다.
    for size, sheet, row in zip(sizes, pages, checks):
        assert float(size[0])*25.4/72 == pytest.approx(sheet.width, abs=.18)
        assert float(size[1])*25.4/72 == pytest.approx(sheet.height, abs=.18)
        with Image.open(dest / (sheet.name+".png")) as image:
            assert image.width == int(row["png_width_px"]) and image.height == int(row["png_height_px"])
            assert 3000 <= image.width <= 4800
            assert image.width/image.height == pytest.approx(sheet.width/sheet.height, abs=.001)
            assert image.width*25.4/image.info["dpi"][0] == pytest.approx(sheet.width, abs=.2)
    # 페이지의 전체 스크린샷 한 장으로 대체되지 않았는지 확인한다.
    assert b"/ToUnicode" in pdf and not re.search(rb"/Subtype\s*/Image\b", pdf)
    with Image.open(dest / summary["preview"]) as image:
        assert image.size == (3360, 2376)
        white = (255, 255, 255)
        assert image.getpixel((50*8, 20*8)) == white
        pixels = image.load()
        assert pixels[50*8, (297-20)*8] == (23, 70, 120)
        assert pixels[50*8, (297-30)*8] == (192, 57, 41)
        assert pixels[50*8, (297-40)*8] == (8, 119, 76)
        stripe = [x for x in range(15*8, 130*8) if pixels[x, (297-20)*8] != white]
        assert (max(stripe)-min(stripe))/8 == pytest.approx(100, abs=.5)
        def width(y):
            return sum(pixels[50*8, (297-y)*8+j] != white for j in range(-6, 7))
        assert width(20) > width(50) >= 1
        center = image.crop((1480, 1140, 1880, 1236)).convert("L")
        bbox = center.point(lambda p: 0 if p >= 250 else 255).getbbox()
        assert bbox and (bbox[0] + bbox[2])/2 == pytest.approx(200, abs=2)
        assert (bbox[1] + bbox[3])/2 == pytest.approx(48, abs=2)
        assert bbox[3] - bbox[1] == pytest.approx(40, abs=3)


def test_print_review_flags_positions_without_hiding_content(tmp_path):
    p = page()
    p.line("LEVEL", *((30+i, 92) for i in range(257)))
    p.text(158.5, 92, "경계")
    p.text(70, 20, "=모의측점", h=1.6)
    p.text(210, 148.5, "겹친 문자", h=2.5)
    p.line("FRAME", (1, 60), (2, 80))
    result = render([p], tmp_path)
    rows = csv_rows(tmp_path / "print_check.csv")
    assert len(rows) == result["print_warnings"] == 5
    assert {r["other"] for r in rows if r["issue"] == "문자와 선 겹침"} == {"AXIS", "LEVEL"}
    issues = {r["issue"]: r for r in rows}
    assert issues["문자 겹침"]["other"] == "TITLE / 종단면도  검토용"
    assert issues["작은 문자"]["text"] == "'=모의측점"
    assert float(next(r for r in rows if r["other"] == "AXIS")["x_mm"]) == 70.
    assert "최소 여백 3 mm 미만" in issues
    assert {r["check_image"] for r in rows} == {"check_plan_001.png"}
    # 실제 인쇄 파일에서는 주의 위치 주변 도곽과 선이 계속 보여야 한다.
    with Image.open(tmp_path / result["preview"]) as image:
        assert image.getpixel((60*8, (297-20)*8)) == (23, 70, 120)
        with Image.open(tmp_path / rows[0]["check_image"]) as marked:
            from PIL import ImageChops
            assert marked.size == image.size
            diff = ImageChops.difference(marked, image)
            assert diff.crop((470, 2120, 650, 2300)).getbbox()
            assert not diff.crop((50, 100, 120, 180)).getbbox()


@pytest.mark.parametrize("case,reason", [
    ("bad_font", "글꼴"), ("clip_text", "문자가 용지"), ("clip_line", "선이 용지"),
    ("bad_number", "좌표"), ("name", "파일 이름"), ("duplicate", "중복"), ("paper", "가로형"),
    ("control", "문자"), ("bad_layer", "레이어"), ("empty", "인쇄할 도면")])
def test_invalid_late_page_keeps_folder_clean(tmp_path, case, reason, monkeypatch):
    first = page()
    p = page("sections_002")
    if case == "bad_font":
        monkeypatch.setenv("KPG_FONT_FILE", str(tmp_path / "없는글꼴.ttf"))
    elif case == "clip_text":
        p.text(419, 50, "글자 잘림", h=5.)
    elif case == "clip_line":
        p.line("FRAME", (1, 50), (419.9, 50))  # 끝점은 안쪽, 굵기까지 포함하면 벗어남
    elif case == "bad_number":
        p.line("FRAME", (45, 50), (float("nan"), 50))
    elif case == "name":
        p.name = "../탈출"
    elif case == "duplicate":
        p.name = first.name
    elif case == "paper":
        p.width = 421
    elif case == "control":
        p.text(210, 80, "표고\n글자")
    elif case == "bad_layer":
        p.line("UNKNOWN", (10, 20), (30, 20))
    with pytest.raises(InputError, match=reason):
        render([first, p] if case != "empty" else [], tmp_path)
    assert not list(tmp_path.iterdir())


def test_cancel_and_existing_file_protection(tmp_path):
    cancel = Event()
    cancel.set()
    with pytest.raises(CancelledError):
        render([page()], tmp_path, cancel)
    existing = tmp_path / "plan_001.png"
    existing.write_bytes(b"keep")
    with pytest.raises(InputError, match="덮어"):
        render([page()], tmp_path)
    assert existing.read_bytes() == b"keep" and list(tmp_path.iterdir()) == [existing]


def test_cancel_active_worker_cleans_temporary_bundle(tmp_path):
    class AfterLaunch:
        calls = 0

        def is_set(self):
            self.calls += 1
            return self.calls >= 3

    with pytest.raises(CancelledError):
        render([page()], tmp_path, AfterLaunch())
    assert not list(tmp_path.iterdir())
