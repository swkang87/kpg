"""단지 원표 정리 결과. 외부에서 읽은 수식 문자는 실행되지 않도록 값으로만 기록한다."""
from xlsxwriter import Workbook

from .trial_limits import ITEMS


def write(path, record):
    with Workbook(path, {"strings_to_formulas": False, "strings_to_urls": False}) as wb:
        title = wb.add_format(dict(font_color="white", bg_color="#17364D", bold=True, font_size=14,
                                   valign="vcenter", indent=1))
        head = wb.add_format(dict(bg_color="#08716B", font_color="white", bold=True, valign="vcenter"))
        note = wb.add_format(dict(font_color="#184361", bg_color="#E6F0F8", valign="vcenter", text_wrap=True))
        held = wb.add_format(dict(font_color="#883817", bg_color="#FFF0DE", valign="vcenter", text_wrap=True))
        styles = [[wb.add_format(dict(bg_color=bg, font_color="#17364D", valign="vcenter",
                                      text_wrap=True, num_format=fmt)) for fmt in ("General", "#,##0.000")]
                  for bg in ("#FFFFFF", "#EFF5F9")]

        def table(name, heading, cols, widths, rows):
            ws = wb.add_worksheet(name)
            ws.hide_gridlines(2)
            ws.set_landscape()
            ws.set_paper(8)
            ws.fit_to_pages(1, 0)
            ws.repeat_rows(0, 2)
            ws.freeze_panes(3, 2)
            end = len(cols)-1
            ws.merge_range(0, 0, 0, end, "KPG    /    "+heading, title)
            ws.set_row(0, 32)
            ws.merge_range(1, 0, 1, end, "  ·  ".join(record["holds"]) or "입력 대조 완료    /    담당자 검토 전",
                           held if record["holds"] else note)
            ws.set_row(1, 30)
            ws.write_row(2, 0, cols, head)
            ws.set_row(2, 26)
            for i, width in enumerate(widths):
                ws.set_column(i, i, width)
            for j, row in enumerate(rows, 3):
                ws.set_row(j, 36)
                for i, value in enumerate(row):
                    style = styles[j%2][type(value) in (int, float)]
                    ws.write(j, i, value, held if i == end and value else style)
            ws.autofilter(2, 0, len(rows)+2, end)

        rows = record["rows"]
        table("단면 대조", "단지 원표와 설계 수량",
              ["블록", "공종", "측점 m", "전후", "원표 근거", "면적 ㎡", "거리 m", "원표 ㎥", "설계 ㎥", "차이 ㎥", "확인 사항"],
              [17, 12, 12, 12, 23, 13, 13, 13, 13, 13, 40],
              [[r["alignment_id"], ITEMS[r["item"]], r["station_m"], r["face"], r["source_cell"], r["area_m2"],
                r["length_m"], r["volume_m3"], r.get("kpg_m3"), r.get("delta_m3"), " / ".join(r["holds"])] for r in rows])
        table("셀 근거", "기입값과 재계산 사본",
              ["원표 위치", "항목", "저장값", "재계산", "채택값", "선택 근거", "원수식", "함수", "검토자와 근거", "확인 사항"],
              [21, 14, 12, 12, 12, 23, 30, 19, 25, 32],
              [[v["cell"], key, v["saved"], v["recalculated"], v["selected"], v["basis"], v["formula"],
                ", ".join(v["functions"]), " / ".join(str(v["decision"][k]) for k in ("reviewer", "reason"))
                if v["decision"] else None, " / ".join(v["alerts"])] for row in rows for key, v in row["fields"].items()])
        meta = record["conversion"]
        data = [["원표 판", record["spec"]["revision"], "원도 판", record["spec"]["drawing_revision"]],
                ["계산 설정", record["settings_source"], "원표", " / ".join(record["settings"]["notes"])],
                ["변환", meta["converter"], "버전", meta["converter_version"]]]
        data += [[key, entry["path"], entry["sha256"], None] for key, entry in record["files"].items()]
        table("판과 근거", "입력 이력", ["항목", "파일 또는 근거", "SHA-256 또는 항목", "비고"], [21, 62, 73, 30], data)
