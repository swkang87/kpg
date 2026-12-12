"""토적표의 계산식과 재계산 없는 뷰어가 읽는 수량을 따로 대조한다."""
from dataclasses import replace

import openpyxl
import pytest

from designcore.model import Point, Section
from designcore.quantity import calculate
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
    assert data.sheetnames == ["본표", "전환점 검산", "기준과 입력", "원본 점"]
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
