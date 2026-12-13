"""합성 횡단 DXF의 인쇄 좌표, 한글 글꼴, 문자 점검 및 잘못된 발행본 차단."""
from concurrent.futures import ThreadPoolExecutor
import re

import ezdxf
from ezdxf.enums import TextEntityAlignment as Align
from PIL import Image
import pytest

pytest.importorskip("PySide6")
from conftest import csv_rows
from kpg.config import InputError
from kpg.sheet_preview import render
from kpg.sheet_template import dimensions, load

pytestmark = pytest.mark.unit


def _draw(folder, *, paper="A3", pages=1, extra=None):
    cfg = load()
    cfg["paper"] = paper
    cfg["layers"]["ground"]["name"] = "시험 지반"
    w, h = dimensions(cfg)
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    m = doc.modelspace()

    def style(role):
        return {"layer": cfg["layers"][role]["name"]}

    for i in range(pages):
        x = i*(w+30)
        m.add_line((x+30, 40), (x+130, 40), dxfattribs=style("ground"))
        m.add_lwpolyline([(x+25, 20), (x+135, 20), (x+135, 60), (x+25, 60)],
                         close=True, dxfattribs=style(("cut", "fill")[i % 2]))
        for n, align in enumerate((Align.MIDDLE_LEFT, Align.MIDDLE_CENTER, Align.MIDDLE_RIGHT)):
            m.add_text("단면적 2.5 ㎡", height=4., dxfattribs={**style("text"), "width": .75}).set_placement(
                (x+w/2, h-20-n*10), align=align)
    if extra:
        extra(m, style)
    doc.saveas(folder / "sheets.dxf")
    return dict(issues=[], status="calculated", pages=pages, template=cfg)


@pytest.mark.parametrize("paper,n", [("A3", 2), ("A1", 1)])
def test_dxf_to_print_scale_placement_layering_and_text(tmp_path, paper, n):
    folder = tmp_path / "한글 도면"
    folder.mkdir()
    manifest = _draw(folder, pages=n, paper=paper)
    original = (folder / "sheets.dxf").read_bytes()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(render, folder, manifest).result(timeout=60)
    assert (folder / "sheets.dxf").read_bytes() == original
    assert not manifest["issues"] and manifest["status"] == "calculated"
    records = csv_rows(folder / "print_check.csv")
    assert len(records) == n and all(r["font"] and not r["issue"] for r in records)
    data = (folder / "sheets.pdf").read_bytes()
    assert b"/ToUnicode" in data and not re.search(rb"/Subtype\s*/Image\b", data)
    sizes = re.findall(rb"/MediaBox\s*\[\s*0(?:\.0+)?\s+0(?:\.0+)?\s+([\d.]+)\s+([\d.]+)", data)
    w, h = dimensions(manifest["template"])
    assert len(sizes) == n
    for i, (a, b) in enumerate(sizes):
        assert float(a)*25.4/72 == pytest.approx(w, abs=.18)
        assert float(b)*25.4/72 == pytest.approx(h, abs=.18)
        stem = f"sheet-{i+1:03}"
        assert records[i]["page"] == stem
        with Image.open(folder / (stem + ".png")) as im:
            scale = im.width/w
            assert im.width*25.4/im.info["dpi"][0] == pytest.approx(w, abs=.2)
            assert im.height*25.4/im.info["dpi"][1] == pytest.approx(h, abs=.2)
            # 지반을 덮는 폐합 영역은 지반 아래에 색칠하고 두 번째 장에서는 도면 간격까지 뺀다.
            assert im.getpixel((round(50*scale), im.height-round(30*scale))) == (
                (250, 227, 206) if i == 0 else (219, 238, 250))
            y = im.height-round(40*scale)
            xs = [x for x in range(im.width) if im.getpixel((x, y))[0] < 70]
            assert (max(xs)-min(xs))/scale == pytest.approx(100, abs=.6)
            # 왼쪽, 가운데, 오른쪽 기준점과 압축 폭을 재개방한 DXF에서 가져온다.
            for line in range(3):
                crop = im.crop((0, round((15+10*line)*scale), im.width, round((25+10*line)*scale)))
                ink = crop.convert("L").point(lambda p: 0 if p >= 250 else 255).getbbox()
                assert ink
                anchor = (ink[0], (ink[0]+ink[2])/2, ink[2])[line]
                assert anchor == pytest.approx(im.width/2, abs=3)
    with pytest.raises(InputError, match="덮어"):
        render(folder, manifest)
    assert (folder / "sheets.pdf").read_bytes() == data


def test_warnings_do_not_modify_print_pdf_or_original_preview(tmp_path):
    def overlaps(m, style):
        for text in ("치수", "=철거"):
            m.add_text(text, height=1.8, dxfattribs=style("text")).set_placement(
                (60, 40), align=Align.MIDDLE_CENTER)

    manifest = _draw(tmp_path, extra=overlaps)
    render(tmp_path, manifest)
    rows = csv_rows(tmp_path / "print_check.csv")
    assert {row["issue"] for row in rows} == {"문자와 선 겹침", "문자 겹침"}
    assert any(row["text"] == "'=철거" for row in rows)
    assert manifest["status"] == "review" and "print_check.csv" in manifest["issues"][0]
    assert (tmp_path / "check_sheet-001.png").read_bytes() != (tmp_path / "sheet-001.png").read_bytes()


@pytest.mark.parametrize("case", ["order", "lost", "arc", "clip", "truncated"])
def test_bad_last_page_cannot_publish_partial_previews(tmp_path, case):
    def edit(m, style):
        if case == "order":
            m.add_line((20, 40), (120, 40), dxfattribs=style("axis"))
        elif case == "arc":
            m.add_lwpolyline([(470, 2, .5), (510, 2, 0)], format="xyb", dxfattribs=style("ground"))
        elif case == "clip":
            m.add_line((480, 45), (900, 45), dxfattribs=style("ground"))

    manifest = _draw(tmp_path, pages=2, extra=edit)
    if case == "lost":
        manifest["pages"] += 1
    elif case == "truncated":
        with (tmp_path / "sheets.dxf").open("ab") as f:
            f.write(b"broken")
    with pytest.raises(InputError):
        render(tmp_path, manifest)
    assert [p.name for p in tmp_path.iterdir()] == ["sheets.dxf"]
