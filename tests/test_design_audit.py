"""합성 원표로 시점·단차·결측과 서식 독립적인 대조를 검산한다."""
from argparse import Namespace
import csv
import json
from pathlib import Path

import pytest

pytest.importorskip("openpyxl")
pytest.importorskip("xlsxwriter")
pytest.importorskip("rasterio")
pytest.importorskip("scipy")

from openpyxl import Workbook, load_workbook
from xlsxwriter import Workbook as Excel

from kpg import design_audit as audit, design_road, design_site, design_task
from kpg.design_audit_io import COLUMNS, OPTIONAL
from kpg.report import write_csv


DATA = Path(__file__).parents[1] / "examples" / "design"
REF = DATA / "audit_road.csv"


@pytest.fixture(scope="module")
def road(tmp_path_factory):
    return design_road.run(DATA / "road.json", tmp_path_factory.mktemp("시범 도로"))[0]


@pytest.fixture
def entries():
    with REF.open(encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def check(folder, items, tmp_path):
    csv_path = tmp_path / "정리 원표.csv"
    write_csv(csv_path, COLUMNS + OPTIONAL, items)
    return audit.run(folder, csv_path, tmp_path)[1]


def total(record, key="cut"):
    return next(g for g in record["totals"] if g["item"] == key)


@pytest.mark.parametrize("source", ["", "road.json", "table.json", "result.json"])
def test_real_generated_outputs(road, source, tmp_path):
    folder, record = audit.run(road / source, REF, tmp_path)
    assert record == json.loads((folder / "audit.json").read_text(encoding="utf8"))
    assert record["quantity_complete"] and record["issue_count"] == 0
    cut, fill = record["totals"]
    assert cut["kpg_volume_m3"] == pytest.approx(169.422, abs=.001)
    assert fill["kpg_volume_m3"] == pytest.approx(165.456, abs=.001)
    for group in record["totals"]:
        assert group["delta_volume_m3"] == pytest.approx(0, abs=1e-9)
        assert group["compared_length_m"] == 120 and group["compared"] == 9
    assert not record["rows"][0].get("delta_volume_m3")
    assert record["rows"][5]["face"] == "after"
    assert record["rows"][5]["delta_volume_m3"] == 0
    assert record["rows"][5]["volume_pct"] is None
    assert record["rows"][5]["area_pct"] is None
    assert (folder / "audit.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    assert (folder / "totals.csv").is_file()
    book = load_workbook(folder / "audit.xlsx")
    assert book.sheetnames == ["실행 근거", "공종별 합계", "구간 대조", "정리 원표", "수식 캐시"]
    assert book["구간 대조"].max_row == 22
    book.close()


def test_sign_rate_recalculation_and_no_netting(road, entries, tmp_path):
    entries[1].update(volume_m3=40, area_m2=4)
    entries[2].update(volume_m3=50)
    entries[11].update(volume_m3=30)
    result = check(road, entries, tmp_path)
    row = result["rows"][1]
    assert row["recalculated_m3"] == pytest.approx((float(entries[0]["area_m2"])+4)/2*15)
    assert row["residual_m3"] == row["recalculated_m3"] - 40
    assert row["delta_volume_m3"] == row["kpg_volume_m3"] - 40
    assert row["volume_pct"] == pytest.approx(row["delta_volume_m3"] / 40 * 100)
    assert row["delta_area_m2"] == row["kpg_area_m2"] - 4
    cut, fill = result["totals"]
    assert fill["delta_volume_m3"] == pytest.approx(-30)
    assert cut["absolute_sum_m3"] > abs(cut["delta_sum_m3"])
    assert cut["delta_volume_m3"] == pytest.approx(cut["delta_sum_m3"])
    assert cut["residual_m3"] == pytest.approx(0, abs=1.e-10)
    assert "판정" in " ".join(result["notices"])


@pytest.mark.parametrize(("field", "value"), [("scope", ""), ("scope", "different"), ("scope", "unknown"),
                                              ("source_cell", ""), ("area_m2", ""), ("volume_m3", ""),
                                              ("volume_m3", "NaN"), ("length_m", ""), ("area_m2", "1e-400"),
                                              ("length_m", 1), ("volume_m3", 1)])
def test_zero_is_not_missing(road, entries, tmp_path, field, value):
    entries[5][field] = value
    result = check(road, entries, tmp_path)
    assert not result["quantity_complete"]
    assert result["rows"][5]["issue"]
    assert result["rows"][5].get("delta_volume_m3") is None
    assert total(result)["delta_volume_m3"] is None
    assert total(result, "fill")["delta_volume_m3"] == pytest.approx(0, abs=1.e-10)


def test_missing_face_and_no_bridge(road, entries, tmp_path):
    entries.pop(5)
    result = check(road, entries, tmp_path)
    assert not result["quantity_complete"]
    missing = next(r for r in result["rows"] if r.get("kpg_row") == 6 and r["item"] == "cut")
    assert "누락" in missing["issue"]
    assert result["rows"][5].get("delta_volume_m3") is None
    assert total(result)["compared_length_m"] == 105
    assert total(result)["reference_volume_m3"] is None


def test_duplicates_reverse_and_first_excluded(road, entries, tmp_path):
    entries[0].update(length_m=15, volume_m3=900)
    entries[4], entries[5] = entries[5], entries[4]
    entries.insert(7, entries[6])
    result = check(road, entries, tmp_path)
    issues = " ".join(r["issue"] for r in result["rows"])
    assert all(text in issues for text in ("첫 단면", "중복", "역전"))
    assert total(result)["partial_reference_m3"] < 200
    assert total(result)["delta_volume_m3"] is None


def test_explicit_scope_and_totals(road, entries, tmp_path):
    entries.append(dict(alignment_id="본선", item="cut", scope="same", face="total",
                        volume_m3=900, source_cell="집계!C5"))
    entries.append(dict(entries[0], item="별도 쌓기"))
    entries[11]["scope"] = "unknown"
    result = check(road, entries, tmp_path)
    assert not result["quantity_complete"]
    assert total(result)["entered_total_m3"] == 900
    assert "기입 합계" in total(result)["issue"]
    assert total(result, "fill")["volume_pct"] is None
    assert total(result, "별도 쌓기")["kpg_volume_m3"] is None
    assert result["rows"][11].get("delta_area_m2") is None


def test_two_distances(road, entries, tmp_path):
    entries[2]["formula_length_m"] = 18.2
    record = check(road, entries, tmp_path)
    row = record["rows"][2]
    assert row["formula_volume_m3"] == pytest.approx(row["recalculated_m3"]*18.2/15)
    assert "수식 거리" in row["issue"]
    assert total(record)["delta_volume_m3"] is None


@pytest.mark.parametrize("cache", [False, True])
def test_excel_no_eval_cache_preserved(road, entries, tmp_path, cache):
    ref = tmp_path / "원표.xlsx"
    if cache:
        with Excel(ref) as book:
            tab = book.add_worksheet("원표")
            tab.write_row(0, 0, COLUMNS)
            for n, row in enumerate(entries, 1):
                tab.write_row(n, 0, [row[k] for k in COLUMNS])
            tab.write_formula("H3", "=AVERAGE(F2:F3)*G3", None, 123.0)
    else:
        book = Workbook()
        tab = book.active
        tab.title = "원표"
        tab.append(COLUMNS)
        for row in entries:
            tab.append([row[k] for k in COLUMNS])
        tab["H3"] = "=AVERAGE(F2:F3)*G3"
        book.save(ref)
    before = ref.read_bytes()
    folder, result = audit.run(road, ref, tmp_path)
    assert ref.read_bytes() == before
    assert len(result["formulas"]) == 1
    assert result["formulas"][0]["cell"] == "H3"
    assert result["formulas"][0]["formula"] == "=AVERAGE(F2:F3)*G3"
    row = result["rows"][1]
    if cache:
        assert row["reference_volume_m3"] == 123
        assert row["recalculated_m3"] != 123 and "반올림" in row["note"]
    else:
        assert "캐시 없음" in row["issue"]
        assert total(result)["delta_volume_m3"] is None
    report = load_workbook(folder / "audit.xlsx", data_only=False)
    assert report["수식 캐시"]["D3"].data_type == "s"
    report.close()


def test_csv_excel_neutralize_and_cli(road, entries, tmp_path):
    entries[1].update(source_cell="=SUM(1+2)", scope="unknown")
    path = tmp_path / "정리표.csv"
    write_csv(path, COLUMNS, entries)
    args = Namespace(source=road, reference=path, output=tmp_path)
    assert audit.command(args) == 3
    folder, = tmp_path.glob("design-audit-*")
    with (folder / "audit.csv").open(encoding="utf-8-sig") as stream:
        data = list(csv.DictReader(stream))
    assert data[1]["source_cell"] == "'=SUM(1+2)"
    book = load_workbook(folder / "audit.xlsx", data_only=False)
    assert not any(c.data_type == "f" for s in book for row in s for c in row)
    book.close()
    args.reference = REF
    assert audit.command(args) == 0


def test_kpg_source_damage_and_bad_header(road, tmp_path):
    record = json.loads((road / "road.json").read_text(encoding="utf8"))
    record["sections"][3]["cut_m3"] = 900
    bad = tmp_path / "잘못된 결과.json"
    bad.write_text(json.dumps(record), encoding="utf8")
    with pytest.raises(ValueError, match="구간량"):
        audit.run(bad, REF, tmp_path)
    csv_path = tmp_path / "잘못된 원표.csv"
    csv_path.write_text("alignment_id,alignment_id\n", encoding="utf8")
    with pytest.raises(ValueError, match="필수 열"):
        audit.run(road, csv_path, tmp_path)
    assert not list(tmp_path.glob("design-audit-*"))


def test_work_items(road, tmp_path):
    source, result = design_road.run(DATA / "road_detail.json", tmp_path)
    samples = []
    for n, row in enumerate(result["sections"], 1):
        samples.append(dict(alignment_id="본선", station_m=row["station_m"], face=row["face"],
                            item="pavement", scope="same", area_m2=row["work_items"]["pavement_m2"],
                            length_m=row["length_m"], source_cell=f"표!F{n}",
                            volume_m3=row["length_m"]*2.1 if n > 1 else None))
    checked = check(source, samples, tmp_path)
    assert total(checked, "pavement")["delta_volume_m3"] == pytest.approx(0, abs=1e-9)
    assert "원표에" in total(checked)["issue"]
    assert any("독립 검증" in v for v in checked["notices"])


def test_site_block_boundaries(tmp_path):
    folder, data = design_site.run(DATA / "site.json", tmp_path)
    samples = []
    for n, row in enumerate(data["rows"], 1):
        for item in ("cut", "fill"):
            samples.append(dict(alignment_id=row["block_id"], station_m=row["station_m"], face=row["face"],
                                item=item, scope="same", area_m2=row[item+"_m2"],
                                length_m=row["length_m"], source_cell=f"토적!F{n}", volume_m3=row[item+"_m3"]))
    record = check(folder, samples, tmp_path)
    assert record["quantity_complete"]
    assert len(record["totals"]) == len(data["summaries"])*2
    assert all(g["delta_volume_m3"] == pytest.approx(0, abs=1.e-9) for g in record["totals"])


def test_multiple_alignments_table(tmp_path, entries):
    folder, data = design_task.run(DATA / "design.json", tmp_path)
    result = check(folder, entries, tmp_path)
    assert not result["quantity_complete"]
    lines = {r["alignment_id"] for r in result["totals"]}
    assert "본선" in lines and {s["alignment_id"] for s in data["summaries"]} < lines


def test_shifted_origin_and_spacing_error(road, entries, tmp_path):
    for row in entries:
        row["source_station_m"] = float(row["station_m"])-30
    assert check(road, entries, tmp_path)["quantity_complete"]
    entries[1]["source_station_m"] = -20
    record = check(road, entries, tmp_path)
    assert "원표 표기 측점 간격" in record["rows"][1]["issue"]
    assert total(record)["delta_volume_m3"] is None


def test_missing_kpg_sections_no_reconstruction(entries, tmp_path):
    project = json.loads((DATA / "road.json").read_text(encoding="utf8"))
    project["alignment"]["path"] = str(DATA / "road_alignment.json")
    project["terrain"]["path"] = str(DATA / "road_points.csv")
    project["templates"]["일반"]["left"]["width_m"] = 300
    path = tmp_path / "결측 입력.json"
    path.write_text(json.dumps(project), encoding="utf8")
    folder, data = design_road.run(path, tmp_path)
    assert not data["quantity_complete"]
    record = check(folder, entries, tmp_path)
    assert not record["quantity_complete"]
    assert total(record)["kpg_volume_m3"] is None
    assert total(record)["delta_volume_m3"] is None
    assert "미산정" in total(record)["issue"]


def test_publishing_aborts_on_changed_reference(road, entries, tmp_path, monkeypatch):
    ref = tmp_path / "정리 원표.csv"
    write_csv(ref, COLUMNS, entries)
    write = audit.write_reports

    def change(folder, result):
        write(folder, result)
        ref.write_bytes(b"")

    monkeypatch.setattr(audit, "write_reports", change)
    with pytest.raises(ValueError, match="원본"):
        audit.run(road, ref, tmp_path)
    assert not list(tmp_path.glob("design-audit-*"))


def test_kpg_revision_fingerprint(road, tmp_path):
    result = json.loads((road / "result.json").read_text(encoding="utf8"))
    result["revision_sha256"] = "0"*64
    path = tmp_path / "판.json"
    path.write_text(json.dumps(result), encoding="utf8")
    with pytest.raises(ValueError, match="지문"):
        audit.run(path, REF, tmp_path)
