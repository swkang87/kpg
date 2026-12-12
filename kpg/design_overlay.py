"""기준 야장과 생성 단면의 공통 횡거리에서 표고와 단면적을 대조한다."""
from collections import Counter
from functools import lru_cache
from math import fsum
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory

import ezdxf
from PIL import Image, ImageDraw, ImageFont

from designcore.fieldbook import parse_fieldbook
from designcore.geometry import Span, _line, _split
from designcore.model import Point

from .cad_preview import _korean_font
from .report import write_csv


_ROLES = ("ground", "design")
_FACE = {"single": "일반", "before": "직전", "after": "직후"}
_STYLE = {
    "ref_ground": ("기준 지반", 30, "#D38026"),
    "ground": ("생성 지반", 3, "#147751"),
    "ref_design": ("기준 토공", 6, "#B2589D"),
    "design": ("생성 토공", 5, "#1C60AE"),
}
_FIELDS = (
    "alignment_id", "station_m", "face", "status", "reference_station_id", "station_id", "road_issue", "ground_source",
    *(f"{role}_{field}" for role in _ROLES for field in (
        "status", "ref_width_m", "road_width_m", "left_m", "right_m", "width_m",
        "mean_dz_m", "max_abs_dz_m", "peak_offset_m", "peak_side", "abs_area_m2")),
    "area_status", "area_left_m", "area_right_m", "area_width_m",
    "ref_cut_m2", "ref_fill_m2", "road_cut_m2", "road_fill_m2",
    "delta_cut_m2", "delta_fill_m2",
)


def _common(*lines):
    return max(line[0].left for line in lines), min(line[-1].right for line in lines)


def _clip(line, left, right):
    return [Span(a, b, span.height(a), span.height(b)) for span in line
            if (a := max(span.left, left)) < (b := min(span.right, right))]


def _pair(road, ref):
    data = {}
    if road:
        data["road_width_m"] = float(road[-1].right - road[0].left)
    if ref:
        data["ref_width_m"] = float(ref[-1].right - ref[0].left)
    if not road or not ref:
        reason = "양쪽 선 결측" if not road and not ref else "생성선 결측" if not road else "기준선 결측"
        return dict(data, status=reason)
    a, b = _common(road, ref)
    if a >= b:
        return dict(data, status="겹침 없음", width_m=0.)
    # 서로 다른 단차 높이를 평균하지 않는다. 두 선의 꺾임점 좌우 극한과 교점을 모두 쓴다.
    pieces = list(_split(road, ref))
    peak = max(((abs(z), x, side) for p in pieces for z, x, side in
                ((p.start, p.left, "우측"), (p.end, p.right, "좌측"))), key=lambda item: item[0])
    areas = [p.signed_area() for p in pieces]
    status = "일치" if not peak[0] else "표고 차이"
    if road[0].left != ref[0].left or road[-1].right != ref[-1].right:
        status = "부분 겹침 / " + status
    return dict(data, status=status, left_m=float(a), right_m=float(b), width_m=float(b-a),
                mean_dz_m=fsum(areas)/float(b-a), max_abs_dz_m=float(peak[0]),
                peak_offset_m=float(peak[1]), peak_side=peak[2], abs_area_m2=fsum(map(abs, areas)))


def _areas(lines):
    if not all(lines.values()):
        return dict(area_status="선 결측")
    a, b = _common(*lines.values())
    if a >= b:
        return dict(area_status="네 선 겹침 없음", area_width_m=0.)
    data = dict(area_left_m=float(a), area_right_m=float(b), area_width_m=float(b-a))
    partial = any(v[0].left != a or v[-1].right != b for v in lines.values())
    data["area_status"] = "부분 폭" if partial else "전체 폭"
    for side, prefix in (("ref", "ref_"), ("road", "")):
        ground, design = (_clip(lines[prefix+role], a, b) for role in _ROLES)
        signed = [p.signed_area() for p in _split(ground, design)]
        data[f"{side}_cut_m2"] = fsum(x for x in signed if x > 0)
        data[f"{side}_fill_m2"] = fsum(-x for x in signed if x < 0)
    for kind in ("cut", "fill"):
        data[f"delta_{kind}_m2"] = data[f"road_{kind}_m2"] - data[f"ref_{kind}_m2"]
    return data


def _compare(row, ref):
    lines = {}
    data = {}
    for role in _ROLES:
        incomplete = role == "design" and row["ground"] and row.get("issue") and not row.get("stripped")
        vertices = () if incomplete else row[role]
        lines[role], _ = _line([Point(x, z) for x, z in vertices], role)
        lines["ref_"+role], _ = _line(getattr(ref, role), role)
        metrics = _pair(lines[role], lines["ref_"+role])
        data.update({f"{role}_{k}": v for k, v in metrics.items()})
    data.update(_areas(lines))
    if "delta_cut_m2" not in data:
        data["status"] = "면적 미산정"
    elif data["area_status"] == "부분 폭":
        data["status"] = "부분 대조"
    else:
        data["status"] = "일치" if all(data[r+"_status"] == "일치" for r in _ROLES) else "표고 차이"
    return data, lines


def _paths(lines, row, ref):
    paths = {}
    for role in _ROLES:
        keys = role, "ref_"+role
        if not all(lines[k] for k in keys):
            continue
        a, b = _common(*(lines[k] for k in keys))
        if a >= b:
            continue
        for key in keys:
            # 공통폭 경계에 놓인 수직선도 원래 정점 순서로 그린다. 외부로 연장하지 않는다.
            points = row[role] if key == role else [(p.offset_m, p.elevation_m) for p in getattr(ref, role)]
            lo, hi = float(a), float(b)
            path = [(x, z) for x, z in points if lo <= x <= hi]
            if not path or path[0][0] > lo:
                path.insert(0, (lo, float(next(p.height(a) for p in lines[key] if p.left < a < p.right))))
            if path[-1][0] < hi:
                path.append((hi, float(next(p.height(b) for p in lines[key] if p.left < b < p.right))))
            paths[key] = path
    return paths


def _safe(text):
    return "'" + text if text.startswith(("=", "+", "-", "@")) else text


def _compare_all(alignment_id, rows, reference, counts, best, drawing):
    road = {}
    for s in rows:
        key = alignment_id, s["station_m"], s["face"]
        if key in road or s.get("alignment_id", alignment_id) != alignment_id:
            raise ValueError("생성 단면의 노선 이름과 측점 중복을 확인하세요")
        road[key] = s
    refs = {(s.alignment_id, s.station_m, s.face): s for s in reference}
    positions = {key[:2] for key in road} & {key[:2] for key in refs}
    matching = any(s.alignment_id == alignment_id for s in reference)
    order = lambda k: (k[0], k[1], list(_FACE).index(k[2]))
    for key in sorted(road.keys() | refs.keys(), key=order):
        route, station, face = key
        row, ref = road.get(key), refs.get(key)
        item = dict(alignment_id=_safe(route), station_m=station, face=face,
                    ground_source=_safe(row.get("ground_source", "terrain")) if row else "",
                    road_issue=_safe(row.get("issue", "")) if row else "",
                    reference_station_id=_safe(ref.station_id) if ref else "",
                    station_id=_safe(row.get("station_id", "")) if row else "")
        if route != alignment_id or not matching:
            item["status"] = "노선 불일치"
        elif not row or not ref:
            if key[:2] in positions:
                item["status"] = "전후 구분 불일치"
            else:
                item["status"] = "생성 단면 없음" if not row else "기준 단면 없음"
        else:
            data, lines = _compare(row, ref)
            item.update(data)
            counts["paired"] += 1
            if "delta_cut_m2" in item:
                counts["area"] += 1
            paths = _paths(lines, row, ref)
            if paths:
                drawing.add(item, paths)
            # 그림은 각 항목의 최대 오차가 있는 단면만 기억한다.
            for field in ("ground_max_abs_dz_m", "design_max_abs_dz_m", "delta_cut_m2", "delta_fill_m2"):
                if field in item and (field not in best or abs(item[field]) > abs(best[field][0][field])):
                    best[field] = item, paths
        counts["total"] += 1
        yield item


def _description(item):
    sta = f'STA {item["station_m"]} m   {_FACE[item["face"]]}    /    {item["status"]}'
    if item.get("ground_source", "terrain") != "terrain":
        sta += "    (지반 보완)"
    detail = []
    for role, name in zip(_ROLES, ("지반", "토공선")):
        dz = item.get(role+"_max_abs_dz_m")
        note = item[role+"_status"] if dz is None else f'{dz:.4f} m   (폭 {item[role+"_width_m"]:.3f} m)'
        detail.append(name+"  "+note)
    area = "절·성토 면적 미산정    /    "+item["area_status"]
    if "delta_cut_m2" in item:
        area = (f'공통폭 {item["area_width_m"]:.3f} m    /    절토 {item["delta_cut_m2"]:+.4f} ㎡'
                f'    성토 {item["delta_fill_m2"]:+.4f} ㎡')
    return sta, "최대 표고차   "+"     ".join(detail), area


_CAPTION = "지반과 토공선은 각각 겹치는 폭만 비교합니다. 면적 차이는 생성값에서 기준값을 뺍니다."
_EMPTY = "중첩 가능한 선이 없습니다. overlay.csv에서 노선과 측점, 전후 구분, 공통폭을 확인하세요."


def _summary(counts):
    return (f'대응 {counts["paired"]:,}    /    면적 대조 {counts["area"]:,}'
            f'    /    미대응 {counts["total"]-counts["paired"]:,}')


class _Drawing:
    def __init__(self):
        self.doc = ezdxf.new("R2010", units=ezdxf.units.M)
        self.doc.styles.add("KPG_KR", font="malgun.ttf")
        self.doc.layers.add("검토주기", color=7)
        for key, (name, color, _) in _STYLE.items():
            self.doc.layers.add(name, color=color, lineweight=50 if key.startswith("ref") else 25)
        self.model = self.doc.modelspace()
        self.cursor = -.6
        self.width = 22.

    def note(self, y, value, size=.22):
        self.model.add_text(value, height=size, dxfattribs={"layer": "검토주기", "style": "KPG_KR",
                                                           "insert": (0, y)})

    def add(self, item, paths):
        title, dz, area = _description(item)
        xs, zs = zip(*(p for path in paths.values() for p in path))
        left, right, low, high = min(xs), max(xs), min(zs), max(zs)
        self.note(self.cursor, title, .27)
        self.note(self.cursor-.62, dz)
        self.note(self.cursor-1.15, area)
        shift = self.cursor-2.1-high
        for key, (name, _, _) in _STYLE.items():
            if key in paths:
                self.model.add_lwpolyline([(x-left, z+shift) for x, z in paths[key]],
                                          dxfattribs={"layer": name})
        self.cursor = low+shift-1.
        self.note(self.cursor, f"좌단 횡거리 {left} m   /   최저 표고 {low} m")
        self.cursor -= 1.35
        self.width = max(self.width, right-left)

    def save(self, folder, counts):
        if not self.model:
            self.note(self.cursor, _EMPTY)
        self.note(2, "횡단 중첩 검토   /   높이 배율 1   /   "+_summary(counts), .29)
        self.note(1.2, _CAPTION)
        self.note(.5, "횡거리 우측 (+)   /   횡거리와 표고 단위 m   /   전체 측점은 overlay.csv 참조")
        self.doc.set_modelspace_vport(height=max(5-self.cursor, self.width*.8)*1.13,
                                      center=(self.width/2, (3+self.cursor)/2))
        self.doc.saveas(folder / "overlay.dxf")


def _render(folder, counts, samples):
    face = _korean_font()
    if not face:
        raise ValueError("횡단 대조 그림에 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")
    ink, muted = "#12334A", "#506B7B"
    image = Image.new("RGB", (1200, 351+max(1, len(samples))*455), "#EDF3F6")
    d = ImageDraw.Draw(image)

    @lru_cache(maxsize=16)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1])

    def label(x, y, value, size=27, color=ink, anchor="lm", width=1080):
        f = font(size)
        if f.getlength(value) > width:
            f = font(max(16, int(size*width/f.getlength(value))))
        d.text((x, y), value, fill=color, font=f, anchor=anchor, stroke_width=int(size > 30))

    d.rectangle((0, 0, 1200, 157), ink)
    label(52, 42, "KPG    /    원지반과 토공선    ·    대표 단면", 27, "#A3DFDB")
    label(52, 106, "횡단 중첩 검토", 44, "white")
    label(1144, 106, _summary(counts), 27, "white", "rm", 725)
    for j, (key, (name, _, rgb)) in enumerate(_STYLE.items()):
        x = 60 + j*285
        d.line((x, 207, x+55, 207), rgb, 9 if key.startswith("ref") else 4)
        label(x+68, 207, name)
    label(58, 270, _CAPTION, 25, muted)
    if not samples:
        label(58, 453, _EMPTY, 30)
    for j, (item, paths) in enumerate(samples):
        title, dz, area = _description(item)
        xs, zs = zip(*(p for path in paths.values() for p in path))
        left, right, low, high = min(xs), max(xs), min(zs), max(zs)
        pad = max(.1, .15*(high-low))
        sx, sy = 954/(right-left), 189/(high-low+2*pad)
        y = 315 + j*455
        d.rounded_rectangle((32, y, 1168, y+437), 19, "white")
        label(65, y+42, title, 32, width=790)
        label(1135, y+42, f"높이 배율 {sy/sx:.3g}배", 25, muted, "rm", 262)
        label(65, y+94, dz, 26, muted)
        label(65, y+140, area, 27, "#88461C")
        for k in range(3):
            cy = y+193+189*k/2
            d.line((160, cy, 1114, cy), "#D8E2E9", 2)
            label(144, cy, f"{high+pad-189*k/2/sy:.2f}", 23, muted, "rm", 108)
        for k in range(5):
            cx = 160+954*k/4
            d.line((cx, y+193, cx, y+382), "#D8E2E9", 1)
            label(cx, y+411, f"{left+(right-left)*k/4:.2f}", 23, muted, "mm", 138)
        if left < 0 < right:
            cx = 160-left*sx
            d.line((cx, y+193, cx, y+382), "#9BB1BC", 2)
        for key, (_, _, rgb) in _STYLE.items():
            if key not in paths:
                continue
            points = [(160+(x-left)*sx, y+193+(high+pad-z)*sy) for x, z in paths[key]]
            d.line(points, rgb, 10 if key.startswith("ref") else 4, joint="curve")
    label(55, image.height-35, "가로는 횡거리 (m), 세로는 표고 (m)입니다. 전체 단면의 차이는 overlay.csv에서 확인하세요.", 24, muted)
    image.save(folder / "overlay.png")


def draw_comparison(folder: Path, reference_path: Path, alignment_id: str, rows: list[dict]) -> None:
    """지반은 원지반으로 비교한다. 출력 파일은 기존 자료와 겹쳐 쓰지 않는다."""
    reference = parse_fieldbook(reference_path.read_text(encoding="utf-8-sig"), "REFERENCE")
    counts, best = Counter(), {}
    folder.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=folder) as work:
        stage = Path(work)
        drawing = _Drawing()
        records = _compare_all(alignment_id, rows, reference, counts, best, drawing)
        write_csv(stage / "overlay.csv", _FIELDS, records)
        drawing.save(stage, counts)
        samples = {(r["station_m"], r["face"]): (r, paths) for r, paths in best.values()}
        _render(stage, counts, list(samples.values()))
        created = []
        try:
            for src in stage.iterdir():
                path = folder / src.name
                with src.open("rb") as source, path.open("xb") as out:
                    created.append(path)
                    copyfileobj(source, out)
        except BaseException:
            for path in created:
                path.unlink(missing_ok=True)
            raise
