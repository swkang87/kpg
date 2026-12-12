"""새 폴더에 납품 전 검수를 연습할 합성 원표와 DXF를 만든다."""
import argparse
import json
from pathlib import Path

import ezdxf
from xlsxwriter import Workbook


def create(folder: Path):
    folder.mkdir(parents=True, exist_ok=False)
    with Workbook(folder / "ledger.xlsx") as workbook:
        sheet = workbook.add_worksheet("연습")
        heading = workbook.add_format({"bold": True, "font_color": "white", "bg_color": "#006F73"})
        sheet.set_column(0, 3, 20)
        sheet.write_row(1, 0, ["측점 (m)", "거리 (m)", "절토 단면적 (㎡)", "절토량 (㎥)"], heading)
        sheet.write_row(2, 0, [0, 0, 1])
        sheet.write_row(3, 0, [8, 8, 3])
        sheet.write_row(4, 0, [20, 12, 4])
        sheet.write_formula("D4", "=ROUND((C3+C4)/2*B4,2)", None, 16)
        sheet.write_formula("D5", "=ROUND((C4+C5)/2*B5,2)", None, 42)
        sheet.write("A6", "기입분 합계")
        sheet.write_formula("D6", "=SUM(D4:D5)", None, 58)

    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    for layer in ("SECTION", "AREA"):
        doc.layers.add(layer)
    msp.add_lwpolyline([(0, 0), (4, 0), (4, 4), (1, 4), (0, 2)], close=True,
                       dxfattribs={"layer": "SECTION"})
    msp.add_text("3.75", height=0.4, dxfattribs={"layer": "AREA", "insert": (6, 2)})
    doc.saveas(folder / "drawing.dxf")
    key = dict(work_item="cut", material_class="soil")
    item = dict(**key, area="C", volume="D", digits=2, unit="m3", total="D6", total_digits=2)
    block = dict(sheet="연습", first=3, last=5, distance="B", stations=[0, 8, 20], items=[item])
    # 축척은 도면 단위당 실제 길이(m). 세로·가로가 다를 수 있다.
    spec = dict(scale_x=0.25, scale_y=1, boundary_layer="SECTION", bbox=[-1, -1, 5, 5],
                label_layer="AREA", label_bbox=[5, 1, 9, 3])
    cad = dict(**key, source="drawing.dxf", block=0, row=4, label_digits=2, spec=spec)
    project = dict(format="KPG-preflight/1", source="ledger.xlsx", blocks=[block], cad=[cad])
    target = folder / "preflight.json"
    target.write_text(json.dumps(project, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    print(create(parser.parse_args().folder))
