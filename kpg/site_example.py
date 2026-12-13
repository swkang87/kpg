"""설계 계산과 독립적인 합성 원표. 수식값 한 곳만 수동 계산으로 과거 값을 보존한다."""
import csv
from pathlib import Path
from uuid import uuid4
from shutil import copyfile
from xlsxwriter import Workbook

from . import design_site, site_intake
from .design_task import _save
from .evidence import read_record
from .trial_rehearsal import _sections


def examples():
    src = Path(__file__).resolve().parents[1]
    return (src.parent if src.name.lower() == "runtime" else src)/"examples/design"


def make(output):
    base = examples()
    folder = Path(output).resolve()/("단지 원표 연습 "+uuid4().hex[:10])
    folder.mkdir(parents=True)
    for name in ("trial_site.json", "trial_points.csv", "trial_protocol.json", "trial_reference.csv"):
        copyfile(base/name, folder/name)
    design = read_record(folder/"trial_site.json")
    plan = read_record(folder/"trial_protocol.json")
    _save(folder/"sections.json", _sections(plan["scope"], {k: design[k] for k in
          ("length_unit", "horizontal_crs", "vertical_datum")}))
    _save(folder/"plan_view.json", design["blocks"])
    with (folder/"trial_reference.csv").open(encoding="utf-8-sig") as stream:
        data = list(csv.DictReader(stream))
    blocks = []
    for original in (True, False):
        with Workbook(folder/("saved.xlsx" if original else "recalculated.xlsx")) as wb:
            if original:
                wb.set_calc_mode("manual")
            sheet = wb.add_worksheet("수량")
            sheet.set_column(0, 6, 16)
            sheet.write_row(0, 0, ["블록", "공종", "측점 m", "전후", "면적 ㎡", "거리 m", "구간량 ㎥"])
            for n, r in enumerate(data, 2):
                sheet.write_row(n-1, 0, [r["alignment_id"], r["item"], float(r["station_m"]),
                                         r["face"], float(r["area_m2"])])
                if not r["length_m"]:
                    if original:
                        blocks.append(dict(sheet="수량", line=r["alignment_id"], item=r["item"], first=n,
                                           last=n+5, station="C", face="D", area="E", length="F", volume="G"))
                    continue
                sheet.write_number(n-1, 5, float(r["length_m"]))
                sheet.write_formula(n-1, 6, f"=(E{n-1}+E{n})*F{n}/2", None,
                                    148 if original and n == 3 else float(r["volume_m3"]))
    (folder/"submitted.txt").write_text("공개 합성 제출본    북측 첫 구간 절토 150 m3", encoding="utf-8")
    calculated, _ = design_site.run(folder/"trial_site.json", folder)
    spec = dict(synthetic=True, section_limits=dict(endpoint_m=.001, direction_deg=.001, height_m=.01,
                                                     step_m=.01, area_m2=.01), ledger="saved.xlsx", recalculated="recalculated.xlsx", revision="R1",
                drawing_revision="R1", blocks=blocks, result=str(calculated.relative_to(folder)/"site.json"),
                evidence=dict(drawing="plan_view.json", survey="trial_reference.csv", sections="sections.json",
                              terrain="trial_points.csv", policy="trial_protocol.json"))
    _save(folder/"mapping.json", spec)
    return folder, spec


def rehearse(output):
    from .site_intake import repeat
    root, spec = make(output)
    before, pending = site_intake.run(spec, root, root)
    if pending["ready"] or sum(bool(r["holds"]) for r in pending["rows"]) != 1:
        raise ValueError("저장값과 재계산값이 다른 한 셀을 보류해야 합니다")
    spec = dict(spec, decisions={"수량!G3": dict(value=150, reviewer="합성 검토자", reason="제출본 첫 구간")},
                evidence=dict(spec["evidence"], submitted="submitted.txt"))
    _save(root/"resolved.json", spec)
    after, report = site_intake.run(spec, root, root)
    if not report["ready"] or any(r.get("delta_m3") not in (None, 0) for r in report["rows"]):
        raise ValueError("합성 원표와 계산량이 다릅니다")
    _save(root/"stages.json", dict(pending=before.name, resolved=after.name))
    repeat(after/"intake.json", root/"trial_site.json", root)
    return after, report
