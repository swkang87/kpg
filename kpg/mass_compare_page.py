"""도서에 선택한 단면을 모아 발행 순서로 출력한다."""
import re

from . import mass_comparison as compare
from .design_task import _publish
from .road_drawing_changes import _pages
from .road_link import outside
from .road_review_page import _NAVY, _INK, _MUTE, _TEAL, _BLUE, _AMBER, _RULE
from .sheet_compare import read_at
from .sheet_review_page import _chart, render_pages


def _grid(page, y, rows, widths):
    for i, row in enumerate(rows):
        top = y+42*i
        page.box(60, top, 1080, 42, _NAVY if not i else "#edf4f7" if i % 2 else "#f9fafb")
        x = 60
        for j, (value, width) in enumerate(zip(row, widths, strict=True)):
            page.text(x+6, top+20, width-12, value, 17, "white" if not i else _TEAL if not j else _INK,
                      not i or not j, j > 0)
            x += width


def _draw(page, report, station, prev, lines, trace, reading, status, n, count):
    font = page.p.font()
    font.setFamilies(["Arial", "Liberation Sans", "DejaVu Sans", *font.families()])
    page.p.setFont(font)
    page.box(0, 0, 1200, 144, _NAVY)
    page.text(60, 38, 595, "관보    /    KPG    당초·변경 횡단 대조    ·    검토용", 21, "#9ce6dd", True)
    page.text(631, 38, 509, station["sheet_id"]+"    /    "+_pages(station), 19, "white", right=True)
    page.text(60, 98, 810, station["sheet_label"]+"   /   "+station["ledger"]["template"], 34, "white", True)
    page.text(885, 98, 255, status, 28, "white", True, True)
    page.text(650, 178, 212, "당초   파란 점선", 19, _BLUE, True, True)
    page.text(885, 178, 255, "변경   주황 실선", 19, _AMBER, True, True)
    if trace:
        _chart(page, 178, "같은 측선", lines, trace, reading)
    else:
        page.text(60, 347, 1080, "같은 위치와 방향의 당초 측선이 없습니다. 변경판 수량만 표시합니다.", 24, _AMBER)
    page.line((60, 566), (1140, 566), _RULE, 2)
    page.text(60, 601, 1080, "공종별   /   당초 → 변경     ·     같으면 한 값만 표시", 23, _NAVY, True)
    _grid(page, 633, [("공종", "산출 ㎡", "자동 ㎡", "수동 ㎡", "채택 ㎡", "앞 구간 ㎥"),
                      *compare.materials(station)], [93, 251, 171, 171, 183, 211])
    title = (f'{prev["sheet_label"]} → {station["sheet_label"]}    /    {station["length_m"]:g} m'
             if prev else "시점    /    앞 구간 없음")
    page.text(60, 927, 1080, title, 23, _NAVY, True)
    _grid(page, 960, [("포함 범위", "당초", "변경", "증감"),
                      *((name, compare.number(a), compare.number(b), compare.delta(a,b))
                        for name, a, b in compare.quantities(station, prev))], [300, 260, 260, 260])
    page.box(60, 1356, 1080, 180, "#e8f6f3")
    page.text(76, 1384, 1048, "   /   ".join(compare.findings(station, prev)), 19, _TEAL, True)
    old = station.get("previous", {}).get("ledger", {})
    page.text(76, 1425, 1048, "당초 사유    "+(old.get("note", "미확인") or "없음"), 18)
    page.text(76, 1466, 1048, "변경 사유    "+(station["ledger"]["note"] or "없음"), 18)
    page.text(76, 1507, 1048, "구조물    "+compare.structures(station)+"     /     산출 도면과 출력 축척은 별도 확인", 18, _MUTE)
    page.text(60, 1576, 1080, "구간은 이 측점에서 끝납니다. 전체 수치·사유는 토적표와 두 판의 도서를 확인하세요.", 18, _MUTE)
    page.line((60, 1607), (1140, 1607), _RULE, 2)
    page.text(60, 1643, 886, f'KPG {report["version"]}     /     {report["previous_revision"]} → {report["revision"]}', 18, _MUTE)
    page.text(951, 1643, 189, f"{n}   /   {count}", 19, _TEAL, True, True)


def publish(folder, editor, edition, picks):
    """선택 정보에는 단면 ID와 선 종류·횡거리만 받는다. 값은 원 도서에서 다시 읽는다."""
    outside(folder, editor.saved_folder, edition.path.parent)

    def check():
        editor.verify_source()
        data = edition.read()
        editor.verify_book(data)
        return data

    report = check()
    rows = report["stations"]
    selected = [i for i,r in enumerate(rows) if r["sheet_id"] in picks]
    if not selected or len(selected) != len(picks) or not report.get("previous_revision"):
        raise ValueError("대조할 단면과 이전 판을 확인하세요.")
    status = {r["sheet_id"]:r["status"] for r in report["changes"]}

    def pages():
        for n, i in enumerate(selected, 1):
            row = rows[i]
            key = row["sheet_id"]
            if not re.fullmatch(r"S[0-9]+", key):
                raise ValueError("단면 번호를 확인하세요.")
            lines = compare.traces(row)
            role, x = picks[key]
            trace = next((t for t in lines if t.role == role), None)
            if not trace and (lines or role):
                raise ValueError("대조할 선을 확인하세요.")
            reading = read_at(trace, x) if trace else None
            yield key, (report, row, rows[i-1] if i else None, lines, trace, reading,
                        status.get(key, "측점 대조"), n, len(selected))

    def build(target):
        render_pages(target, "KPG 당초·변경 횡단 대조", pages(), _draw)
        check()
        return len(selected)
    return _publish(folder, "comparison", build)
