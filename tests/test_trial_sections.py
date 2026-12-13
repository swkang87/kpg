"""50-3B, 50-5A, 49-1C. 구판 합성 수량과 새 경고를 함께 확인한다."""
from copy import deepcopy
from pathlib import Path
import shutil
from subprocess import check_output

import ezdxf
from openpyxl import load_workbook
import pytest

from designcore.site import calculate
from kpg import design_ledger, design_sheets, road_sheets, trial_sections
from kpg.design_document import Document
from kpg.terrain_link import UNVERIFIED
from kpg.trial_release import warning_text

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).parents[1]/"examples/design"


def test_touching_and_spatial_comparison():
    blocks = [dict(id=k, elevation_m=e, boundary=[[i, 0], [i+10, 0], [i+10, 4], [i, 4]])
              for k, i, e in [("A", 0, 29), ("B", 10, 30.5)]]
    lines = [dict(station_m=s, e_m=s, n_m=2, right_e=0, right_n=-1, ground=[[-5, 30], [5, 30]])
             for s in [0, 10, 20]]
    data = calculate(blocks, lines)
    assert (data["cut_m3"], data["fill_m3"]) == (40, 20)
    assert [r["length_m"] for r in data["rows"]] == [None, 10, None, 10]
    data["input"] = dict(horizontal_crs="합성", vertical_datum="가정", length_unit="m")
    fields = ("station_m", "face", "e_m", "n_m", "right_e", "right_n", "ground", "design")
    refs = [dict(line=r["block_id"], **{k: deepcopy(r[k]) for k in fields}) for r in data["rows"]]
    ref = dict(**data["input"], sections=refs)
    lim = dict(endpoint_m=.001, direction_deg=.001, height_m=.01, step_m=.01, area_m2=.01)
    assert not any(r["holds"] for r in trial_sections.compare(data, ref, lim))
    refs[1]["e_m"] += 5
    refs[2]["right_n"] = 1
    refs[3]["ground"] = [[-2, 30], [0, 30], [0, 30.2], [2, 30.2]]
    a, b, c, d = trial_sections.compare(data, ref, lim)
    assert not a["holds"] and b["left_distance_m"] == b["right_distance_m"] == 5
    assert c["direction_deg"] == 180 and c["holds"]
    assert d["ground"]["delta_step_m"] == pytest.approx(-.2) and d["holds"]
    with pytest.raises(ValueError, match="좌표계"):
        trial_sections.compare(data, dict(ref, horizontal_crs="다른 좌표계"), lim)


@pytest.mark.parametrize("name,draw,count,totals", [
    ("road", road_sheets, 10, (169.4218123883571, 165.45618738835728)),
    ("site", design_sheets, 4, (657.0417281669131, 836.3020742186678)),
])
def test_legacy_drafts_and_quantities(tmp_path, name, draw, count, totals):
    p = EXAMPLE/(name+".json")
    preview = Document(p).baseline
    assert preview["terrain_review"]["status"] == UNVERIFIED
    assert (preview["cut_m3"], preview["fill_m3"]) == pytest.approx(totals, abs=1e-6)
    ledger, report = design_ledger.run(p, tmp_path)
    assert UNVERIFIED in report["project"]["source_issues"]
    drawing, manifest = draw.run(p, tmp_path)
    assert manifest["terrain_review"]["status"] == UNVERIFIED
    files = [p for folder in (ledger, drawing) for p in folder.rglob("*") if p.suffix in (".dxf", ".pdf", ".xlsx")]
    assert len(files) == count
    for file in files:
        if file.suffix == ".xlsx":
            book = load_workbook(file, read_only=True)
            try:
                text = "".join(str(v) for sheet in book for row in sheet.values for v in row if v)
            finally:
                book.close()
        elif file.suffix == ".dxf":
            doc = ezdxf.readfile(file)
            text = "".join(e.plain_text() for e in doc.entitydb.values()
                           if e.is_alive and e.dxftype() in ("TEXT", "MTEXT", "ATTRIB", "ATTDEF"))
        elif shutil.which("pdftotext"):
            text = check_output(["pdftotext", "-enc", "UTF-8", str(file), "-"]).decode("utf-8")
        else:
            from pypdf import PdfReader
            text = "".join(page.extract_text() for page in PdfReader(file).pages)
        assert warning_text(text, pdf=file.suffix == ".pdf"), file.name


def test_pdf_warning_glyph_spaces():
    assert warning_text("원본\x01유효면\x01미확인", pdf=True)
    assert not warning_text("원본\x01유효면\x01확인", pdf=True)
    assert not warning_text("원본유효면미\x02확인", pdf=True)
