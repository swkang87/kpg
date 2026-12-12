"""토적표의 계산식과 재계산 없는 뷰어가 읽는 수량을 따로 대조한다."""
from dataclasses import replace
from pathlib import Path
import subprocess
import sys

import openpyxl
import pytest

from designcore.model import Point, Section
from designcore.earthwork_table import EarthworkTable, build_table
from designcore.quantity import calculate
from designcore.transitions import apply_transitions
from kpg import design_workbook


def section(m, dz, face="single", route="CL1", width=2):
    def line(z, row):
        return Point(-width/2, z, "야장", row, 1), Point(width/2, z, "야장", row+1, 3)
    return Section(route, f"S{m}", m, face, f"측점 {m}", line(dz or 0, 2),
                   line(0, 4) if dz is not None else ())


def export(path, sections, mode="warn_and_suggest", checks=(), **details):
    project = {"name": "합성 도로", "revision": "001", "quantity_policy": {"transition_mode": mode}, **details}
    design_workbook.write_workbook(path, calculate(sections, mode), project, list(checks))
    return openpyxl.load_workbook(path), openpyxl.load_workbook(path, data_only=True)


def test_live_formulas_and_cached_boundary(tmp_path):
    sections = [section(0, 1), section(10, 1, "before"), section(10, 3, "after"), section(20, 3)]
    formulas, data = export(tmp_path / "합성 토적표.xlsx", sections)
    assert data.sheetnames == ["본표", "전환점 검산", "기준과 입력", "원본 점", "토량 검토"]
    assert all("임시 양식" in sheet["A1"].value for sheet in data)
    table = list(data["본표"].values)[3:]
    assert [row[3] for row in table] == ["일반", "직전", "직후", "일반"]
    # 거리, 두 평균 면적, 두 구간량, 두 누가량을 행별로 손계산과 대조한다.
    assert [row[7:14] for row in table] == [
        (None, None, None, None, None, 0, 0),
        (10, 2, 0, 20, 0, 20, 0),
        (0, 4, 0, 0, 0, 20, 0),
        (10, 6, 0, 60, 0, 80, 0),
    ]
    ws = formulas["본표"]
    for cell, reference in {"H6": "E6-E5", "I6": "AVERAGE(F5:F6)", "J7": "AVERAGE(G6:G7)",
                            "K6": "H6*I6", "L7": "H7*J7", "M7": "M6+K7", "N7": "N6+L7"}.items():
        assert ws[cell].data_type == "f"
        assert reference in ws[cell].value and "COUNT(" in ws[cell].value
    assert ws.freeze_panes == "E4"
    assert ws["H4"].value is None


def test_missing_at_zero_distance_never_resets_cumulative(tmp_path):
    sections = [section(0, 0), section(10, 1, "before"), section(10, None, "after"),
                section(13, -1), section(19, -2), section(13, -5, route="CL2"),
                section(14, -2, route="CL2"), section(0, None, route="CL3")]
    formulas, data = export(tmp_path / "결측.xlsx", sections)
    ws = data["본표"]
    assert ws["F4"].value == 0 and ws["F6"].value is None
    assert ws["H6"].value == 0 and "토공" in ws["O6"].value
    for r in (6, 7):
        assert all(cell.value is None for cell in formulas["본표"][r][8:14])
    assert ws["L8"].value == 18 and ws["N8"].value is None
    assert "미산정" in ws["O8"].value
    assert ws["H9"].value is None and ws["N9"].value == 0 and ws["N10"].value == 7
    assert formulas["본표"]["N9"].value == "=0"
    assert ws["N11"].value is None
    assert data["전환점 검산"]["D4"].value is None


def test_transition_suggestions_only_change_the_separate_sheet(tmp_path):
    sections = [section(0, 1, width=10), section(20, -1, width=10),
                section(0, 1, route="B"), section(20, -1, route="B", width=4)]
    live, data = export(tmp_path / "검산.xlsx", sections)
    old, existing = export(tmp_path / "원본.xlsx", sections, "existing_only")
    assert list(data["본표"].values) == list(existing["본표"].values)
    assert list(live["본표"].values) == list(old["본표"].values)
    assert "입력 측점" in existing["전환점 검산"]["A4"].value
    ws = data["전환점 검산"]
    assert list(ws.values)[3][:10] == ("CL1", "S0", "S20", 10, 100, 100, 50, 50, -50, -50)
    assert list(ws.values)[4][:10] == ("B", "S0", "S20", None, 20, 40, None, None, None, None)
    assert "폭" in ws["K5"].value
    formulas = live["전환점 검산"]
    assert "'본표'!K5" in formulas["E4"].value and "'본표'!L7" in formulas["F5"].value
    assert "G4-E4" in formulas["I4"].value and "H4-F4" in formulas["J4"].value


def test_provenance_and_untrusted_labels_are_literal(tmp_path):
    s = replace(section(0, 1), station_id="00011", station_label="=1+2", alignment_id="{=1+3}")
    provenance = replace(s.design[1], point_seq=10**16+1, source_row=712)
    s = replace(s, design=(s.design[0], provenance))
    url = "https://example.invalid/demo"
    digest = "f"*64
    live, _ = export(tmp_path / "추적.xlsx", [s],
                     revision="=2+1", name="=2+2",
                     sources=[{"source_id": "야장", "path": "합성.csv", "sha256": digest}],
                     standards=[{"title": "예시 기준", "source": url, "reviewer": "검토자",
                                 "contract_notes": "단차 보존", "exception_reason": "비교용"}],
                     checks=[{"item": "종단곡선", "status": "미검토", "message": "{=1+4}"}])
    points = live["원본 점"]
    assert list(points.values)[6] == ("{=1+3}", "00011", "=1+2", "일반", 0, "토공선",
                                       "10000000000000001", 1, 0, "야장", 712)
    assert points["F4"].value == "지반선" and points["K4"].value == 2
    cells = [cell for row in live["기준과 입력"].rows for cell in row]
    assert {"=2+1", "=2+2", "{=1+4}", "미검토", "종단곡선", url, digest, "단차 보존", "비교용"} <= {c.value for c in cells}
    for cell in cells + list(points[4][:3]) + list(live["본표"][4][:3]):
        assert cell.data_type != "f" and cell.hyperlink is None


@pytest.mark.parametrize(("name", "limit"), [("본표", 0), ("원본 점", 3), ("기준과 입력", 5)])
def test_rejects_sheet_overflow_before_writing(tmp_path, monkeypatch, name, limit):
    monkeypatch.setattr(design_workbook, "_MAX_ROWS", limit)
    path = tmp_path / "한도.xlsx"
    with pytest.raises(ValueError, match=name):
        export(path, [section(0, 1)])
    assert not path.exists()


def test_preserves_existing_file_and_cleans_up_invalid_text(tmp_path):
    path = tmp_path / "설계.xlsx"
    with pytest.raises(ValueError, match="글자 수"):
        export(path, [replace(section(0, 1), station_label="가"*32768)])
    assert not path.exists()
    path.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        export(path, [section(0, 1)])
    assert path.read_bytes() == b"original"


def test_pure_table_works_without_spreadsheet_library():
    script = (
        "import sys\nfrom designcore.earthwork_table import build_table\n"
        "assert not any(n.split('.')[0] in ('kpg', 'PySide6', 'xlsxwriter', 'openpyxl') for n in sys.modules)\n"
    )
    subprocess.run([sys.executable, "-S", "-c", script], cwd=Path(__file__).resolve().parents[2],
                   check=True, timeout=20)


def test_writer_can_be_replaced_without_recomputing_averages_or_deltas(tmp_path, monkeypatch):
    result = calculate([section(0, 1), section(10, -2), section(0, 1, route="B"),
                        section(10, 1, "before", "B"), section(10, 3, "after", "B")])
    project = {"name": "합성", "revision": "A", "quantity_policy": {"C": .8, "L": 1.25}}
    captured = []
    monkeypatch.setattr(design_workbook, "write_table", lambda path, table: captured.append((path, table)))
    path = tmp_path / "다른 양식.xlsx"
    design_workbook.write_workbook(path, result, project, [{"status": "미검토", "item": "시험", "message": "안내"}])
    (actual_path, table), = captured
    assert actual_path == path and not path.exists()
    assert isinstance(table, EarthworkTable)
    assert table.rows[1].average_cut_m2 == 1 and table.rows[1].average_fill_m2 == 2
    assert table.rows[1].cut_m3 == 10 and table.rows[1].cumulative_fill_m3 == 20
    assert table.rows[2].average_cut_m2 is None
    assert table.rows[4].average_cut_m2 == 4 and table.rows[4].cut_m3 == 0
    candidate, = table.suggestions
    assert (candidate.row_index, candidate.cut_m3, candidate.fill_m3) == (1, 10, 20)
    assert (candidate.delta_cut_m3, candidate.delta_fill_m3) == pytest.approx((-20/3, -20/3))
    a, b = table.totals
    assert (a.last_row_index, a.simple_difference_m3, b.last_row_index, b.simple_difference_m3) == (1, -10, 4, 20)
    assert (a.compact_cut_m3, a.loose_cut_m3, a.bank_for_fill_m3) == (8, 12.5, 25)
    assert ("미검토", "시험", "안내") in table.records


@pytest.mark.parametrize(("policy", "quantities"), [
    ({}, (None, "미검토", None, None, None, "미검토", None)),
    ({"C": .8}, (.8, "입력됨", 8, 25, None, "미검토", None)),
    ({"L": 1.25}, (None, "미검토", None, None, 1.25, "입력됨", 12.5)),
    ({"C": .8, "L": 1.25}, (.8, "입력됨", 8, 25, 1.25, "입력됨", 12.5)),
])
def test_independent_factor_inputs_and_cached_formulas(tmp_path, policy, quantities):
    live, data = export(tmp_path / "검토.xlsx",
                        [section(0, 1), section(10, -2), section(0, 1, route="B"), section(4, 1, route="B")],
                        quantity_policy=policy)
    values = list(data["토량 검토"].values)
    assert values[2][3] == "순토량(환산계수 미적용)\n절토 - 성토 (㎥)"
    assert "순토량(환산계수 미적용) = 절토 - 성토" in values[1][0]
    assert data["토량 검토"].column_dimensions["D"].width >= 30
    assert values[3] == ("CL1", 10, 20, -10, *quantities, "검토용")
    assert values[4][:4] == ("B", 8, 0, 8)
    live_sheet = live["토량 검토"]
    assert "'본표'!M5" in live_sheet["B4"].value and "'본표'!N7" in live_sheet["C5"].value
    assert "B4-C4" in live_sheet["D4"].value
    if "C" in policy:
        assert "B4*E4" in live_sheet["G4"].value and "C4/E4" in live_sheet["H4"].value
        assert data["토량 검토"]["H5"].value == 0
    if "L" in policy:
        assert "B4*I4" in live_sheet["K4"].value


def test_partial_route_or_zero_length_only_has_no_totals(tmp_path):
    live, data = export(tmp_path / "일부.xlsx", [
        section(0, 1), section(10, None), section(20, 1), section(30, 1),
        section(0, 1, "before", "B"), section(0, 1, "after", "B"), section(0, 1, route="C")],
        quantity_policy={"C": .8, "L": 1.1})
    assert data["본표"]["K7"].value == 20 and data["본표"]["M7"].value is None
    for book in (live, data):
        for row in list(book["토량 검토"].values)[3:]:
            assert row[1:4] == (None, None, None)
            assert row[6:8] == (None, None) and row[10:] == (None, "미산정")


def test_revision_trace_and_derived_points(tmp_path):
    selected = [{"alignment_id": "CL1", "start_id": "S0", "end_id": "S20"}]
    sections = apply_transitions((section(0, 1), section(20, -1)), selected)
    result = calculate(sections)
    project = {"name": "합성", "revision": "R1", "revision_kind": "improvement", "input_sha256": "a"*64,
               "accepted_transitions": selected}
    table = build_table(result, project, [])
    assert table.rows[1].is_transition and not table.rows[0].is_transition
    path = tmp_path / "개선판.xlsx"
    design_workbook.write_table(path, table)
    book = openpyxl.load_workbook(path, data_only=True)
    assert "보간" in book["본표"]["O5"].value
    assert book["원본 점"]["K8"].value == "보간"
    assert book["원본 점"]["K12"].value == 2
    assert {"improvement", "a"*64, "CL1 / S0 ~ S20"} <= {cell.value for cell in book["기준과 입력"]["C"]}
