"""지형이 빈 도로에서 산정한 구간만 따로 보여 준다. 빠진 구간을 잇거나 전체 수량으로 합치지 않는다."""
from itertools import pairwise
from math import fsum

from xlsxwriter import Workbook

from . import ground_quality, terrain_span

NOTICE = "부분 산정 · 전체 수량 아님"


def _held(row):
    return terrain_span.blocked(row) or row["cut_m3"] is None or row["fill_m3"] is None


def _reason(a, b):
    parts = [f"{ground_quality.station(r)} {r['issue'].split(' - ')[0]}" for r in (a, b) if r["issue"]]
    if not parts:
        span = b.get("terrain_span", {})
        area = span.get("missing_m2")
        parts.append("측점 사이 지형 결측" + (f" {area:.2f} ㎡" if area else "")
                     + (f" ({span['reason']})" if span.get("reason") else ""))
    return " / ".join(parts)


def _between(a, b, key):
    """양 끝 단면만으로 구한 참고량. 사이 지형을 확인하지 못했으므로 소계에 넣지 않는다."""
    if a["issue"] or b["issue"] or a[key] is None or b[key] is None:
        return None
    return (a[key]+b[key])/2*b["length_m"]


def intervals(rows):
    for a, b in pairwise(rows):
        if not b["length_m"]:
            continue
        held = _held(b)
        yield dict(start_label=ground_quality.station(a), end_label=ground_quality.station(b), start_m=a["station_m"], end_m=b["station_m"],
                   length_m=b["length_m"], held=held, reason=_reason(a, b) if held else "",
                   reference_cut_m3=_between(a, b, "cut_m2") if held else None,
                   reference_fill_m3=_between(a, b, "fill_m2") if held else None)


def summary(rows):
    spans = list(intervals(rows))
    used = [r for r in rows if r["length_m"] and not _held(r)]
    return dict(notice=NOTICE, length_m=fsum(s["length_m"] for s in spans),
                covered_m=fsum(r["length_m"] for r in used),
                subtotal_cut_m3=fsum(r["cut_m3"] for r in used), subtotal_fill_m3=fsum(r["fill_m3"] for r in used),
                missing_stations=[ground_quality.station(r) for r in rows if r["issue"]],
                gaps=[s for s in spans if s["held"]])


def write(path, project, rows, warning=""):
    """전체 토적표와 다른 파일 이름을 쓰고, 전체 합계 칸에는 숫자를 넣지 않는다."""
    data = summary(rows)
    spans = {(s["start_m"], s["end_m"]): s for s in intervals(rows)}
    output = path.open("xb")
    try:
        with output, Workbook(output, {"strings_to_formulas": False, "strings_to_urls": False}) as book:
            _write(book, project, rows, warning, data, spans)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def _write(book, project, rows, warning, data, spans):
    base = dict(font_name="맑은 고딕", font_size=10, valign="vcenter", border=1, border_color="#C9D5DC")

    def style(**kw):
        return book.add_format(base | kw)

    title = style(font_size=15, bold=True, font_color="white", bg_color="#A8281E")
    head = style(bold=True, font_color="white", bg_color="#12334A", align="center", text_wrap=True)
    label, text = style(bold=True, bg_color="#EEF3F6"), style(text_wrap=True)
    number, metre = style(num_format="#,##0.000"), style(num_format="#,##0.000")
    total = style(num_format="#,##0.000", bold=True, bg_color="#FFF3D6")
    hold = style(bold=True, font_color="#A8281E", bg_color="#FBE3DF", align="center", text_wrap=True)
    reason = style(font_color="#A8281E", bg_color="#FBE3DF", text_wrap=True)
    faint = style(num_format="#,##0.000", italic=True, font_color="#8A6A66", bg_color="#FBE3DF")

    def sheet(name, widths, columns, first):
        ws = book.add_worksheet(name)
        ws.hide_gridlines(2)
        ws.set_landscape()
        ws.set_paper(9)
        ws.fit_to_pages(1, 0)
        ws.set_header(f"&C&\"맑은 고딕,Bold\"{NOTICE}")
        for i, (width, value) in enumerate(zip(widths, columns, strict=True)):
            ws.set_column(i, i, width)
            ws.write_string(first, i, value, head)
        ws.set_row(first, 34)
        ws.repeat_rows(first)
        ws.freeze_panes(first+1, 1)
        heading = f"부분 토적표   /   전체 수량이 아닙니다   /   {project['name']}   {project['revision']}"
        ws.merge_range(0, 0, 0, len(widths)-1, heading, title)
        ws.set_row(0, 30)
        return ws

    top = 7
    first, end = top+1, top+len(rows)
    ws = sheet("산정 구간", [17, 12, 11, 12, 12, 13, 13, 15, 15, 58],
               ["측점", "누가거리\n(m)", "구간거리\n(m)", "절토 면적\n(㎡)", "성토 면적\n(㎡)", "구간 절토\n(㎥)",
                "구간 성토\n(㎥)", "참고 절토\n(소계 제외)", "참고 성토\n(소계 제외)", "확인 사항"], top)
    ws.write_string(1, 0, "전체 절토", label)
    ws.write_string(1, 1, "미산정", hold)
    ws.write_string(2, 0, "전체 성토", label)
    ws.write_string(2, 1, "미산정", hold)
    share = data["covered_m"]/data["length_m"]*100 if data["length_m"] else 0.
    for row, name, value in (
            (3, "산정 연장", f"{data['covered_m']:,.3f} m / 전체 {data['length_m']:,.3f} m ({share:.1f}%)"),
            (4, "빠진 구간", f"{len(data['gaps'])}곳. '빠진 구간' 시트에 위치와 이유가 있습니다."),
            (5, "지형", warning or "추가 표시 없음")):
        ws.write_string(row, 0, name, label)
        ws.merge_range(row, 1, row, 9, value, text)
    ws.merge_range(1, 2, 2, 9, "빠진 구간이 있어 전체 수량을 내지 않았습니다. 아래 소계는 산정한 구간만 더한 값입니다. "
                               "빠진 구간의 앞뒤 단면을 이어서 계산하지 않았습니다.", reason)
    previous = None
    for r, row in enumerate(rows, first):
        n = r+1
        ws.write_string(r, 0, ground_quality.station(row), label)
        ws.write_number(r, 1, row["station_m"], metre)
        for c, key in ((3, "cut_m2"), (4, "fill_m2")):
            if row["issue"] or row[key] is None:
                ws.write_string(r, c, "미산정", hold)
            else:
                ws.write_number(r, c, row[key], number)
        notes = [row["issue"]] if row["issue"] else []
        if row.get("ground_note"):
            notes.append(row["ground_note"])
        gap = None
        if row["length_m"] is None:
            for c in (2, 5, 6, 7, 8):
                ws.write_blank(r, c, None, text)
        else:
            ws.write_number(r, 2, row["length_m"], metre)
            gap = spans.get((previous["station_m"], row["station_m"]))
            gap = gap if gap and gap["held"] else None
            for c, area, key in ((5, "D", "cut"), (6, "E", "fill")):
                if gap:
                    ws.write_string(r, c, "빠짐", hold)
                    value = gap[f"reference_{key}_m3"]
                    if value is None:
                        ws.write_string(r, c+2, "없음", hold)
                    else:
                        ws.write_number(r, c+2, value, faint)
                else:
                    ws.write_formula(r, c, f"=({area}{n-1}+{area}{n})/2*C{n}", number, row[key+"_m3"] or 0.)
                    ws.write_blank(r, c+2, None, text)
            if gap:
                notes.insert(0, f"앞 구간 빠짐. {gap['reason']}")
        ws.write_string(r, 9, "\n".join(dict.fromkeys(notes)), reason if notes else text)
        lines = sum(1+len(s)//40 for s in notes)
        ws.set_row(r, max(20, 15*lines+4))
        previous = row
    ws.merge_range(end+1, 0, end+1, 4, "산정한 구간만 더한 소계 (전체 수량 아님)", total)
    ws.write_formula(end+1, 5, f"=SUM(F{first+1}:F{end+1})", total, data["subtotal_cut_m3"])
    ws.write_formula(end+1, 6, f"=SUM(G{first+1}:G{end+1})", total, data["subtotal_fill_m3"])
    ws.merge_range(end+1, 7, end+1, 9, "참고량은 양 끝 단면만으로 구한 값입니다. 소계에 더하지 않았습니다.", text)

    ws = sheet("빠진 구간", [18, 18, 13, 16, 16, 70],
               ["시작 측점", "끝 측점", "거리\n(m)", "참고 절토\n(㎥)", "참고 성토\n(㎥)", "빠진 이유"], 1)
    for r, gap in enumerate(data["gaps"], 2):
        ws.write_string(r, 0, gap["start_label"], label)
        ws.write_string(r, 1, gap["end_label"], label)
        ws.write_number(r, 2, gap["length_m"], metre)
        for c, key in ((3, "reference_cut_m3"), (4, "reference_fill_m3")):
            if gap[key] is None:
                ws.write_string(r, c, "없음", hold)
            else:
                ws.write_number(r, c, gap[key], faint)
        ws.write_string(r, 5, gap["reason"], reason)
        ws.set_row(r, 32)
    notes = ground_quality.lines(rows)
    if notes:
        start = len(data["gaps"])+3
        ws.merge_range(start, 0, start, 5, "산정했지만 원본 점군과 대조할 단면", head)
        for r, line in enumerate(notes, start+1):
            ws.merge_range(r, 0, r, 5, line, reason)
