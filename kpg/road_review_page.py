"""설계판의 한 측점을 보존용 도서 밖에 한 장 PDF와 PNG로 내보낸다."""
import json
from pathlib import Path

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPageSize, QPainter, QPdfWriter, QPen

from .design_task import _file, _publish
from .design_views import _curve
from .editor_ledger import _quantities
from .report import sha256
from .road_link import check_edition, match_index, outside
from .road_review import current_heights, profile_pairs, same_section

_NAVY = "#133448"
_INK = "#193b4c"
_MUTE = "#476877"
_TEAL = "#007569"
_BLUE = "#2367ab"
_AMBER = "#ad4d21"
_GRAY = "#657784"
_RULE = "#cfdee5"
_W, _H = 1200, 1697


def _check(editor, report, index):
    if (editor._unsaved() or not editor.saved_report or editor.job or not editor.record
            or sha256(_file(editor.saved_folder/"history.json")) != editor.saved_digest):
        raise ValueError("현재 설계를 저장하고 도서를 다시 확인하세요.")
    check_edition(report, editor.saved_digest, editor.saved_report["revision"], editor.state.project)
    rows = editor.record["sections"]
    fields = ("station_id", "face", "station_m", "axis_station_m", "e_m", "n_m", "length_m",
              "ground_z_m", "design_z_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3")
    if len(rows) != len(report["stations"]) or any(
            a[k] != b[k] for a, b in zip(rows, report["stations"]) for k in fields):
        raise ValueError("도서와 편집기의 측점 또는 수량이 다릅니다.")
    ledger = editor.saved_report["ledger"]
    folder = editor.saved_folder/"output"
    for name in ("ledger.json", "ledger.xlsx"):
        if not ledger["path"] or sha256(_file(folder/name)) != ledger["files"].get(name):
            raise ValueError("저장한 토적표가 없거나 변경되었습니다. 새 판을 저장하세요.")
    recorded = json.loads((folder/"ledger.json").read_bytes())
    _quantities(recorded, editor.record)
    if any(a[k] != b[k] for a, b in zip(rows, recorded["rows"]) for k in ("cut_m2", "fill_m2")):
        raise ValueError("토적표와 설계판의 단면적이 다릅니다.")
    return report["stations"][match_index(report["stations"], rows[index])]


def _numbers(pages):
    return ", ".join(str(int(Path(s).stem.split("_")[-1].split("-")[-1])) for s in pages)


def _lines(editor, index):
    rows = editor.record["sections"]
    row = rows[index]
    comparison = editor.views._comparison
    field = editor.views.overlay_mode.currentData() == "reference"
    mode = "reference" if field else "before"
    project = editor.state.project
    route = project["alignment_id"]
    ref = list(profile_pairs(comparison, rows, route, mode))
    now = [current_heights(r, mode) for r in rows]
    title = "야장" if field else "편집 전"
    common = same_section(comparison.initial.get((row["station_m"], row["face"])), row)
    paths = comparison.at(row, route, mode, full_width=True)[1] if common else {}
    profile, section = [], []
    for n, role in enumerate(("ground", "design")):
        label = "지반" if n == 0 else "토공"
        level = "계획" if not field and n else label
        for old, values in ((True, ref), (False, now)):
            coords = [(r["station_m"], h[n]) for r, h in zip(rows, values)]
            if n and not field and all(z is not None for _, z in coords):
                source = editor.doc.initial.project if old else project
                coords = _curve(source.get("profile"), coords)
            prefix = (title if old else "현재") + " "
            color = ((_GRAY, _AMBER) if old else (_TEAL, _BLUE))[n]
            profile.append((prefix+level, coords, color, old))
            xy = paths.get("ref_"+role, ()) if old else row.get(role, ())
            section.append((prefix+label, xy or (), color, old))
    return profile, section, ref[index], now[index], title, common


class _Page:
    def __init__(self, painter, height=_H):
        self.p = painter
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(painter.device().width()/_W, painter.device().height()/height)
        self.box(0, 0, _W, height, "white")

    def box(self, x, y, w, h, color):
        self.p.fillRect(QRectF(x, y, w, h), QColor(color))

    def text(self, x, y, w, text, size=21, color=_INK, bold=False, right=False):
        p = self.p
        font = p.font()
        font.setPixelSize(size)
        font.setBold(bold)
        p.setFont(font)
        p.setPen(QColor(color))
        flags = Qt.AlignVCenter | (Qt.AlignRight if right else Qt.AlignLeft)
        p.drawText(QRectF(x, y-21, w, 44), flags, p.fontMetrics().elidedText(text, Qt.ElideRight, w))

    def line(self, a, b, color, width=1, dash=False):
        self.p.setPen(QPen(QColor(color), width, Qt.DashLine if dash else Qt.SolidLine))
        self.p.drawLine(QPointF(*a), QPointF(*b))

    def chart(self, top, name, legend, selected):
        self.text(60, top, 385, name, 26, _NAVY, True)
        for i, (label, points, color, dash) in enumerate(legend):
            step = min(182, 820//len(legend))
            left = min(428, 1156-step*len(legend)) + step*i
            self.line((left, top), (left+34, top), color, 4, dash)
            self.text(left+41, top, step-42, label, 17 if step < 182 else 19, color, True)
        valid = [(x, y) for _, pts, *_ in legend for x, y in pts if y is not None]
        if not valid:
            self.text(80, top+138, 850, "비교할 선이 없습니다.", 24, _AMBER)
            return
        xx, yy = zip(*valid)
        x0, y0 = min(xx), min(yy)
        dx, dy = max(max(xx)-x0, .1), max(max(yy)-y0, .1)
        if max(yy) == y0:
            y0 -= dy/2
        def xy(x, y):
            return 168+945*(x-x0)/dx, top+245-183*(y-y0)/dy
        for n in range(5):
            x, y = x0+n*dx/4, y0+n*dy/4
            u, v = xy(x, y)
            self.line((168, v), (1113, v), _RULE)
            self.line((u, top+62), (u, top+245), _RULE)
            self.text(42, v, 111, f"{y:.3f}", 17, _MUTE, right=True)
            self.text(u-42, top+270, 115, f"{x:.2f}", 17, _MUTE)
        if selected is not None and x0 <= selected <= max(xx):
            u, _ = xy(selected, y0)
            self.line((u, top+48), (u, top+247), _AMBER, 2, True)
        for _, points, color, dash in reversed(legend):
            prev = None
            for x, y in points:
                here = xy(x, y) if y is not None else None
                if prev and here:
                    self.line(prev, here, color, 3 if dash else 5, dash)
                if here and (not prev or x == selected):
                    self.box(here[0]-4, here[1]-4, 8, 8, color)
                prev = here

    def draw(self, editor, index, report, station):
        profile, section, before, after, source, common = _lines(editor, index)
        self.box(0, 0, _W, 160, _NAVY)
        self.text(60, 47, 730, "관보   /   KPG       도로 설계   ·   측점 검토용", 21, "#a1e6d7", True)
        self.text(746, 47, 393, report["revision"], 19, "white", right=True)
        self.text(60, 107, 650, station["sheet_label"], 38, "white", True)
        self.text(645, 107, 494, report["name"]+"  /  "+report["alignment_id"], 22, "white", right=True)
        pages = "     ".join(f"{name}  {_numbers(p)}장" for name, p in (
            ("평면", station["plan_pages"]), ("종단", station["profile_pages"]),
            ("횡단", [station["section_page"]])))
        self.text(60, 199, 636, pages, 21, _TEAL, True)
        self.text(688, 199, 452, f'표고 기준   {report["vertical_datum"]}', 19, _MUTE, right=True)
        self.chart(257, "종단    /    누가거리·표고  m", profile, station["station_m"])
        self.chart(601, "횡단    /    횡거리·표고  m", section, 0)
        def height(z):
            return "미확인" if z is None else f"{z:.3f}"
        label = "중심 토공고" if source == "야장" else "계획고"
        detail = "     ".join(f"{name}   {height(a)} → {height(b)} m" for name, a, b in
                             zip(("지반고", label), before, after))
        self.box(60, 913, 1080, 62, "#e6f4f1")
        self.text(78, 943, 1048, f"{source} → 현재     {detail}", 22, _TEAL, True)
        self.text(60, 1035, 1060, "토적표    /    편집 전 대비     ·     단면적 ㎡     구간과 합계 ㎥", 25, _NAVY, True)
        self.text(60, 1075, 1080, "노선의 같은 설계 원판과 비교합니다. 야장 중첩과 CAD 사본 검산은 토적표에 반영하지 않습니다.", 19, _MUTE)
        header = ["구분", "현재 절토", "절토 증감", "현재 성토", "성토 증감"]
        lines = [header]
        for item in editor.review.changes(index):
            def value(n):
                return "미산정" if n is None else f"{n:,.4f}"
            cut, fill = item.display()
            lines.append([item.label if not item.reason else item.label+" · "+item.reason,
                          value(item.new[0]), cut, value(item.new[1]), fill])
        for i, cells in enumerate(lines):
            y = 1111+56*i
            self.box(60, y, 1080, 56, _NAVY if not i else "#eff4f6" if i%2 else "#f9fbfc")
            for j, text in enumerate(cells):
                self.text(75 if not j else 380+189*(j-1), y+27, 299 if not j else 178, text,
                          20, "white" if not i else _TEAL if not j else _INK, not i or not j, j>0)
        msg = station.get("issue") or ("측선 위치 또는 방향 변경으로 단면 비교 보류" if not common else "")
        if not msg and any(n is None for n in (*before, *after)):
            msg = "대응 표고 결측 또는 중심 단차가 있어 일부 비교를 보류합니다."
        if not msg and (report.get("issues") or editor.saved_report["ledger"]["status"] == "review"):
            msg = "검토 사항이 있습니다. 도서의 검토 목록과 토적표 검산표를 확인하세요."
        self.text(60, 1490, 1080, msg or "표시값은 검토용입니다. 납품 전 지형과 공종 범위를 확인하세요.", 21, _AMBER, True)
        self.text(60, 1543, 1080, "그림의 세로 배율은 자동 조절됩니다. 원지반과 토공선을 겹쳐 보며 토량은 저장한 판의 철거 조건을 따릅니다.", 19, _MUTE)
        self.line((60, 1596), (1140, 1596), _RULE, 2)
        self.text(60, 1639, 785, f'기준판   {editor.saved_report["original_revision"]}     /     도서 입력   {report["source_sha256"][:12]}', 17, _MUTE)
        self.text(869, 1639, 271, "KPG     /     1  ·  1", 18, _TEAL, True, True)


def publish(parent, editor, index, report):
    outside(parent, editor.saved_folder)
    station = _check(editor, report, index)

    return save_page(parent, station["sheet_label"], lambda page: page.draw(editor, index, report, station))


def save_page(parent, name, draw):
    def build(folder):
        image = QImage(_W, _H, QImage.Format_RGB32)
        with QPainter(image) as painter:
            draw(_Page(painter))
        if not image.save(str(folder/"review.png")):
            raise OSError("비교 그림을 저장할 수 없습니다.")
        writer = QPdfWriter(str(folder/"review.pdf"))
        writer.setPageSize(QPageSize(QPageSize.A4))
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))
        writer.setResolution(180)
        with QPainter(writer) as painter:
            if not painter.isActive():
                raise OSError("비교표 PDF를 저장할 수 없습니다.")
            draw(_Page(painter))
        del writer
        return name

    return _publish(parent, "road-review", build)[0]
