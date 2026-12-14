"""단지 편집기에서 저장한 토적표에 본체·사면 산출 근거를 붙인다."""
from designcore.site_parts import KINDS, delta

FACES = {"single": "일반", "before": "직전", "after": "직후"}
NAMES = {"cut": "절토", "fill": "성토"}


def section(row):
    return f'{row["block_id"]}   {row["station_m"]:g} m   {FACES[row["face"]]}'


def amounts(item, field):
    source = item.get("row") or item["summary"]
    return [item["parts"][p][field] for p in ("body", "left", "right")] + [source[field]]


def append(book, review):
    fmt = dict(font_name="맑은 고딕", font_size=10, valign="vcenter")
    header = book.add_format(dict(fmt, bg_color="#16354B", font_color="#FFFFFF", bold=True))
    styles = [book.add_format(dict(fmt, bg_color=c, num_format='#,##0.000;[Red]-#,##0.000;0.000'))
              for c in ("#FFFFFF", "#E6F3F2")]

    def sheet(title, columns, sizes, records):
        ws = book.add_worksheet(title)
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)
        ws.freeze_panes(2, 2)
        ws.repeat_rows(0, 1)
        ws.hide_gridlines(2)
        ws.set_row(0, 26)
        ws.set_row(1, 22)
        ws.merge_range(0, 0, 0, len(columns)-1,
                       title+"    /    전폭 기준    ·    증감은 편집 전 대비    ·    빈칸은 해당 없음 또는 미산정", header)
        ws.write_row(1, 0, columns, header)
        for j, width in enumerate(sizes):
            ws.set_column(j, j, width)
        for i, record in enumerate(records, 2):
            ws.set_row(i, 19)
            ws.write_row(i, 0, record, styles[i % 2])
        ws.autofilter(1, 0, i, len(columns)-1)

    def summary():
        for name, block in review["blocks"].items():
            for k in KINDS:
                v = k+"_m3"
                yield [name, NAMES[k], block["summary"]["area_m2"], *amounts(block, v),
                       *(delta(block, v, p) for p in ("body", "left", "right", None)),
                       "산정" if block["summary"][v] is not None else "미산정"]

    def sections():
        for i, item in enumerate(review["rows"], 1):
            row = item["row"]
            for k in KINDS:
                a, v = k+"_m2", k+"_m3"
                yield [f"S{i:04}", section(row), NAMES[k], row["length_m"],
                       *amounts(item, a), delta(item, a), *amounts(item, v), delta(item, v),
                       " · ".join(filter(None, (item["status"], item["reason"])))]
        for item in review["removed"]:
            yield ["", section(item["row"])] + [None]*12 + ["원판만 · 삭제 또는 측선 변경"]

    sheet("블록별 토량", ["블록", "구분", "본체 평면 ㎡", "본체 ㎥", "좌 사면 ㎥", "우 사면 ㎥",
                     "전체 ㎥", "본체 증감 ㎥", "좌 증감 ㎥", "우 증감 ㎥", "전체 증감 ㎥", "상태"],
          [20, 9, 16]+[15]*8+[13], summary())
    columns = ["번호", "블록 · 측점 · 면", "공종", "거리 m"]
    for unit in (" ㎡", " ㎥"):
        columns.extend(p+unit for p in ("본체", "좌 사면", "우 사면", "전체", "증감"))
    sheet("단면별 본체와 사면", columns+["변경과 보류 사유"],
          [10, 26, 8, 11]+[12]*10+[42], sections())
