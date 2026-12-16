"""검산에 사용한 단면과 구간을 검토용 A4 PDF와 단면별 PNG로 저장한다."""
import sys
from PySide6.QtCore import QMarginsF, QRectF
from PySide6.QtGui import QImage, QPageSize, QPainter, QPdfWriter

from .design_task import _publish, _verify_inputs
from .road_review_page import _Page, _AMBER, _BLUE, _H, _INK, _MUTE, _NAVY, _RULE, _TEAL, _W
from .sheet_compare import first_offset, interval_title, neighbours, other_quantities, quantity_rows, read_at
from .sheet_plot import draw_plot


def needs_review(row):
    return row["status"] != "same" or row["interval_status"] in ("hold", "changed") or bool(row["issue"])


def comparison_font(page):
    font = page.p.font()
    families = ["Arial", "Liberation Sans", "DejaVu Sans"]
    if sys.platform == "win32":
        from PySide6.QtGui import QFontDatabase
        from .quality_pdf import _korean_family
        korean = QFontDatabase.families(QFontDatabase.WritingSystem.Korean)
        families.append(korean[0] if korean else _korean_family())
    font.setFamilies([*families, *font.families()])
    page.p.setFont(font)


def _chart(page, y, title, traces, trace, reading, *, detail=False):
    page.text(60, y, 1080, f"{title}    /    {trace.name}", 23, _NAVY, True)
    p = page.p
    p.save()
    p.translate(60, y+28)
    p.scale(1.5, 1.5)
    draw_plot(p, QRectF(0, 0, 720, 200), traces, trace, detail, reading=reading, paper=True)
    p.restore()
    text = (f"횡거리 {reading.offset:.6f} m     /     원선 {reading.level(reading.original)}"
            f"     수정선 {reading.level(reading.edited)}     표고차 {reading.difference()}")
    page.text(60, y+354, 1080, text, 19, _TEAL, True)


def _table(page, x, kind, title, row, prev):
    page.text(x, 1101, 518, f"{title}    /    도형 적분", 21, _TEAL, True)
    table = [("항목", "원판", "수정 사본", "증감"), *quantity_rows(row, prev, kind)]
    for i, cells in enumerate(table):
        top = 1128+49*i
        page.box(x, top, 525, 49, _NAVY if i == 0 else ("#eff4f6" if i%2 else "#f8fbfc"))
        for j, text in enumerate(cells):
            page.text(x+6+j*131, top+24, 119, text, 17, "white" if not i else _INK,
                      not i or not j, j > 0)
    page.text(x, 1350, 525, other_quantities(row, kind), 17, _MUTE)


def _draw(page, row, prev, profiles, report, source, page_no, count, picked):
    # 일부 CJK 글꼴은 Qt PDF에 전각 대체 숫자의 문자 매핑을 남기지 않는다.
    # 단면 번호와 수량은 복사할 수 있도록 숫자를 먼저 라틴 글꼴로 조판한다.
    comparison_font(page)
    sid = row["id"]
    state = {"same": "일치", "hold": "보류", "changed": "변경"}[row["status"]]
    if row["status"] == "same" and row["interval_status"] != "same":
        state = {"changed": "구간 영향", "hold": "구간 보류", "start": "일치"}[row["interval_status"]]
    heading = f'{sid}  ·  횡단 {row["sheet"]:03d}'
    if source:
        heading = f'발췌 {heading}    /    원 단면 {source["sheet_id"]}'
    page.box(0, 0, _W, 148, _NAVY)
    page.text(60, 40, 655, "관보   /   KPG    횡단면 검산    ·    검토용", 21, "#9ce6dd", True)
    page.text(705, 40, 435, heading, 18, "white", right=True)
    page.text(60, 101, 821, row["label"], 36, "white", True)
    page.text(874, 101, 266, state, 29, "white", True, True)
    page.line((625, 187), (673, 187), _BLUE, 3, True)
    page.text(684, 187, 110, "원선", 19, _BLUE, True)
    page.line((782, 187), (830, 187), _AMBER, 3)
    page.text(841, 187, 95, "수정선", 19, _AMBER, True)
    page.text(935, 187, 205, "회색   기준선", 18, _MUTE, right=True)
    traces = profiles.get(sid)
    if traces:
        trace, reading = picked or (traces[0], None)
        reading = reading or read_at(trace, first_offset(trace))
        _chart(page, 187, "전체 단면", traces, trace, reading)
        if trace.changed:
            # 화면에서 판독한 점이 변경부 밖이면 확대도에 표시하는 위치를 따로 명시한다.
            xs = [x for x, _ in trace.window()]
            mark = reading if min(xs) <= reading.offset <= max(xs) else read_at(trace, first_offset(trace))
            _chart(page, 606, "변경부 확대", traces, trace, mark, detail=True)
        elif prev and row["interval_status"] == "changed" and profiles.get(prev["id"]):
            lines = profiles[prev["id"]]
            other = lines[0]
            _chart(page, 606, "앞 단면    " + prev["label"], lines, other,
                   read_at(other, first_offset(other)), detail=other.changed)
        else:
            other = next(t for t in traces if t is not trace)
            _chart(page, 606, "같은 단면", traces, other,
                   read_at(other, first_offset(other)), detail=other.changed)
    else:
        page.box(60, 222, 1080, 740, "#f4f8fa")
        page.text(95, 551, 1000, "검산 보류    /    확인되지 않은 도형은 표시하지 않습니다.", 28, _AMBER, True)
        page.text(95, 611, 1000, row["issue"], 22, _INK)
    page.line((60, 998), (1140, 998), _RULE, 2)
    page.text(60, 1042, 1080, interval_title(row, prev), 23, _NAVY, True)
    _table(page, 60, "cut", "절토", row, prev)
    _table(page, 615, "fill", "성토", row, prev)
    note = row["issue"]
    if not note and row["interval_status"] == "changed":
        note = "현재 단면은 일치합니다. 앞 단면이 바뀌어 이 구간의 체적이 달라졌습니다."
    if not note and row["interval_status"] == "hold":
        note = "구간량을 검산할 수 없습니다. 앞 단면과 원 도서의 산정 상태를 확인하세요."
    page.box(60, 1390, 1080, 112, "#fff4e5")
    page.text(79, 1424, 1042, note or "선택한 단면의 도형과 수량이 일치합니다.", 19, _AMBER, True)
    message = "추가 미식별 객체가 있습니다. 비교표에서 핸들을 확인하세요." if report["unassigned_handles"] else (
        "세로 배율은 그림마다 다릅니다. 수량 증감은 반올림 전 값으로 계산했습니다.")
    page.text(79, 1468, 1042, message, 18, _INK)
    page.text(60, 1551, 1080, "검산 결과는 원 설계와 토적표 채택량에 자동 반영되지 않습니다. 전체 검토 사유는 비교표에서 확인하세요.", 18, _MUTE)
    page.line((60, 1594), (1140, 1594), _RULE, 2)
    page.text(60, 1639, 887, f'KPG {report["version"]}    /    발행 {report["manifest_id"][:12]}    /    사본 {report["drawing_sha256"][:12]}', 18, _MUTE)
    page.text(960, 1639, 180, f"{page_no}   /   {count}", 19, _TEAL, True, True)


def publish(folder, report, profiles, sources, inputs, *, sid=None, picked=None, picks=None):
    """한 단면 또는 변경·보류·영향 행을 원래 순서로 발행한다. 별도 입력을 다시 해석하지 않는다."""
    rows = report["rows"]
    index = {r["id"]: r for r in rows}
    previous = neighbours(rows)
    chosen = [index[sid]] if sid else [r for r in rows if needs_review(r)]
    if picks is not None:
        if not picks or sid or picked or not picks.keys() <= index.keys():
            raise ValueError("검토서에 담을 단면을 선택하세요.")
        chosen = [r for r in rows if r["id"] in picks]
        for key, selection in picks.items():
            if selection is None:
                if index[key]["status"] != "hold":
                    raise ValueError("비교선을 확인하세요.")
            elif (selection[0] not in profiles.get(key, ()) or
                  read_at(selection[0], selection[1].offset) != selection[1]):
                raise ValueError("담은 선과 횡거리를 다시 확인하세요.")
    if not chosen:
        raise ValueError("변경·보류 또는 영향 구간이 없습니다. 현재 단면을 선택하세요.")
    if picked and (not sid or picked[0] not in profiles.get(sid, ())):
        raise ValueError("선택한 단면의 비교선을 다시 확인하세요.")

    def pages():
        for n, row in enumerate(chosen, 1):
            key = row["id"]
            yield key, (row, index.get(previous.get(key)), profiles, report, sources.get(key),
                        n, len(chosen), picks[key] if picks is not None else picked)

    def build(target):
        _verify_inputs(inputs)
        render_pages(target, "KPG 횡단면 검산", pages(), _draw)
        _verify_inputs(inputs)
        return len(chosen)

    return _publish(folder, "review", build)


def render_pages(target, title, pages, draw):
    writer = QPdfWriter(str(target/"review.pdf"))
    writer.setPageSize(QPageSize(QPageSize.A4))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setResolution(180)
    writer.setTitle(title)
    with QPainter(writer) as pdf:
        if not pdf.isActive():
            raise OSError("검토용 PDF를 만들 수 없습니다.")
        for n, (key, args) in enumerate(pages, 1):
            if n > 1 and not writer.newPage():
                raise OSError("검토용 PDF에 다음 장을 만들 수 없습니다.")
            # 새 장을 시작해도 QPainter 변환이 남는다. 페이지별 좌표계를 독립시킨다.
            pdf.save()
            try:
                draw(_Page(pdf), *args)
            finally:
                pdf.restore()
            image = QImage(_W, _H, QImage.Format_RGB32)
            with QPainter(image) as painter:
                draw(_Page(painter), *args)
            if not image.save(str(target/f"{key}.png")):
                raise OSError("검토용 PNG를 저장할 수 없습니다.")
    del writer
