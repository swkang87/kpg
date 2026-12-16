"""공종별 토적표의 수량 근거와 전후 구간을 같은 측선의 그림으로 확인한다."""
from designcore.road_materials import ITEMS
from .road_drawing_changes import _pages
from .road_link import outside
from .road_review_page import save_page, _NAVY, _INK, _MUTE, _TEAL, _BLUE, _AMBER, _RULE


def legend(row, previous=None):
    items = [("토공선", row["design"], _BLUE, False),
             ("입력 지반" if row.get("ground_level") else "원지반", row["ground"], _TEAL, False)]
    if list(map(tuple, row["stripped"])) != list(map(tuple, row["ground"])):
        items.append(("철거 후", row["stripped"], "#966000", True))
    for name, color, points in zip(("리핑암", "발파암"), ("#af542a", "#82387f"), row["rock_lines"]):
        items.append((name, points, color, False))
    if previous:
        items.insert(0, ("이전 토공", previous["design"], "#596775", True))
    return items


def material_rows(row):
    for key, name in ITEMS.items():
        yield (name, row["raw_m2"][key], row["auto_m2"][key], row["manual_m2"].get(key),
               row["area_m2"][key], row["volume_m3"][key])


def _table(page, y, rows, widths):
    for i, cells in enumerate(rows):
        top = y+49*i
        page.box(60, top, 1080, 49, _NAVY if not i else "#eaf3f6" if i % 2 else "#f7fafb")
        x = 60
        for j, (cell, width) in enumerate(zip(cells, widths, strict=True)):
            color = "white" if not i else _TEAL if not j else _INK
            if cell is None:
                cell = "—"
            if not isinstance(cell, str):
                cell = f"{cell:,.4f}"
            page.text(x+10, top+23, width-20, cell, 19, color, not i or not j, j>0)
            x += width


def _draw(page, rows, index, report):
    row, station = rows[index], report["stations"][index]
    d = station["ledger"]
    old = station.get("previous")
    page.box(0, 0, 1200, 156, _NAVY)
    page.text(60, 42, 650, "관보   /   KPG     공종별 토적표     ·     측점 검토용", 22, "#9ce6dd", True)
    page.text(60, 105, 650, station["sheet_label"] + "    /    " + row["template"], 34, "white", True)
    page.text(710, 42, 430, report["name"], 20, "white", right=True)
    page.text(672, 106, 468, _pages(station), 20, "white", right=True)
    page.text(60, 200, 650, f'GH  {row["ground_z_m"]:.3f} m       FH  {row["design_z_m"]:.3f} m', 23, _TEAL, True)
    page.text(650, 200, 490, "대조 번호   "+report["section_id"][:10].upper(), 19, _MUTE, right=True)
    page.chart(259, "횡거리 · 표고  m", legend(row, old), 0)
    page.text(60, 595, 1080, f'도형 적분     절토 {d["geometry_cut_m2"]:,.4f} ㎡     성토 {d["geometry_fill_m2"]:,.4f} ㎡'
              + f'       /       철거 {row["waste_m2"]:.4f} ㎡', 22, _BLUE, True)
    _table(page, 638, [("공종", "산출 ㎡", "자동 ㎡", "수동 ㎡", "채택 ㎡", "구간 ㎥"),
                      *material_rows(row)], [150, 186, 186, 186, 186, 186])
    page.text(60, 975, 1080, "수동란의 — 는 자동 적용입니다. 구간은 이 측점에서 끝나며 공제 후 물량을 표시합니다.", 20, _MUTE)
    title = report.get("previous_revision", "이전 판 미지정") + "    →    " + report["revision"]
    page.text(60, 1050, 1080, "변경 전후     /     " + title, 24, _NAVY, True)
    values = [("구분", "이전", "현재", "증감")]

    def add(name, ref, value):
        delta = None if ref is None or value is None else f"{value-ref:+,.4f}"
        values.append((name, ref, value, delta))

    for kind, name in (("cut_m2", "채택 절토 ㎡"), ("fill_m2", "채택 성토 ㎡")):
        add(name, (old or {}).get(kind), row[kind])
    for j, other in enumerate(report["stations"][index:index+2]):
        previous = other.get("previous") or {}
        if not other["length_m"]:
            continue
        label = "앞" if j == 0 else "뒤"
        for kind, name in (("cut_m3", "절토"), ("fill_m3", "성토")):
            add(f'{label} 구간 {other["length_m"]:g} m  ·  {name} ㎥', previous.get(kind), other[kind])
        add(label+" 구간 끝  ·  환산 누계 ㎥", other["previous_cumulative_m3"], other["cumulative_m3"])
    _table(page, 1092, values, [390, 230, 230, 230])
    notes = [*row["warnings"], row["note"]]
    if row["cumulative_m3"] is None:
        notes.insert(0, "환산계수 미검토")
    if report["previous_sha256"] and not old:
        notes.insert(0, "동일 측선 대조 보류")
    page.text(60, 1571, 1080, "   /   ".join(filter(None, notes)) or "적용 기준과 원자료는 별도로 확인하세요.", 21, _AMBER, True)
    page.line((60, 1609), (1140, 1609), _RULE, 2)
    page.text(60, 1643, 1000, "횡단 그림은 비교용으로 축척이 조정됩니다. 실측은 도면의 가로·세로 축척을 따르세요.", 19, _MUTE)


def publish(parent, editor, index, report):
    outside(parent, editor.saved_folder, editor.edition.path.parent)
    editor.verify_source()
    editor.verify_book(report)
    return save_page(parent, report["stations"][index]["sheet_label"],
                     lambda page: _draw(page, editor.model.rows, index, report))
