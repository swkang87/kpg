"""관보 표준 서식의 인쇄 설정, 산술 검산과 원설계 통합."""
import json
from pathlib import Path

from openpyxl import load_workbook
import pytest

from kpg.design_ledger import run

pytestmark = pytest.mark.unit
EXAMPLES = Path(__file__).parents[1] / "examples/design"


def test_print_and_check(tmp_path):
    folder, result = run(EXAMPLES / "ledger.json", tmp_path)
    book = load_workbook(folder / "ledger.xlsx")
    try:
        for sheet in book:
            assert str(sheet.page_setup.paperSize) == "9"
            assert sheet.page_setup.orientation == "landscape"
            assert sheet.sheet_properties.pageSetUpPr.fitToPage
            # OOXML은 너비 기본값 1이면 속성을 생략한다.
            assert sheet.page_setup.fitToWidth in (None, 1) and sheet.page_setup.fitToHeight == 0
            assert sheet.freeze_panes and sheet.print_title_rows
        s = book["토적표"]
        assert s.freeze_panes == "D5"
        assert "COUNT" in s["E6"].value and "ROUND" in s["E6"].value
        assert "SUM(E5:E16)" in s["D17"].value
        assert "ROUND(D17,1)" in s["D18"].value
        assert "C5:C16" in book["검산표"]["D4"].value
        assert "COUNT" in book["토공유동표"]["E4"].value
        trench = book["터파기 및 되메우기"]
        assert trench.max_column == 14
        assert trench["L3"].value == "모래 부설"
        assert "모래 부설" not in {cell.value for cell in book["철거 수량표"][3]}
        assert s["H3"].value == "터파기"
        assert trench["D3"].value == "터파기 · 토사"
    finally:
        book.close()


@pytest.mark.parametrize("name", ["road_detail", "site", "design"])
def test_source_design_through_to_workbook(tmp_path, name):
    folder, initial = run(EXAMPLES / (name+".json"), tmp_path)
    assert (folder / "design").is_dir()
    assert (folder / "ledger.xlsx").is_file()
    assert initial["issues"] and initial["status"] == "review"
    _, replay = run(folder / "project.json", tmp_path)
    assert replay["rows"] == initial["rows"]
    assert replay["totals"] == initial["totals"]


def test_minimal_multiple_routes(tmp_path):
    source = json.loads((EXAMPLES / "ledger.json").read_bytes())
    del source["pipe"], source["materials"]
    source["sections"] = [
        dict(alignment_id=line, station_id=str(i), station_m=i*5, source="가상 단면",
             cut_m2=1.51, fill_m2=0) for line in ("본선", "부선") for i in range(2)]
    path = tmp_path / "측점.json"
    path.write_text(json.dumps(source), encoding="utf-8")
    folder, result = run(path, tmp_path)
    assert result["totals"]["cut_m3"] == 15.1
    book = load_workbook(folder / "ledger.xlsx", data_only=True)
    try:
        assert book["검산표"]["C4"].value == book["검산표"]["D4"].value == 10
        assert book["토적표"]["E7"].value is None
        assert book["토적표"]["D9"].value == 15.1
    finally:
        book.close()
