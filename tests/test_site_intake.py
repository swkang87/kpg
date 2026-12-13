"""52-1·2. 원표 판, 구간 귀속, 저장값과 제출 근거를 공개 합성 자료로 검증한다."""
from zipfile import ZipFile

import pytest
import xlsxwriter
from openpyxl import load_workbook

from kpg import site_example, site_intake
from kpg.evidence import read_record

pytestmark = pytest.mark.unit


def simple(root, reverse=False, gap=False, override=False):
    x = root/"표.xlsx"
    with xlsxwriter.Workbook(x) as wb:
        for label in ("가", "나"):
            sheet = wb.add_worksheet(label)
            for i, (s, f, a, d, v) in enumerate(((0, "일반", 2, None, None), (10, "직전", 4, 10, 30),
                                            (10, "직후", 8, 0, 0), (15, "일반", 10, 5, 45))):
                sheet.write_row(i, 0, [s, f, a, d, None if gap and i == 3 else v])
                if override and i > 0 and i != 2:
                    sheet.write_formula(i, 4, f"=(C{i}+C{i+1})*D{i+1}/2", None, v)
    return dict(ledger=x.name, revision="R2", drawing_revision="R1",
                blocks=[dict(sheet=label, line=label, item="cut", first=1, last=4, station="A",
                             face="B", area="C", length="D", volume="E", reverse=reverse) for label in ("가", "나")])


@pytest.mark.parametrize("reverse", [False, True])
def test_distance_belongs_to_an_edge(tmp_path, reverse):
    spec = simple(tmp_path, reverse)
    folder, record = site_intake.run(spec, tmp_path, tmp_path)
    assert not record["ready"] and "판 불일치" in record["holds"][0]
    for k in (0, 4):
        rows = record["rows"][k:k+4]
        assert [r["length_m"] for r in rows] == [None]+([5, 0, 10] if reverse else [10, 0, 5])
        assert [r["volume_m3"] for r in rows] == [None]+([45, 0, 30] if reverse else [30, 0, 45])
        assert [r["face"] for r in rows] == ["single", "before", "after", "single"]
        assert rows[1]["source_cell"].endswith("E4" if reverse else "E2")
    assert (folder/"reference.csv").read_bytes().startswith(b"\xef\xbb\xbf")
    spec["correspondence"] = "판 대응 사유"
    assert not any("판 불일치" in s for s in site_intake.run(spec, tmp_path, tmp_path)[1]["holds"])


def test_missing_and_replaced_formula(tmp_path):
    spec = simple(tmp_path, gap=True)
    rec = site_intake.run(spec, tmp_path, tmp_path)[1]
    assert rec["rows"][3]["holds"] and rec["rows"][3]["volume_m3"] is None
    spec = simple(tmp_path, override=True)
    rec = site_intake.run(spec, tmp_path, tmp_path)[1]
    assert [i for i, row in enumerate(rec["rows"]) if row["holds"]] == [2, 6]
    assert "상수" in rec["rows"][2]["holds"][0]


def test_setting_full_precision_and_iteration(tmp_path):
    spec = simple(tmp_path)
    x = tmp_path/spec["ledger"]
    book = load_workbook(x)
    book.calculation.fullPrecision = False
    book.calculation.iterate = True
    book["가"]["C1"].value = 2.35
    book.save(x)
    rec = site_intake.run(spec, tmp_path, tmp_path)[1]
    assert rec["settings"]["notes"] == ["표시 정밀도 계산", "반복 계산"]
    assert rec["rows"][0]["area_m2"] == 2.35


def test_submitted_evidence_for_one_cell(tmp_path):
    after, rec = site_example.rehearse(tmp_path)
    root = after.parent
    first = root/read_record(root/"stages.json")["pending"]
    pending = read_record(first/"intake.json")
    assert not pending["ready"] and pending["settings"]["calcMode"] == "manual"
    assert not any(r["holds"] for r in pending["rows"][2:])
    field = pending["rows"][1]["fields"]["volume"]
    assert (field["saved"], field["recalculated"]) == (148, 150)
    assert rec["rows"][1]["volume_m3"] == 150 and rec["rows"][1]["delta_m3"] == 0
    assert not rec["field_approved"] and len(rec["sections"]) == 12
    assert site_intake.validate(after/"intake.json", after/"reference.csv")["ready"]
    with ZipFile(after/"검토표.xlsx") as z:
        assert b"<f>" not in z.read("xl/worksheets/sheet2.xml")
    spec = rec["spec"]
    spec["decisions"]["수량!G3"]["value"] = 151
    with pytest.raises(ValueError, match="하류"):
        site_intake.run(spec, tmp_path, root)
    (root/"submitted.txt").write_text("changed")
    with pytest.raises(ValueError, match="바뀌"):
        site_intake.validate(after/"intake.json", after/"reference.csv")


@pytest.mark.parametrize("change", ["repeat", "overlap", "out"])
def test_bad_mapping(tmp_path, change):
    spec = simple(tmp_path)
    block = spec["blocks"][1]
    block.update({"repeat": {"line": "가"}, "overlap": {"sheet": "가"}, "out": {"area": "A"}}[change])
    with pytest.raises(ValueError, match="중복"):
        site_intake.run(spec, tmp_path, tmp_path)


def test_repeat_and_link_to_original_inputs(tmp_path):
    from kpg import trial_protocol as trial, trial_register
    from kpg.design_task import _save
    after, record = site_example.rehearse(tmp_path)
    home = after.parent
    repeat, = home.glob("site-repeat-*/repeat.json")
    assert read_record(repeat)["matched"]
    db = home/"reg.db"
    trial_register.initialize(db, read_record(site_example.examples()/"trial_registry.json"))
    spec = dict(read_record(home/"trial_protocol.json"), intake=str(after/"intake.json"),
                sections="sections.json", section_limits=record["spec"]["section_limits"],
                reference=str(after/"reference.csv"))
    plan = home/"검토.json"
    _save(plan, spec)
    trial_id = trial.freeze(db, plan)["stream"]
    trial.submit(db, trial_id, record["files"]["result"]["path"])
    result = trial.unseal(db, trial_id, home)[1]
    assert not result["field_approved"] and len(result["sections"]) == 12
    _save(plan, dict(spec, mode="reproduction"))
    with pytest.raises(ValueError, match="합성 단지"):
        trial.freeze(db, plan)
    with pytest.raises(ValueError, match="설계 입력"):
        site_intake.repeat(after/"intake.json", home/"plan_view.json", home)
    (home/"submitted.txt").write_text("changed")
    with pytest.raises(ValueError, match="바뀌"):
        trial.unseal(db, trial_id, home)


def test_mapping_screen_and_both_profiles(tmp_path):
    from time import monotonic, sleep
    pytest.importorskip("PySide6")
    pytest.importorskip("qtawesome")
    from PySide6.QtWidgets import QApplication
    from kpg.site_intake_dialog import SiteIntakeDialog, _fill, PROOF

    app = QApplication.instance() or QApplication([])
    dlg = SiteIntakeDialog()
    dlg.show()
    dlg.edits["output"].setText(str(tmp_path))

    def finish():
        end = monotonic()+60
        while dlg.job and monotonic() < end:
            app.processEvents()
            sleep(.02)
        assert not dlg.job and dlg.tabs.currentIndex() == 1, dlg.status.text()

    try:
        dlg.example.click()
        finish()
        assert "보류 1행" in dlg.summary.text() and "148" in dlg.detail.text()
        assert [graph.section["station_m"] for _, _, graph in dlg.panels] == [10, 20]
        assert dlg.panels[0][2].shared_points == dlg.panels[1][2].shared_points
        assert not dlg.grab().isNull()
        dlg.tabs.setCurrentIndex(0)
        dlg.edits["submitted"].setText(str(dlg.folder.parent/"submitted.txt"))
        _fill(dlg.proof, PROOF, [dict(cell="수량!G3", value=150, reviewer="연습 확인", reason="제출표")])
        dlg.execute.click()
        finish()
        assert "보류 0행" in dlg.summary.text()
        dlg.table.selectRow(6)
        assert not dlg.panels[0][2].section
    finally:
        if dlg.job:
            dlg.job.wait()
        dlg.close()
