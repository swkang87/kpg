"""종횡단 모듈이 만든 합성 DXF로 Qt 없는 PNG 출력을 확인한다."""
from concurrent.futures import CancelledError, ThreadPoolExecutor
from threading import Event

import ezdxf
from PIL import Image, ImageColor
import pytest

from kpg import cad_preview as preview
from kpg.config import Config
from kpg.sections import Probe, Section, Sheet, draw_plan, draw_sections
from kpg.sheets import draw_profile, draw_section_sheets, drawing_style


@pytest.fixture
def drawings(tmp_path):
    folder = tmp_path / "도면 결과"
    folder.mkdir()
    style = drawing_style(Config(folder / "test.yaml", "", "utf-8", {}))
    cases = [Section(f"No.{i}", i * 20, (10, i * 20), (0, 1), 10, 10) for i in range(5)]
    lines = [[(-10, 9, 3), (-1, 10, 3)], [(2, 10, 3), (10, 9, 3)]]
    draw_plan([s.center for s in cases], cases, folder / "section_plan.dxf", .3)
    stations = [(s.station, 10.) for s in cases]
    draw_profile(folder / "profile.dxf", style, 0, 80, 20, stations, [stations])
    draw_section_sheets(folder / "section_sheets.dxf", style,
                        [(s.name, 10, 10, None, lines) for s in cases])
    probes = [Probe("시험", 0, 0, 9.4, offset=o, result={"dh_m": 0.01}) for o in (-5, 5)]
    sheets = [Sheet(s, [("KPG_GROUND", lines)], 8, 11, measured=probes) for s in cases]
    draw_sections(sheets, {}, folder / "sections.dxf", False)
    (folder / "section_summary.csv").write_text("filled_bins,total_bins\n8,10\n", encoding="utf-8-sig")
    (folder / "profile.csv").write_text("station,elevation_m\nA,\nB,10\n", encoding="utf-8-sig")
    return folder


def has_ink(image, color):
    # 범례와 제목은 빼고 도면 본체에서만 색을 확인한다.
    colors = image.crop((0, 135, image.width, image.height - 75)).getcolors(200_000)
    expected = ImageColor.getrgb(color)
    return any(max(abs(a - b) for a, b in zip(pixel, expected)) < 15 for n, pixel in colors)


def test_dxf_drawings_and_gaps_in_worker(drawings):
    originals = {p: p.read_bytes() for p in drawings.glob("*.dxf")}
    messages = []
    with ThreadPoolExecutor(max_workers=1) as pool:
        names = pool.submit(preview.render, drawings, log=messages.append).result()
    assert names == ["section_plan.png", "profile.png", "section_sheets.png", "sections.png"]
    assert all(path.read_bytes() == before for path, before in originals.items())
    assert (drawings / "cad_preview.txt").read_text(encoding="utf-8").splitlines() == messages
    with Image.open(drawings / names[0]) as image:
        assert image.info["Source"] == "section_plan.dxf"
        assert image.info["Title"].endswith("전체")
        assert has_ink(image, preview.FIELD) and has_ink(image, preview.CENTER)
    with Image.open(drawings / names[1]) as image:
        assert "지반고 결측 1곳" in image.info["Description"]
        assert has_ink(image, preview.INK) and has_ink(image, preview.GROUND)
    with Image.open(drawings / names[2]) as image:
        assert "첫 장" in image.info["Title"] and "EL" in image.info["Description"]
    with Image.open(drawings / names[3]) as image:
        assert "첫 3개" in image.info["Title"] and "실측" in image.info["Title"]
        assert "빈 거리 칸" in image.info["Description"]
        assert has_ink(image, preview.GROUND) and has_ink(image, preview.MEASURED)
    items, _ = preview._read(drawings / "section_plan.dxf", None)
    assert items[-1].text == "No.4"
    items, _ = preview._read(drawings / "sections.dxf", None)
    assert [e.text for e in items if e.text.startswith("No.")] == ["No.0", "No.1", "No.2"]


def test_sheet_overlay_appended_after_all_pages(drawings):
    path = drawings / "section_sheets.dxf"
    doc = ezdxf.readfile(path)
    space = doc.modelspace()
    space.add_lwpolyline([(10, 7), (30, 7)], dxfattribs={"layer": "KPG_MEASURED"})
    for i, layer in enumerate(("KPG_OVER", "KPG_NO_DH", "KPG_MEASURED")):
        space.add_circle((10 + i * 5, 7), .2, dxfattribs={"layer": layer})
        space.add_circle((60 + i * 5, 7), .2, dxfattribs={"layer": layer})
    doc.saveas(path)
    items, part = preview._read(path, None)
    assert part == "첫 장"
    assert [e.points[0][0] for e in items if e.kind == "CIRCLE"] == [10, 15, 20]
    for other in drawings.glob("*.dxf"):
        if other != path:
            other.unlink()
    assert preview.render(drawings) == ["section_sheets.png"]
    with Image.open(drawings / "section_sheets.png") as image:
        for color in preview.SURVEY.values():
            assert has_ink(image, color)


def test_missing_corrupt_or_large_drawing_does_not_block_rest(drawings, monkeypatch):
    (drawings / "section_plan.dxf").unlink()
    (drawings / "profile.dxf").write_bytes(b"truncated")
    monkeypatch.setattr(preview, "MAX_BYTES", (drawings / "sections.dxf").stat().st_size)
    monkeypatch.setattr(preview, "_korean_font", lambda: None)
    assert preview.render(drawings) == ["sections.png"]
    text = (drawings / "cad_preview.txt").read_text(encoding="utf-8")
    assert "section_plan.dxf" in text and "불완전" in text and "한도" in text
    assert "한글 글꼴" in text


def test_cancel_discards_staged_previews(drawings):
    stop = Event()
    with pytest.raises(CancelledError):
        preview.render(drawings, cancel=stop, log=lambda line: stop.set() if ".png" in line else None)
    assert not list(drawings.glob("*.png"))
    assert not (drawings / "cad_preview.txt").exists()
    assert not list(drawings.glob(".cad-preview-*"))


def test_long_profile_is_explicitly_partial(tmp_path):
    style = drawing_style(Config(tmp_path / "test.yaml", "", "utf-8", {}))
    stations = [(0, 4.), (1000, 5.)]
    draw_profile(tmp_path / "profile.dxf", style, 0, 1000, 20, stations, [stations])
    assert preview.render(tmp_path) == ["profile.png"]
    with Image.open(tmp_path / "profile.png") as image:
        assert "시작 구간" in image.info["Title"]
