"""cross-sections가 저장한 DXF의 모델 공간을 PNG로 그린다. Qt와 CAD 설치가 필요 없다."""
from concurrent.futures import CancelledError
import csv
from dataclasses import dataclass
from functools import lru_cache
from math import cos, isfinite, radians, sin
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from ezdxf.addons import iterdxf
from ezdxf.lldxf.const import DXFError
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin

from .config import InputError
from .sheets import FRAME_COLOR, GROUND_COLOR, SHEET_COLOR


TITLES = {
    "section_plan": ("평면도", "Alignment plan"),
    "profile": ("종단면도", "Longitudinal profile"),
    "section_sheets": ("횡단면도", "Cross-section sheet"),
    "sections": ("횡단 지반선", "Cross sections"),
}
INK, MUTED, FRAME = "#173653", "#526e81", "#bacad5"
GROUND, FIELD, CENTER = "#007e76", "#ca4620", "#336bb5"
MEASURED, OVER, UNKNOWN = "#a02e87", "#d11827", "#737d86"
SURVEY = {"KPG_MEASURED": MEASURED, "KPG_OVER": OVER, "KPG_NO_DH": UNKNOWN}
MAX_BYTES = 64 * 1024**2
MAX_ENTITIES = 100_000
MAX_VERTICES = 300_000
MAX_LABELS = 4_000
AA = 2


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("도면 미리보기를 중단했습니다")


def _korean_font():
    # 한글 글꼴이 없을 때 사각형 기호를 한글로 잘못 표시하지 않는다.
    for name, index in ((os.environ.get("KPG_FONT_FILE"), 0),
                        ("malgun.ttf", 0), ("NotoSansCJK-Regular.ttc", 1),
                        ("NotoSansKR-Regular.ttf", 0), ("NanumGothic.ttf", 0),
                        ("AppleSDGothicNeo.ttc", 0), ("gulim.ttc", 0)):
        if not name:
            continue
        try:
            font = ImageFont.truetype(name, 24, index=index)
            if bytes(font.getmask("한")) != bytes(font.getmask("글")):
                return font.path, index
        except OSError:
            continue
    return None


@dataclass
class Element:
    kind: str
    layer: str
    points: list
    color: int
    height: float = 0
    text: str = ""
    align: str = ""
    angle: float = 0


def _read(path, cancel):
    """KPG가 쓰는 여섯 가지 도형만 변환한다. 뒤에 있는 장은 메모리에 올리지 않는다."""
    if path.is_symlink() or not path.is_file():
        raise InputError("생성된 일반 DXF 파일이 없습니다")
    size = path.stat().st_size
    if size > MAX_BYTES:
        raise InputError(f"파일 크기가 {MAX_BYTES // 1024**2} MB 한도를 넘었습니다")
    with path.open("rb") as stream:
        stream.seek(max(0, size - 128))
        if not stream.read().rstrip().endswith(b"EOF"):
            raise InputError("DXF 파일이 불완전합니다")
    elements = []
    vertices = labels = sections = sheets = 0
    first_sheet_right = None
    # sections.dxf는 기준선부터 한 단면이 시작되며 표고 눈금은 왼쪽으로 향한다.
    for i, e in enumerate(iterdxf.modelspace(path, errors="strict")):
        if i % 128 == 0:
            _check(cancel)
        kind, d = e.dxftype(), e.dxf
        if sheets > 1 and d.layer not in SURVEY:
            continue
        obj = Element(kind, d.layer, [], d.color)
        if kind == "LINE":
            if path.stem == "sections" and d.layer == "KPG_DATUM" and d.end.x > d.start.x:
                sections += 1
                if sections > 3:
                    break
            coords = [d.start, d.end]
        elif kind in ("POLYLINE", "LWPOLYLINE"):
            if path.stem == "section_sheets" and d.color == SHEET_COLOR and e.is_closed:
                sheets += 1
                if sheets > 1:
                    continue
            coords = list(e.points()) if kind == "POLYLINE" else e.get_points("xy")
            if coords and e.is_closed:
                coords.append(coords[0])
                if sheets == 1 and d.color == SHEET_COLOR:
                    first_sheet_right = max(p[0] for p in coords)
        elif kind == "CIRCLE":
            coords = [d.center]
            obj.height = d.radius
        elif kind == "POINT":
            coords = [d.location]
        elif kind == "TEXT":
            align, first, second = e.get_placement()
            coords = [first] if second is None else [first, second]
            obj.text, obj.align, obj.angle, obj.height = e.plain_text(), align.name, d.rotation, d.height
            labels += 1
            if len(obj.text) > 128 or not isfinite(obj.angle):
                raise InputError("글자 길이나 회전각이 표시 범위를 벗어납니다")
        else:
            raise InputError(f"지원하지 않는 도형 {kind}")
        obj.points = [(p[0], p[1]) for p in coords]
        # 실측 레이어는 모든 장을 만든 뒤 모델 공간 끝에 추가될 수도 있다.
        if first_sheet_right is not None and d.layer in SURVEY and obj.points:
            if min(x for x, _ in obj.points) > first_sheet_right:
                continue
        vertices += len(obj.points)
        if i >= MAX_ENTITIES or vertices > MAX_VERTICES or labels > MAX_LABELS:
            raise InputError(f"미리보기 한도 초과 (도형 {MAX_ENTITIES:,}, 꼭짓점 {MAX_VERTICES:,}, 문자 {MAX_LABELS:,})")
        if not obj.points or not 0 <= obj.height <= 1e9 or any(
                not abs(v) < 1e12 for p in obj.points for v in p):
            raise InputError("도형 좌표나 크기가 표시 범위를 벗어납니다")
        elements.append(obj)
    if not elements:
        raise InputError("표시할 도형이 없습니다")
    part = "첫 장" if sheets > 1 else "첫 3개 단면" if sections > 3 else "전체"
    return elements, part


def _style(obj):
    """레이어와 DXF 색상 번호에 따라 바탕선, 지반선, 실측선 순서로 겹친다."""
    if obj.kind == "TEXT":
        return 7, MEASURED if obj.layer == "KPG_MEASURED_TEXT" else INK, 0
    if obj.layer == "KPG_POINTS":
        return 0, "#8da8b8", 1
    if obj.layer in SURVEY:
        return 6 if obj.kind == "CIRCLE" else 5, SURVEY[obj.layer], 2
    if obj.layer == "KPG_CENTERLINE":
        return 4, FIELD, 4
    if obj.layer in ("KPG_CENTER", "KPG_SECTION_LINE"):
        return 2, CENTER, 3 if obj.layer == "KPG_SECTION_LINE" else 1
    if obj.layer == "KPG_GROUND" or obj.color == GROUND_COLOR and obj.kind != "LINE":
        return 3, GROUND, 4
    if obj.color == 7:
        return 4, FIELD, 2
    if obj.layer == "KPG_DATUM" or obj.color == FRAME_COLOR:
        return 1, MUTED, 2
    return 1, FRAME, 1


def _draw_text(image, obj, pos, scale, color, font, plan):
    """DXF 기준점(좌·중앙·우·폭 맞춤)을 유지하며 글자를 별도로 회전한다."""
    x, y = pos(obj.points[0])
    if not obj.text or x > image.width or y > image.height:
        return
    height = min(50, max(24 if plan else 10, round(obj.height * scale)))
    face = font(round(height * AA * 1.33))
    left, top, right, bottom = face.getbbox(obj.text)
    if right <= left or bottom <= top:
        return
    mask = Image.new("L", (right - left, bottom - top))
    ImageDraw.Draw(mask).text((-left, -top), obj.text, fill=255, font=face)
    if obj.align == "FIT":
        width = max(1, round(abs(pos(obj.points[1])[0] - x)))
        mask = mask.resize((min(width, image.width), height * AA), Image.Resampling.LANCZOS)
    dx = {"CENTER": 0, "RIGHT": -0.5}.get(obj.align, 0.5) * mask.width
    dy = 0 if obj.align == "MIDDLE_LEFT" else -mask.height * 0.5
    angle = radians(obj.angle)
    cx = x + cos(angle) * dx + sin(angle) * dy
    cy = y - sin(angle) * dx + cos(angle) * dy
    if obj.angle:
        mask = mask.rotate(obj.angle, expand=True, resample=Image.Resampling.BICUBIC)
    corner = round(cx - mask.width / 2), round(cy - mask.height / 2)
    image.paste(color, corner, mask)


def _plot(stem, data, part, font, cancel):
    x, y = zip(*(p for obj in data for p in obj.points))
    x0, x1, y0, y1 = min(x), max(x), min(y), max(y)
    plan = stem == "section_plan"
    if stem == "profile":
        # 긴 종단은 왼쪽 표 머리와 첫 측점들이 함께 읽히도록 시작 부분만 자른다.
        letters = [e.height for e in data if e.kind == "TEXT" and e.height]
        if letters and x1 - x0 > 160 * min(letters):
            x1 = x0 + 160 * min(letters)
            part = "시작 구간"
    width = 2400 if stem == "section_sheets" else 1800
    left, right = (100, 300) if plan else (75, 75)
    scale = min((width - left - right) / max(1e-6, x1 - x0), 2180 / max(1e-6, y1 - y0))
    height = max(640, round((y1 - y0) * scale) + 170)
    mid_x = (width + left - right) / 2

    def pos(point):
        return (round(AA * (mid_x + (point[0] - (x0 + x1) / 2) * scale)),
                round(AA * (height / 2 - (point[1] - (y0 + y1) / 2) * scale)))

    image = Image.new("RGB", (width * AA, height * AA), "white")
    draw = ImageDraw.Draw(image)
    for i, obj in enumerate(sorted(data, key=lambda item: _style(item)[0])):
        if i % 128 == 0:
            _check(cancel)
        _, color, weight = _style(obj)
        if obj.kind == "TEXT":
            _draw_text(image, obj, pos, scale, color, font, plan)
        elif obj.kind == "POINT":
            a, b = pos(obj.points[0])
            draw.rectangle((a, b, a + AA - 1, b + AA - 1), fill=color)
        elif obj.kind == "CIRCLE":
            a, b = pos(obj.points[0])
            r = min(width, max(4, round(obj.height * scale))) * AA
            fill = color if obj.layer in ("KPG_OVER", "KPG_NO_DH") else "white"
            draw.ellipse((a-r, b-r, a+r, b+r), fill, color, width=2 * AA)
        else:
            draw.line([pos(p) for p in obj.points], fill=color, width=weight * AA, joint="curve")
    return image.resize((width, height), Image.Resampling.LANCZOS), part


def _missing(folder, cancel):
    """CSV는 결측 안내에만 쓴다. 좌표, 글자, 선은 전부 DXF에서 읽는다."""
    result = {}
    for name, key in (("section_summary", "filled_bins"), ("profile", "elevation_m"),
                      ("measured_compare", "dh_m")):
        path = folder / f"{name}.csv"
        if not path.is_file() or path.is_symlink():
            continue
        try:
            if path.stat().st_size > MAX_BYTES:
                raise InputError("결측 확인 한도 초과")
            count = 0
            with path.open(encoding="utf-8-sig", newline="") as stream:
                for i, row in enumerate(csv.DictReader(stream)):
                    if i % 1024 == 0:
                        _check(cancel)
                    if key == "filled_bins":
                        count += int(row[key]) < int(row["total_bins"])
                    else:
                        count += not row[key]
            if count:
                result[name] = {"section_summary": f"빈 거리 칸이 있는 횡단 {count:,}개",
                                "profile": f"지반고 결측 {count:,}곳",
                                "measured_compare": f"높이 차 미산정 {count:,}점"}[name]
        except (OSError, ValueError, TypeError, KeyError, csv.Error):
            result[name] = f"{name}.csv 결측 여부 확인 불가"
    return result


def _page(path, data, part, face, missing, cancel):
    @lru_cache(maxsize=32)
    def font(size):
        if face:
            return ImageFont.truetype(face[0], size, index=face[1])
        return ImageFont.load_default(size=size)

    stem = path.stem
    plot, part = _plot(stem, data, part, font, cancel)
    title = TITLES[stem][0]
    warnings = []
    if stem == "section_plan":
        legend = [(FIELD, "중심선", "Alignment"), (CENTER, "횡단 위치", "Section lines")]
    elif stem == "profile":
        legend = [(GROUND, "지반선", "Ground"), (MUTED, "표고와 측점", "Elevation / station")]
        warnings.append(missing.get("profile"))
    else:
        legend = [(GROUND, "점군 지반선", "Point cloud")]
        warnings.append(missing.get("section_summary"))
        layers = {e.layer for e in data}
        if stem == "section_sheets":
            legend.append((FIELD, "중심 표시", "Section centre"))
            if any(e.text.startswith("EL:") for e in data):
                warnings.append("EL은 중심 지반고 결측 시의 기준 높이")
            if layers & SURVEY.keys():
                if "KPG_MEASURED" in layers:
                    legend.append((MEASURED, "실측", "Survey"))
                if "KPG_OVER" in layers:
                    legend.append((OVER, "검토 기준 초과", "Over tolerance"))
                if "KPG_NO_DH" in layers:
                    legend.append((UNKNOWN, "높이 차 미산정", "No difference available"))
                warnings.append(missing.get("measured_compare"))
        elif "KPG_MEASURED" in layers:
            title = "횡단 실측 대조"
            legend.append((MEASURED, "실측  ·  높이 차 = 점군 - 실측 (m)", "Survey / cloud - survey (m)"))
            warnings.append(missing.get("measured_compare"))
        else:
            warnings.append("표시 구간에 실측점 없음")
    title += "   ·   " + part
    english_part = {"전체": "Full view", "시작 구간": "Start only",
                    "첫 장": "First sheet", "첫 3개 단면": "First 3 sections"}[part]
    caption = title if face else f"{TITLES[stem][1]}   /   {english_part}"
    note = "   ·   ".join(x for x in warnings if x)
    w, h = plot.size
    page = Image.new("RGB", (w, h + 205), "white")
    page.paste(plot, (0, 132))
    draw = ImageDraw.Draw(page)
    draw.rectangle((0, 0, w, 7), fill=GROUND)
    draw.text((60, 75), caption, font=font(43), fill=INK, anchor="lm", stroke_width=1)
    right = w - 60
    for color, korean, english in reversed(legend):
        text = korean if face else english
        draw.text((right, 77), text, font=font(28), fill=INK, anchor="rm")
        right -= draw.textlength(text, font=font(28)) + 21
        draw.line((right - 46, 78, right, 78), fill=color, width=6)
        right -= 92
    for y in (130, h + 132):
        draw.line((60, y, w - 60, y), fill=FRAME, width=2)
    draw.text((60, h + 167), f"KPG    /    {path.name}", fill=MUTED, font=font(25), anchor="lm")
    if note:
        visible = "참고   ·   " + note if face else "See cad_preview.txt"
        draw.text((w - 60, h + 167), visible, font=font(24), fill=FIELD, anchor="rm")
    return page, title, note


def render(folder: Path, *, cancel=None, log=None) -> list[str]:
    """결과 폴더 안에 PNG와 cad_preview.txt를 기록하고 생성한 PNG 이름을 순서대로 반환한다."""
    _check(cancel)
    folder = Path(folder)
    if not folder.is_dir():
        raise InputError("횡단 결과가 있는 폴더를 지정하세요")
    names, lines = [], []

    def report(text):
        lines.append(text)
        if log:
            log(text)

    face = _korean_font()
    if face is None:
        report("한글 글꼴을 찾지 못했습니다. 제목을 영문으로 표시합니다. 맑은 고딕 또는 Noto Sans CJK KR을 설치하세요.")
    missing = _missing(folder, cancel)
    with TemporaryDirectory(dir=folder, prefix=".cad-preview-") as tmp:
        stage = Path(tmp)
        for stem in TITLES:
            _check(cancel)
            path = folder / f"{stem}.dxf"
            try:
                data, part = _read(path, cancel)
                page, title, note = _page(path, data, part, face, missing, cancel)
            except (DXFError, OSError, ValueError, OverflowError, IndexError, TypeError) as exc:
                report(f"{path.name} 미리보기 생략   ·   {exc}")
                continue
            _check(cancel)
            meta = PngImagePlugin.PngInfo()
            meta.add_itxt("Title", title)
            meta.add_itxt("Description", note)
            meta.add_text("Source", path.name)
            name = f"{stem}.png"
            page.save(stage / name, pnginfo=meta)
            names.append(name)
            report(f"{name}   ·   {title}" + (f"   ·   {note}" if note else ""))
        _check(cancel)
        summary = "cad_preview.txt"
        (stage / summary).write_text("\n".join(lines) + "\n", encoding="utf-8")
        for name in (*names, summary):
            (stage / name).replace(folder / name)
    return names
