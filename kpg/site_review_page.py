"""단지 편집기의 전폭 단면과 블록별 토량을 한 장에서 대조한다."""
from shutil import copyfile

from designcore.site_parts import delta

from .design_history import deliverables, restore_history
from .design_task import _file, _publish
from .mass_compare_page import _grid
from .report import sha256
from .road_link import outside
from .road_review_page import _NAVY, _TEAL, _BLUE, _AMBER, _MUTE
from .sheet_review_page import render_pages
from .site_review_book import amounts, section, NAMES


def fmt(x, sign=False):
    return "—" if x is None else f"{x:+,.3f}" if sign else f"{x:,.3f}"


def geometry(row, slope):
    line = row["design"]
    left, right = row["left_m"], row["right_m"]
    levels = dict(line)
    z1, z2 = levels[left], levels[right]
    grade = "폭 0 m" if right == left else f"횡경사 {(z2-z1)*100/(right-left):+.3f}%"
    edge = f"본체 좌 {left:.3f} / {z1:.3f}    우 {right:.3f} / {z2:.3f}    {grade}"
    if row["issue"]:
        return edge, row["issue"]+" · 지형 범위와 사면 조건 확인"
    if not slope:
        return edge, "수직 마감   ·   옹벽 구조와 기초 물량 제외"
    x, z = line[0]
    u, v = line[-1]
    return edge, f"사면 교점 좌 {x:.3f} / {z:.3f}    우 {u:.3f} / {v:.3f}"


def location(row):
    return (f'E {row["e_m"]:.3f}    N {row["n_m"]:.3f}     '
            f'우측 방향 ({row["right_e"]:.6f}, {row["right_n"]:.6f})')


def table(item, block):
    result = []
    for source, title, suffix in ((item, "단면 ㎡", "_m2"), (item, "구간 ㎥", "_m3"),
                                  (block, "블록 ㎥", "_m3")):
        for k, label in NAMES.items():
            field = k+suffix
            current = amounts(source, field)
            past = source["old"]
            previous = amounts(past, field)[-1] if past and (
                suffix == "_m2" or source is block or item["matched"]) else None
            result.append([title+"  "+label, *map(fmt, current),
                           fmt(previous), fmt(delta(source, field), True)])
    return result


COLUMNS = ["구분", "본체", "좌 사면", "우 사면", "현재 합계", "편집 전", "증감"]


def _draw(page, code, item, block, slope, revision, num, count, data):
    row = item["row"]
    old = item["old"] and item["old"]["row"]
    page.box(0, 0, 1200, 144, _NAVY)
    page.text(60, 38, 690, "관보   /   KPG     단지 횡단 및 토공량 대조    ·    검토용", 21, "#9ce6dd", True)
    page.text(790, 38, 350, f"{code}    /    {num} of {count}", 20, "white", right=True)
    page.text(60, 98, 700, section(row), 34, "white", True)
    page.text(760, 98, 380, item["status"], 22, "white", True, True)
    page.text(60, 184, 1080, location(row), 20, _MUTE)
    lines = [("현재 계획", row["design"], _AMBER, False), ("현재 지반", row["ground"], _TEAL, False)]
    if old and not old["issue"]:
        lines.append(("편집 전 계획", old["design"], _BLUE, True))
        if old["ground"] != row["ground"]:
            lines.append(("편집 전 지반", old["ground"], _MUTE, True))
    middle = data[-1]["offset_m"] if data[-1] else None
    page.chart(244, "횡거리 / 표고   (m)", lines, middle)
    for n, line in enumerate(geometry(row, slope)):
        page.text(60, 570+39*n, 1080, line, 20, _TEAL if not n else _MUTE, not n)
    start = item["start"]
    span = f'{start["station_m"]:g} → {row["station_m"]:g} m' if start else "블록 시작"
    page.text(60, 684, 1080, "전폭 수량    /    "+span, 26, _NAVY, True)
    _grid(page, 727, [COLUMNS]+table(item, block), [180]+[150]*6)
    from PySide6.QtCore import QRectF
    from .site_locator import caption, draw
    draw(page.p, QRectF(60, 1068, 1080, 202), row, data)
    page.text(60, 1296, 1080, caption(data[-1]), 20, _TEAL, True)
    for i, (key, name) in enumerate(NAMES.items()):
        changes = "     ".join(label+" "+fmt(delta(block, key+"_m3", part), True)
                               for label, part in (("본체", "body"), ("좌 사면", "left"), ("우 사면", "right")))
        page.text(60, 1334+38*i, 1080, f"블록 {name} 증감 (㎥)     {changes}", 20, _NAVY)
    page.text(60, 1415, 1080, item["reason"] or "—  해당 없음, 미산정 또는 비교 범위가 다름", 20, _AMBER, True)
    page.text(60, 1454, 1080, "본체와 사면은 지반과 계획면 사이의 토공입니다. 옹벽 구조물과 기초는 별도입니다.", 20, _MUTE)
    page.text(60, 1493, 1080, "종횡단의 가로·세로 배율은 서로 다릅니다. 길이는 도면에서 재지 마세요.", 20, _MUTE)
    page.box(60, 1528, 1080, 2, "#b6cdd4")
    page.text(60, 1575, 1080, "저장판   "+revision, 20, _NAVY, True)
    page.text(60, 1620, 1080, "ledger.xlsx    /    단면별 본체와 사면    /    "+code, 19, _MUTE)


def publish(parent, editor, review, selected):
    from designcore.site_parts import compare

    root = editor.saved_folder
    outside(parent, root)
    if (not selected or not root or editor._unsaved() or editor.job or
            sha256(_file(root/"history.json")) != editor.saved_digest):
        raise ValueError("단면을 선택하고 현재 설계판을 먼저 저장하세요.")
    doc, state, record, _, report = restore_history(root/"history.json")
    if (report != editor.saved_report or
            compare(doc.baseline, record) != review):
        raise ValueError("검토 화면과 저장판이 다릅니다. 저장판을 다시 여세요.")
    sources = deliverables(root, True)
    from openpyxl import load_workbook
    book = load_workbook(root/"output"/"ledger.xlsx", read_only=True, data_only=True)
    try:
        if "단면별 본체와 사면" not in book.sheetnames:
            raise ValueError("이전 양식입니다. 새 판을 저장한 뒤 검토서를 묶어 주세요.")
    finally:
        book.close()
    from .site_profile import Profiles
    profiles = Profiles(doc, state.project)
    slopes = {b["id"]: b.get("slope") for b in state.project["blocks"]}
    rows = review["rows"]
    indices = sorted(set(selected), key=lambda i: (rows[i]["row"]["block_id"],
                                                  rows[i]["row"]["station_m"], i))
    pages = []
    for num, i in enumerate(indices, 1):
        item = rows[i]
        name = item["row"]["block_id"]
        code = f"S{i+1:04}"
        pages.append((code, (code, item, review["blocks"][name], slopes[name],
                             report["revision"], num, len(indices), profiles.at(item["row"]))))

    def build(folder):
        render_pages(folder, "KPG 단지 횡단 대조", pages, _draw)
        for path in sources:
            if sha256(copyfile(path, folder/path.name)) != sha256(path):
                raise ValueError("성과품 복사 중 파일이 변경되었습니다.")
        deliverables(root, True)
        if sha256(root/"history.json") != editor.saved_digest:
            raise ValueError("저장판이 변경되었습니다.")
    return _publish(parent, "site-review", build)[0]
