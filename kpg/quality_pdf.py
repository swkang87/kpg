"""A4 품질보고서. 전체 행은 CSV, 종이 보고서는 누락·큰 잔차부터 표시한다."""
import json
import os
from pathlib import Path
import subprocess
import sys

from .config import InputError
from .quality_inputs import check


INK, MUTED, TEAL, RUST = "#152f40", "#496473", "#087568", "#a63b1e"
PALE, RULE = "#edf5f5", "#dee8e9"


def _num(value, digits=4):
    return "-" if value is None else f"{value:,.{digits}f}"


def _limits(s):
    return "   /   ".join(label + " " + (f"{s[key]:.6g} m" if s[key] else "미지정")
                         for key, label in (("horizontal", "수평"), ("vertical", "높이 절댓값")))


class _Page:
    def __init__(self, painter, family, summary):
        self.p = painter
        self.family = family
        self.s = summary

    def rect(self, x, y, w, h, color):
        from PySide6.QtGui import QColor
        from PySide6.QtCore import QRectF

        self.p.fillRect(QRectF(x, y, w, h), QColor(color))

    def text(self, x, y, w, text, size=14, color=INK, bold=False, right=False):
        from PySide6.QtGui import QColor, QFont
        from PySide6.QtCore import Qt, QRectF

        font = QFont(self.family)
        # Noto CJK의 숫자 대체 글리프는 PDF에서 복사할 때 누락될 수 있다.
        font.setStyleStrategy(QFont.StyleStrategy.PreferNoShaping)
        font.setPixelSize(size)
        font.setBold(bold)
        self.p.setFont(font)
        self.p.setPen(QColor(color))
        metric = self.p.fontMetrics()
        line = " ".join(str(text).split())
        while size > 11 and metric.horizontalAdvance(line) > w - 2:
            size -= 1
            font.setPixelSize(size)
            self.p.setFont(font)
            metric = self.p.fontMetrics()
        line = metric.elidedText(line, Qt.TextElideMode.ElideRight, int(w - 2))
        align = Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
        self.p.drawText(QRectF(x, y, w, size+10), align | Qt.AlignmentFlag.AlignVCenter, line)

    def heading(self, y, title, note=""):
        self.rect(45, y+5, 4, 20, TEAL)
        self.text(58, y, 370, title, 18, INK, True)
        self.text(426, y+3, 322, note, 12, MUTED, right=True)

    def table(self, y, labels, widths, rows, *, height=32, left=1):
        for i, row in enumerate([labels, *rows]):
            self.rect(45, y, 704, height, INK if not i else ("#f0f5f7" if i % 2 else "#ffffff"))
            x = 45
            for col, (value, w) in enumerate(zip(row, widths, strict=True)):
                self.text(x+7, y+(height-23)/2, w-14, value, 13, "#ffffff" if not i else INK,
                          not i or col == 0, col >= left)
                x += w
            y += height
        self.rect(45, y, 704, 1, RULE)

    def frame(self, number, title, detail):
        s = self.s
        self.rect(0, 0, 794, 8, TEAL)
        self.text(45, 31, 350, "KPG    /    관보 드론 사진측량", 15, TEAL, True)
        badge = "합성 실습용   ·   실측 검증 아님" if s["synthetic"] else f"ODX {s['odx_version']}   ·   {s['test']} 시험"
        self.text(380, 31, 370, badge, 14, RUST if s["synthetic"] else MUTED, True, True)
        self.rect(45, 70, 704, 1, RULE)
        self.text(45, 90, 704, title, 30, INK, True)
        self.text(45, 138, 704, detail, 14, MUTED)
        self.rect(45, 1040, 704, 1, RULE)
        digest = s["files"]["odx_report.json"][:16]
        self.text(45, 1054, 560, f"ODX {s['odx_version']}   /   {s['test']} 시험     ·     odx_report.json   SHA-256   {digest}...", 12, MUTED)
        self.text(620, 1052, 128, f"{number:02d}   /   {4 if 'reference' in s else 3:02d}", 14, TEAL, True, True)

    def scores(self, y, entries):
        self.table(y, ["구분", "점 수", "동", "북", "높이", "수평", "3차원"], [146, 73, 97, 97, 97, 97, 97], [
            [name, f"{r['with_error']}/{r['points']}",
             *(_num(r[f"rmse_{x}_m"]) for x in ("e", "n", "h", "horizontal", "3d"))]
            for name, r in entries], height=39)

    def overview(self, points):
        s = self.s
        a, c = s["alignment"], s["check"]
        test = "A   기준점만 사용" if s["test"] == "A" else "B   기준점과 사진 RTK 사용"
        pair = "짝 검증 기록 있음" if s["paired"] else "짝 검증 기록 없음"
        self.frame(1, "사진측량 품질보고서", f"{test}     /     점군·특징점 high     /     지면 분류 요청     /     {pair}")
        for i, (label, value) in enumerate([
                ("사진 정렬 / 입력", f"{a['aligned']:,} / {a['initial']:,}"),
                ("검사점 수평 RMSE  (m)", _num(c["rmse_horizontal_m"])),
                ("검사점 높이 RMSE  (m)", _num(c["rmse_h_m"]))]):
            x = 45 + 239*i
            self.rect(x, 188, 226, 102, PALE)
            self.text(x+16, 201, 196, label, 14, MUTED)
            self.text(x+16, 231, 196, value, 26, TEAL, True)

        self.heading(328, "역할별 평균제곱근오차", "산출점 / 전체점     ·     단위 m")
        self.scores(369, [("독립 검사점", c), ("기준점 GCP", s["gcp"])])
        self.text(45, 499, 704, "기준점은 번들조정에 사용했습니다. 검사용으로 분리한 점만 독립 오차 비교에 사용합니다.", 14, MUTED)
        self.text(45, 525, 704, "검사점 평균 오차    " + "    ".join(
            label + " " + _num(c[f"mean_{axis}_m"]) + " m" for axis, label in zip("enh", ("동", "북", "높이"))), 14)
        self.heading(587, "검사점별 허용 오차 비교", s["status"])
        self.text(45, 624, 704, _limits(s), 15, TEAL, True)
        rows = sorted((p for p in points if p["role"] == "checkpoint"),
                      key=lambda p: max(p["horizontal_m"], abs(p["error_h_m"])), reverse=True)[:6]
        if rows:
            top = max(.0001, max(max(r["horizontal_m"], abs(r["error_h_m"])) for r in rows))
            self.text(45, 656, 360, f"오차가 큰 순서로 {len(rows)}점 표시", 12, MUTED)
            self.text(431, 656, 152, "수평 (m)", 12, TEAL, True, True)
            self.text(590, 656, 158, "높이 절댓값 (m)", 12, RUST, True, True)
            for i, r in enumerate(rows):
                y = 690 + i*34
                self.text(45, y, 170, r["point"], 13, INK, True)
                for j, (v, color) in enumerate(((r["horizontal_m"], TEAL), (abs(r["error_h_m"]), RUST))):
                    self.rect(218, y+5+j*8, 252, 6, RULE)
                    self.rect(218, y+5+j*8, 252*v/top, 6, color)
                    self.text(474+j*165, y, 109, _num(v), 13, color, True, True)
        else:
            self.text(45, 690, 704, "독립 검사점이 없어 정확도를 판단할 수 없습니다.", 17, RUST, True)
        self.rect(45, 918, 704, 94, PALE)
        note = "합성 입력으로 검수 절차만 연습합니다. 실측 정확도 근거로 사용할 수 없습니다." if s["synthetic"] else (
            "현장 판정 전에 검사점 독립성, 좌표계, 높이 기준과 실측 횡단을 확인하세요.")
        self.text(59, 933, 674, note, 14, RUST, True)
        self.text(59, 967, 674, "허용값은 각 점에 적용합니다. RMSE는 초과한 점까지 포함한 통계입니다.", 14, MUTED)

    def point_page(self, points, candidates):
        self.frame(2, "점별 오차와 검토 후보", "오차는 삼각측량 결과에서 기준 좌표를 뺀 값입니다. 높이의 양수는 결과가 더 높다는 뜻입니다.")
        rows = sorted(points, key=lambda p: (p["role"] != "checkpoint", not p["exceeded"], p["point"]))[:13]
        self.heading(186, "독립 검사점과 기준점", f"{len(points):,}점 중 {len(rows)}점   ·   단위 m")
        self.table(227, ["점명", "역할", "동", "북", "높이", "수평", "사용/입력", "초과 항목"],
                   [142, 65, 76, 76, 76, 76, 86, 107], [
            [p["point"], "검사" if p["role"] == "checkpoint" else "기준",
             *(_num(p[k]) for k in ("error_e_m", "error_n_m", "error_h_m", "horizontal_m")),
             f"{_num(p['used_marks'], 0)}/{p['imported_marks']}", p["exceeded"] or "-"] for p in rows], height=29)
        y = 276 + len(rows)*29
        self.text(45, y, 704, "검사점과 초과 항목부터 표시합니다. 전체 점별 오차와 누락 사유는 quality_points.csv에서 확인하세요.", 13, MUTED)
        self.heading(y+46, "검토 후보와 ODX 경고", f"전체 {len(candidates):,}건    ·    quality_candidates.csv")
        shown = candidates[:min(12, (996-y-92)//30-1)]
        self.table(y+90, ["구분", "점명 또는 사진명", "확인할 사항"], [108, 235, 361], [
            [r["category"], "  ".join((r["point"], r["image"])).strip() or "-", r["reason"]] for r in shown
        ] or [["-", "-", "검토 후보가 없습니다"]], left=3, height=30)
        self.text(45, 999, 704, "사용 수만으로 제외한 사진을 특정할 수 없습니다. 후보를 자동으로 삭제하거나 보정하지 않습니다.", 13, MUTED)

    def photos(self, photos, marks):
        s, a = self.s, self.s["alignment"]
        self.frame(3, "사진 정렬과 마킹 대응", f"사용 {a['usable']:,}장   /   재구성 입력 {a['initial']:,}장   /   정렬 {a['aligned']:,}장   /   사용 대비 누락 {a['missing']:,}장")
        self.heading(186, "사진별 확인", a["evidence"])
        rows = sorted(photos, key=lambda p: (p["alignment"] != "누락", -(p["max_px"] or 0)))[:8]
        self.table(225, ["사진명", "정렬", "기준", "검사", "잔차 수", "최대 px", "후보 수"],
                   [220, 109, 64, 64, 78, 87, 82], [
            [r["image"], r["alignment"], r["gcp"], r["check"], r["residuals"], _num(r["max_px"], 2), r["flagged"]]
            for r in rows], height=30)
        y = 275 + 30*len(rows)
        reason = next((r["evidence"] for r in rows if r["evidence"]), None)
        self.text(45, y, 704, ("관련 로그   " + reason if reason else
                  "정렬 통계만으로 개별 누락 원인을 단정할 수 없습니다. 추가 단서는 quality_photos.csv에 기록합니다."), 13, MUTED)
        self.heading(y+44, "재투영 잔차가 큰 관측", f"입력 {s['marks']:,}개   /   잔차 {s['residuals']:,}개   /   후보 {s['flagged_marks']:,}개")
        n = min(12, (928-y-80)//30-1)
        items = sorted(marks, key=lambda r: -(r.get("residual_px") or 0))[:n]
        self.table(y+83, ["점명", "사진명", "x 잔차", "y 잔차", "크기 px"],
                   [165, 232, 100, 100, 107], [
            [r["point"], r["image"], _num(r.get("residual_x_px"), 3), _num(r.get("residual_y_px"), 3),
             _num(r.get("residual_px"), 3)] for r in items], height=30)
        c = s["check"]
        self.text(45, 938, 704, f"재투영 좌표에서 마킹 좌표를 뺀 검사점 잔차 평균    x {_num(c['mean_residual_x_px'], 3)} px    y {_num(c['mean_residual_y_px'], 3)} px", 13)
        self.text(45, 968, 704, "2 px 이상 또는 분포 대비 큰 관측, 중복 픽셀, 입력 대응 차이 등을 검토하세요.", 13, MUTED)
        self.text(45, 996, 704, "사진·관측 표는 일부만 표시합니다. 전체 대응은 quality_photos.csv와 quality_marks.csv를 확인하세요.", 13, MUTED)

    def compare(self, rows):
        self.frame(4, "외부 결과와 독립 검사점 대조",
                   f"동일 점명 {len(rows)}점   /   외부 {self.s['reference_kind']} 입력   /   공통 국소 동·북·상 축   /   단위 m")
        self.heading(186, "검사점 평균제곱근오차", "기준점 제외")
        self.scores(226, [("ODX", self.s["check"]), ("외부 결과", self.s["reference"])])
        self.heading(388, "점별 수평 오차와 높이 오차", "수평 오차 변화가 큰 순서로 최대 15점")
        self.table(431, ["점명", "ODX 수평", "외부 수평", "수평 차이", "ODX 높이", "외부 높이"],
                   [159, 109, 109, 109, 109, 109], [
            [r["point"], *(_num(r[k]) for k in ("odx_horizontal_m", "horizontal_m", "delta_horizontal_m",
                                                "odx_error_h_m", "error_h_m"))]
            for r in sorted(rows, key=lambda r: -abs(r["delta_horizontal_m"]))[:15]], height=30)
        self.text(45, 937, 704, "수평 차이는 외부 결과에서 ODX의 수평 오차 크기를 뺀 값입니다. 높이는 부호가 있는 오차입니다.", 13)
        self.text(45, 968, 704, "높이 기준·지오이드·검사점의 독립성은 자동으로 확인할 수 없습니다. 원자료에서 대조하세요.", 13, RUST)
        self.text(45, 996, 704, "전체 점의 성분별 오차와 차이는 quality_reference.csv에 있습니다.", 13, MUTED)


def _korean_family():
    from PySide6.QtGui import QFontDatabase, QRawFont

    custom = os.environ.get("KPG_FONT_FILE")
    # Windows의 인쇄용 Qt 하위 프로세스에서 시스템 글꼴 목록이 비어 있을 수 있다.
    if not custom and sys.platform == "win32" and not QFontDatabase.families(QFontDatabase.WritingSystem.Korean):
        font = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "malgun.ttf"
        if font.is_file():
            custom = str(font)
    if custom:
        raw = QRawFont(custom, 16.)
        if raw.isValid() and all(raw.supportsCharacter(ord(c)) for c in "한글"):
            key = QFontDatabase.addApplicationFont(custom)
            if key >= 0:
                names = QFontDatabase.applicationFontFamilies(key)
                if names:
                    return names[0]
        raise InputError("KPG_FONT_FILE에 지정한 한글 글꼴을 읽지 못했습니다")
    available = QFontDatabase.families(QFontDatabase.WritingSystem.Korean)
    preferred = ("Malgun Gothic", "맑은 고딕", "Noto Sans CJK KR", "Noto Sans KR", "Apple SD Gothic Neo")
    if not available:
        raise InputError("PDF용 한글 글꼴이 없습니다. 맑은 고딕 또는 Noto Sans CJK KR을 설치하세요")
    return next((f for f in preferred if f in available), available[0])


def _paint(path, payload, cancel):
    from PySide6.QtCore import QMarginsF
    from PySide6.QtGui import QImage, QPageSize, QPainter, QPdfWriter

    s, points, marks, photos, candidates, comparison = payload
    family = _korean_family()
    writer = QPdfWriter(str(path))
    writer.setResolution(144)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(0, 0, 0, 0))
    writer.setTitle("KPG 사진측량 품질보고서" + (" (합성 실습용)" if s["synthetic"] else ""))
    writer.setCreator("KPG")
    painter = QPainter()
    if not painter.begin(writer):
        raise InputError("품질보고서 PDF를 열 수 없습니다")
    try:
        painter.scale(writer.width()/794, writer.height()/1123)
        page = _Page(painter, family, s)
        pages = [(page.overview, (points,)), (page.point_page, (points, candidates)), (page.photos, (photos, marks))]
        if comparison:
            pages.append((page.compare, (comparison,)))
        for i, (render, args) in enumerate(pages):
            check(cancel)
            if i and not writer.newPage():
                raise InputError("품질보고서 페이지를 작성할 수 없습니다")
            render(*args)
    finally:
        painter.end()
    check(cancel)
    preview = QImage(1191, 1685, QImage.Format.Format_RGB32)
    if preview.isNull() or not painter.begin(preview):
        raise InputError("품질보고서 미리보기를 그릴 수 없습니다")
    try:
        painter.scale(preview.width()/794, preview.height()/1123)
        page.rect(0, 0, 794, 1123, "#ffffff")
        page.overview(points)
    finally:
        painter.end()
    if not preview.save(str(path.with_suffix(".png")), "PNG"):
        raise InputError("품질보고서 미리보기를 저장할 수 없습니다")


def publish(path, summary, points, marks, photos, candidates, comparison, cancel):
    """GUI 작업 스레드는 기존 앱을 쓴다. Qt가 없는 CLI·작업 스레드에서는 별도 프로세스에 앱을 만든다."""
    try:
        from PySide6.QtGui import QGuiApplication
    except ImportError as exc:
        raise InputError("품질 PDF 작성에는 requirements-desktop.txt의 PySide6가 필요합니다") from exc
    payload = (summary, points, marks, photos, candidates, comparison)
    check(cancel)
    if isinstance(QGuiApplication.instance(), QGuiApplication):
        _paint(path, payload, cancel)
    else:
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}
        cmd = [sys.executable, "-m", "kpg.quality_pdf", str(path.absolute())]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True,
                              cwd=Path(__file__).resolve().parents[1],
                              encoding="utf-8", errors="replace") as worker:
            try:
                message = json.dumps(payload, ensure_ascii=False, allow_nan=False)
                while True:
                    check(cancel)
                    try:
                        _, error = worker.communicate(message, timeout=.25)
                        break
                    except subprocess.TimeoutExpired:
                        message = None
            finally:
                if worker.poll() is None:
                    worker.kill()
            if worker.returncode:
                raise InputError("품질 PDF 작성 실패. " + error[-600:].strip())
    check(cancel)
    with path.open("rb") as stream:
        stream.seek(max(0, path.stat().st_size-128))
        if b"%%EOF" not in stream.read():
            raise InputError("품질 PDF 저장에 실패했습니다. 디스크 공간을 확인하세요")


if __name__ == "__main__":
    from PySide6.QtGui import QGuiApplication

    app = QGuiApplication(["KPG"])
    try:
        _paint(Path(sys.argv[1]), json.load(sys.stdin), None)
    except InputError as exc:
        sys.exit(str(exc))
