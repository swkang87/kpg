"""실제 고객 자료를 사용하지 않는 원표·도면·CLI 통합 검사."""
from dataclasses import asdict
from hashlib import sha256
import json

import pytest

pytest.importorskip("jsonschema")
pytest.importorskip("openpyxl")
pytest.importorskip("xlsxwriter")
from openpyxl import Workbook, load_workbook
from xlsxwriter import Workbook as Writer

from designcore.work_items import WorkItemKey, interval, rounded
from kpg.__main__ import main
from kpg.preflight import run
from tools.preflight_example import create

pytestmark = pytest.mark.unit


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(folder):
    return {p.name: sha256(p.read_bytes()).digest() for p in folder.iterdir()}


def test_three_sources_preserved_and_independent_outputs(tmp_path, capsys):
    root = tmp_path / "연습 자료"
    project = create(root)
    originals = digest(root)
    out = tmp_path / "결과"
    assert main(["design-preflight", "--project", str(project), "--output", str(out)]) == 3
    capsys.readouterr().out.encode("cp949")
    first, = out.iterdir()
    folder, report = run(project, out)
    assert first != folder and read(first / "report.json") == read(folder / "report.json") == report
    assert digest(root) == originals
    assert report["source"]["source_sha256"] == originals["ledger.xlsx"].hex()
    assert [item["code"] for item in report["issues"]] == ["cad"]
    cad, = report["cad"]
    assert (cad["area_m2"], cad["label_m2"], cad["ledger_m2"]) == (3.75, 3.75, 3)
    assert cad["label_minus_ledger_m2"] == .75
    assert [v["delta"] for v in cad["impacts"]] == [3, 4.5]
    assert cad["delta_m3"] == 7.5
    assert (folder / "overlay.png").is_file()
    result = load_workbook(folder / "report.xlsx")
    assert {"3자 대조", "구간검산", "인접 구간 가정", "수식경로", "출처"} <= set(result.sheetnames)
    cells = [c for sheet in result for r in sheet.rows for c in r]
    assert all(c.data_type != "f" and c.hyperlink is None for c in cells)
    assert any(c.value == report["rows"][1]["formula"] for c in cells)
    assert report["totals"][0]["missing"] == 0


def test_mapping_fails_closed_and_distinguishes_materials(tmp_path):
    project = create(tmp_path / "연습")
    spec = read(project)
    out = tmp_path / "결과"
    for bad, text in ((dict(source_sha256="0"*64), "SHA-256"),
                      (dict(unknown="abc"), "검수 JSON"),
                      (dict(cad=[dict(spec["cad"][0], material_class="ripping")]), "공종")):
        with pytest.raises(ValueError, match=text):
            run(save(project, spec | bad), out)
    assert not out.exists() or not list(out.iterdir())
    spec["blocks"][0]["items"][0]["unit"] = "m2"
    with pytest.raises(ValueError, match="단면적"):
        run(save(project, spec), out)
    spec.pop("cad")
    _, report = run(save(project, spec), out)
    assert report["status"] == "ready" and report["totals"][0]["unit"] == "m2"
    assert report["totals"][0]["expected"] == 58


def test_different_drawing_or_unverified_formula_blocks_simulation(tmp_path):
    project = create(tmp_path / "검수")
    spec = read(project)
    spec["cad"][0]["spec"]["scale_x"] = 0.5
    _, report = run(save(project, spec), tmp_path)
    assert report["cad"][0]["delta_m3"] is None
    assert "도형" in report["cad"][0]["issues"][0]
    spec["cad"][0]["spec"]["scale_x"] = 0.25
    spec["blocks"][0]["items"][0]["area"] = "A"
    _, report = run(save(project, spec), tmp_path)
    assert report["cad"][0]["delta_m3"] is None
    assert any(i["code"] == "adjacency" for i in report["issues"])


def mapping(path, stations, first=2):
    key = dict(work_item="excavation", material_class="weathered_rock")
    item = dict(**key, area="Q", volume="R", digits=2, unit="m3")
    block = dict(sheet="구간", first=first, last=first+len(stations)-1,
                 distance="P", stations=stations, items=[item])
    return dict(format="KPG-preflight/1", source=path.name, blocks=[block])


@pytest.mark.parametrize("first", [12, 37])
def test_moved_rows_holes_references_and_partial_total(tmp_path, first):
    path = tmp_path / "가상.xlsx"
    project = mapping(path, [0, 4, 6, 7], first)
    a, b, c, d = range(first, first+4)
    total = f"R{d+1}"
    project["blocks"][0]["items"][0]["total"] = total
    with Writer(path) as book:
        sheet = book.add_worksheet("구간")
        for i, distance in enumerate([0, 4, 2, 1], first):
            sheet.write_row(i-1, 15, [distance, 2])
        sheet.write_formula(f"R{b}", f"=ROUND((Q{a}+Q{b})/2*$P{b},2)", None, 8)
        sheet.write_formula(f"R{d}", f"=ROUND((Q{b}+Q{d})/2*$P{d},2)", None, 2)
        sheet.write_formula(total, f"=SUM(R{b},R{d})", None, 10)
        sheet.write_formula("T2", "=#REF!", None, "#REF!")
        sheet.write_formula("T3", "=SUM($P$2:$Q$4)", None, 0)
        waste = book.add_worksheet("별도 공종")
        waste.write_formula("T2", "=#REF!", None, "#REF!")
    project["checks"] = [dict(sheet="구간", cell="T3", requires=["P3", "S2"], trace=["T2"])]
    _, report = run(save(tmp_path / "검수.json", project), tmp_path)
    problems = [(i["code"], i["cell"]) for i in report["issues"]]
    assert ("quantity_blank", f"R{c}") in problems
    assert ("adjacency", f"R{d}") in problems
    assert ("total_range", total) in problems
    assert problems.count(("error", "T2")) == 1
    assert report["trace"][0]["missing"] == ["S2"]
    assert report["totals"][0]["missing"] == 1 and report["totals"][0]["diff"] == 0
    assert report["rows"][2]["expected"] is None


def test_zero_length_and_no_automatic_blank_input(tmp_path):
    path = tmp_path / "합성.xlsx"
    project = mapping(path, [-3, 0, 0, 5])
    block = project["blocks"][0]
    block["faces"] = ["single", "before", "after", "single"]
    with Writer(path) as book:
        sh = book.add_worksheet("구간")
        for n, (distance, value) in enumerate([(0, None), (3, 2), (0, 4), (5, 1)], 2):
            sh.write_row(n-1, 15, [distance, value])
            if n > 2:
                sh.write_formula(f"R{n}", f"=(Q{n-1}+Q{n})/2*P{n}", None, [3, 0, 12.5][n-3])
    config = tmp_path / "test.json"
    _, report = run(save(config, project), tmp_path)
    assert report["rows"][1]["expected"] is None and report["issue_count"]
    block["blank_input_zero"] = True
    _, report = run(save(config, project), tmp_path)
    assert [r["expected"] for r in report["rows"]] == [None, 3, 0, 12.5]
    assert report["rows"][0]["area_state"] == "blank"
    assert report["rows"][0]["area_value"] is None
    assert report["rows"][2]["distance_m"] == 0
    block.pop("faces")
    with pytest.raises(ValueError, match="before"):
        run(save(config, project), tmp_path)


def test_no_cache_external_missing_or_literal_quantity(tmp_path):
    path = tmp_path / "검수.xlsx"
    project = mapping(path, list(range(6)))
    book = Workbook()
    sh = book.active
    sh.title = "구간"
    for n, value in enumerate([None, 0, "-", "=Q4+Q5", "='[1]a'!A1", None], 2):
        sh[f"P{n}"], sh[f"Q{n}"], sh[f"R{n}"] = 1, 0, value
    book.save(path)
    _, report = run(save(tmp_path / "mapping.json", project), tmp_path)
    assert [r["state"] for r in report["rows"]] == [
        "start", "literal", "dash", "uncached", "external", "blank"]
    assert not any(r["can_simulate"] for r in report["rows"])


def test_distinct_work_items_rounding_precision_and_zero():
    key = WorkItemKey("cut", "soil")
    assert key != WorkItemKey("cut", "rock") and key != WorkItemKey("backfill", "soil")
    assert WorkItemKey.read(asdict(key)) == key
    assert WorkItemKey.read({"work_item": "cut"}) != key
    with pytest.raises(ValueError):
        WorkItemKey("cut/rock")
    assert interval(.7, .1, 1.125, 1) == .5
    assert interval(.7, .1, 1.1249999999999, 1) == .4
    assert rounded(.125, 2, "truncate") == .12
    assert rounded(.125, 2) == .13
    assert interval(0, 1, 0, 2) == 0
    assert interval(None, 1, 0, 2) is None
