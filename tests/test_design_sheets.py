"""설계 도면 발행에서 DXF 재검산 및 미산정 구간 보류까지 연결한다."""
import csv
from hashlib import sha256
import json
from pathlib import Path

import ezdxf
import pytest

from kpg import design_sheets as sheets
from kpg.__main__ import main
from kpg.design_document import Document, rows_of
from kpg.sheet_drawing import draw
from kpg.sheet_template import load

pytestmark = pytest.mark.unit
DEMO = Path(__file__).resolve().parents[1] / "examples" / "design"


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture(scope="module")
def original(tmp_path_factory):
    pytest.importorskip("PySide6")
    return sheets.run(DEMO/"trial_road.json", tmp_path_factory.mktemp("도로 발행"))


def test_reopen_road_drawing(original, tmp_path):
    folder, data = original
    assert data["status"] == "calculated" and data["pages"] == 2
    assert len(data["sections"]) == 11
    assert (folder/"sheets.pdf").read_bytes().startswith(b"%PDF")
    assert (folder/"sheet-002.png").is_file()
    assert json.loads((folder/"template.json").read_bytes()) == load()
    assert (folder/"sheets.sha256").read_text().strip() == sha256((folder/"sheets.json").read_bytes()).hexdigest()
    _, report = sheets.check(folder/"sheets.json", folder/"sheets.dxf", tmp_path)
    assert not report["issues"] and all(r["status"] == "same" for r in report["rows"])
    assert sum(r["fill_m3"] or 0 for r in report["rows"]) == pytest.approx(247.5)
    assert sum(r["cut_m3"] or 0 for r in report["rows"]) == pytest.approx(199)


def test_edited_design_copy_changes_both_intervals(original, tmp_path):
    folder, data = original
    src = folder / "sheets.dxf"
    doc = ezdxf.readfile(src)
    line = doc.entitydb[data["sections"][5]["entities"]["design"][0]]
    with line.points("xy") as pts:
        x, y = pts[len(pts)//2]
        pts[len(pts)//2] = (x, y+1)
    changed = tmp_path / "수정한 횡단.dxf"
    doc.saveas(changed)
    before = changed.read_bytes()
    status = main(["design-sheet-check", "--manifest", str(folder/"sheets.json"), "--drawing", str(changed),
                   "--output", str(tmp_path)])
    assert status == 3
    result = next(tmp_path.glob("design-sheet-check-*"))
    report = json.loads((result/"comparison.json").read_bytes())
    rows = report["rows"]
    assert [r["station_m"] for r in rows if r["status"] == "changed"] == [50]
    assert [r["station_m"] for r in rows if r["interval_status"] == "changed"] == [50, 60]
    assert rows[5]["boundary_fill_m2"] == pytest.approx(.4)
    assert rows[5]["fill_m2"] == pytest.approx(.8)
    assert rows[6]["delta_fill_m3"] == pytest.approx(2)
    assert rows[5]["delta_fill_m3"] == pytest.approx(2)
    with (result/"comparison.csv").open(encoding="utf-8-sig") as stream:
        record = list(csv.DictReader(stream))[6]
        assert record["단면 판정"] == "일치" and record["구간 판정"] == "변경"
    assert sha256(src.read_bytes()).hexdigest() == data["drawing_sha256"]
    assert changed.read_bytes() == before


def test_damaged_manifest_or_invalid_template_cannot_publish(original, tmp_path):
    folder, data = original
    bad = _save(tmp_path/"sheets.json", data | {"pages": -1})
    stamp = tmp_path/"sheets.sha256"
    stamp.write_bytes((folder/"sheets.sha256").read_bytes())
    with pytest.raises(ValueError, match="지문"):
        sheets.check(bad, folder/"sheets.dxf", tmp_path)
    stamp.write_text(sha256(bad.read_bytes()).hexdigest(), encoding="ascii")
    with pytest.raises(ValueError, match="형식"):
        sheets.check(bad, folder/"sheets.dxf", tmp_path)
    invalid = _save(tmp_path/"출력 서식.json", load() | {"scale_x": 1})
    with pytest.raises(ValueError, match="도곽"):
        sheets.run(DEMO/"trial_road.json", tmp_path, invalid)
    assert not list(tmp_path.glob("design-*"))


@pytest.mark.parametrize("name", ["site", "trial_site", "road_edit"])
def test_preserve_all_crossings_and_section_faces_for_unequal_scales(tmp_path, name):
    source = Document(DEMO/(name+".json"))
    rows = rows_of(source.baseline)
    data = dict(name="면적 대조", revision="R1", kind="site" if source.site else "road",
                id="1"*32, template=load() | {"paper": "A1", "scale_x": 200}, issues=[])
    dxf = tmp_path/"원본.dxf"
    draw(dxf, rows, data)
    sheets._verify_roundtrip(data, dxf)
    assert all(s["face"] == row["face"] for s, row in zip(data["sections"], rows, strict=True))
    if name == "road_edit":
        a, b = [s for s in data["sections"] if s["station_m"] == 120]
        assert (a["face"], b["face"]) == ("before", "after")
        assert b["length_m"] == b["cut_m3"] == b["fill_m3"] == 0
        assert a["removal_m2"] > 0 and "stripped" in a["entities"]
        crossing = next(s for s in data["sections"] if 44 < s["station_m"] < 45)
        assert crossing["label"] == "STA 44.477" and crossing["station_m"] != 44.477


def test_saved_site_uses_edited_revision_and_preserves_history(tmp_path):
    pytest.importorskip("PySide6")
    from copy import deepcopy
    doc = Document(DEMO/"trial_site.json")
    edit = deepcopy(doc.initial)
    edit.project["blocks"][0]["elevation_m"] = 29.5
    folder, changes = doc.save(edit, tmp_path, note="블록 계획고 변경")
    history = folder / "history.json"
    original = history.read_bytes()
    cfg = load() | {"paper": "A1", "scale_x": 200, "prefix": "공구"}
    cfg["layers"]["ground"]["name"] = "기존지반"
    template = _save(tmp_path/"서식.json", cfg)
    assert main(["design-sheets", "--project", str(history), "--output", str(tmp_path),
                 "--template", str(template)]) == 0
    result = next(tmp_path.glob("design-sheets-*"))
    data = json.loads((result/"sheets.json").read_bytes())
    assert data["template"] == cfg and data["revision"] == changes["revision"]
    assert data["cut_m3"] == pytest.approx(422.5)
    assert history.read_bytes() == original
    _, checked = sheets.check(result/"sheets.json", result/"sheets.dxf", tmp_path)
    assert checked["status"] == "calculated"
    assert sum(r["cut_m3"] or 0 for r in checked["rows"]) == pytest.approx(422.5)


def test_partial_sections_are_held_with_both_intervals(tmp_path):
    pytest.importorskip("PySide6")
    doc = Document(DEMO/"road_edit.json")
    from kpg.design_section import with_edit
    k = next(i for i, r in enumerate(rows_of(doc.baseline)) if r["face"] == "after")
    state = with_edit(doc.initial, rows_of(doc.baseline)[k], {"left_width_m": 120})
    edited, _ = doc.save(state, tmp_path)
    template = _save(tmp_path/"축척.json", load() | {"scale_x": 500})
    folder, data = sheets.run(edited/"history.json", tmp_path, template)
    assert data["status"] == "review" and data["sections"][k]["cut_m2"] is None
    _, report = sheets.check(folder/"sheets.json", folder/"sheets.dxf", tmp_path)
    assert report["rows"][k]["status"] == "hold"
    assert report["rows"][k+1]["delta_fill_m3"] is None
    assert report["rows"][k+1]["interval_status"] == "hold"
