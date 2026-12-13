"""같은 판의 설계도서 연결, 편집한 선형 복원 및 불완전 발행 차단."""
from copy import deepcopy
import csv
import json
from pathlib import Path

import ezdxf
import pytest

from kpg import road_sheets, road_sheet_paper
from kpg.__main__ import main
from kpg.design_document import Document
from kpg.report import sha256

pytestmark = pytest.mark.unit
EXAMPLE = Path(__file__).resolve().parents[1]/"examples/design"


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.mark.parametrize("field,value", [("number", "%%x"), ("project", "\\p"),
                                         ("company", " "), ("new", 1), ("plan_paper", "A4"),
                                         ("plan_scale", True), ("profile_scale_y", 0)])
def test_bad_template(tmp_path, field, value):
    with pytest.raises(ValueError):
        road_sheets.load(save(tmp_path/"서식.json", road_sheets.load() | {field: value}))


def test_site_rejected_before_publish(tmp_path):
    with pytest.raises(ValueError, match="단지"):
        road_sheets.run(EXAMPLE/"trial_site.json", tmp_path)
    assert not list(tmp_path.iterdir())


def test_linked_edition_and_history(tmp_path):
    pytest.importorskip("PySide6")
    source = EXAMPLE/"road_edit.json"
    folder, old = road_sheets.run(source, tmp_path)
    assert len(old["plan_pages"]) == len(old["profile_pages"]) == 2
    assert not old["issues"] and old["status"] == "calculated"
    assert [s["face"] for s in old["stations"] if s["station_m"] == 120] == ["before", "after"]
    for row in old["stations"]:
        for kind in ("plan", "profile"):
            assert row[kind+"_pages"]
            assert all((folder/kind/(p+".png")).is_file() for p in row[kind+"_pages"])
        assert (folder/"sections"/row["section_page"]).is_file()
        x0, y0, x1, y1 = row["section_box"]
        assert 0 < x0 < x1 < 1 and 0 < y0 < y1 < 1
    doc = Document(source)
    state = deepcopy(doc.initial)
    state.alignment["ips"][1]["radius_m"] = 180
    state.project["profile"][0]["elevation_m"] += .1
    expected = doc.preview(state)["sections"]
    saved, report = doc.save(state, tmp_path, note="원곡선과 시점 조정")
    prior = folder/"road_sheets.json"
    new, edition = road_sheets.run(saved/"history.json", tmp_path, previous=prior)
    assert edition["previous_sha256"] == sha256(prior)
    assert edition["revision"] == report["revision"] != old["revision"]
    assert edition["changes"] and (new/"changes.csv").is_file()
    assert edition["stations"][0]["design_z_m"] == pytest.approx(52.2)
    for a, b in zip(edition["stations"], expected, strict=True):
        for key in ("station_m", "face", "e_m", "n_m", "ground_z_m", "design_z_m", "cut_m3", "fill_m3"):
            assert a[key] == b[key]
    assert edition["cut_m3"] == report["cut_m3"]["after"]
    assert edition["fill_m3"] == report["fill_m3"]["after"]
    assert old == json.loads(prior.read_bytes())


def test_drawings_cli_and_same_revision(tmp_path):
    pytest.importorskip("PySide6")
    source = EXAMPLE/"trial_road.json"
    cfg = save(tmp_path/"외부 도곽.json", road_sheets.load() | dict(profile_scale_y=200, plan_paper="A2"))
    assert main(["design-drawings", "--project", str(source), "--output", str(tmp_path),
                 "--template", str(cfg)]) == 0
    folder, = tmp_path.glob("design-drawings-*")
    data = json.loads((folder/"road_sheets.json").read_bytes())
    assert data["plan_pages"][0]["width_mm"] == 594
    assert data["profile_pages"][0]["scale_y"] == 200
    assert data["stations"][5]["left_toe_m"] == pytest.approx(-4)
    with (folder/"stations.csv").open(encoding="utf-8-sig") as f:
        assert len(list(csv.DictReader(f))) == 11
    second, report = road_sheets.run(source, tmp_path, cfg, folder/"road_sheets.json")
    assert not report["changes"] and second != folder
    assert report["cut_m3"] == pytest.approx(199)
    assert report["fill_m3"] == pytest.approx(247.5)


@pytest.mark.parametrize("layer,match", [("AXIS", "DXF 좌표"), ("GROUND", "종단 지반고")])
def test_wrong_paper_geometry_is_not_published(tmp_path, monkeypatch, layer, match):
    pytest.importorskip("PySide6")
    original = road_sheet_paper.paper_dxf

    def move(folder, *args):
        original(folder, *args)
        file = folder/"civil_sheets.dxf"
        doc = ezdxf.readfile(file)
        for entity in doc.modelspace().query(f'*[layer=="{layer}"]'):
            entity.translate(.01, 0, 0)
        doc.saveas(file)

    monkeypatch.setattr(road_sheet_paper, "paper_dxf", move)
    with pytest.raises(ValueError, match=match):
        road_sheets.run(EXAMPLE/"trial_road.json", tmp_path)
    assert not list(tmp_path.iterdir())
