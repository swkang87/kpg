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
from designcore.model import Point, Section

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
    *(f"{role}_{field}" for role in _ROLES for field in (
        "ref_left_m", "ref_right_m", "road_left_m", "road_right_m",
        "peak_dz_m", "peak_ref_z_m", "peak_road_z_m", "step_count",
        "step_offset_m", "ref_step_m", "road_step_m", "delta_step_m")),
)


def signed_value(value, decimals=4):
    """표시 단위보다 작은 비영 값을 0이나 음의 0으로 확정하지 않는다."""
    if value and abs(value) < .5 * 10**(-decimals):
        return "약 0"
    return f"{value:+.{decimals}f}"


def comparison_summary(info, *, site=False, reference=False, compact=False):
    """그래프에 표시할 공통폭과 부호 있는 차이. 지반과 계획의 최대점은 서로 다를 수 있다."""
    source = "야장" if reference else "편집 전"
    title = "현재 - "+source
    if "area_width_m" in info:
        part = "부분 " if info["area_status"] == "부분 폭" else ""
        title += f'    {part}공통폭 {info["area_width_m"]:.3f} m'
    if info.get("axis_changed"):
        title = "측선 변경 · 형상만 비교    "+title
    peaks = []
    for key, label in (("ground", "지반"), ("design", "계획" if site else "토공")):
        value = info.get(key+"_peak_dz_m")
        peaks.append(label + (" 미산정" if value is None else f" {signed_value(value, 3)} m"))
    areas = []
    for key, label in (("cut_m2", "절토"), ("fill_m2", "성토")):
        if "delta_"+key in info:
            value = signed_value(info["delta_"+key], 3)
            if not compact:
                value = f'{info["ref_"+key]:.3f} → {info["road_"+key]:.3f} ({value})'
            areas.append(f"{label} {value} ㎡")
    caption = "    ".join(areas) if areas else "면적 미산정 · "+info.get("area_status", info["status"])
    return title, "최대차    "+"    ".join(peaks), caption


def load_reference(path: Path | None):
    """야장이 없는 설계는 열 때의 단면만 대조할 수 있다."""
    return parse_fieldbook(path.read_text(encoding="utf-8-sig"), "REFERENCE") if path else ()


def _vertices(row, role):
    # 사면이 원지반과 만나지 않으면 고정 폭의 토공선만 남아 있다.
    if role == "design" and row.get("ground") and row.get("issue") and not row.get("stripped"):
        return ()
    return tuple(Point(x, z) for x, z in row.get(role) or ())


class Comparison:
    """파일을 다시 읽지 않고 현재 단면과 같은 위치·구분의 기준을 찾는다."""
    def __init__(self, baseline, reference=()):
        self.initial = {(row["station_m"], row["face"]): row for row in baseline["sections"]}
        self.reference = {(s.alignment_id, s.station_m, s.face): s for s in reference}
        self.stations = {s for s, _ in self.initial}
        self.ref_stations = {(route, s) for route, s, _ in self.reference}

    def at(self, row, route, mode, *, with_paths=True, full_width=False):
        key = row["station_m"], row["face"]
        if mode == "reference":
            ref = self.reference.get((route, *key))
            if ref is None:
                if (route, key[0]) in self.ref_stations:
                    return {"status": "기준 야장과 일반·직전·직후 구분이 다릅니다"}, {}
                return {"status": "기준 야장에 같은 노선·측점·구분이 없습니다"}, {}
        else:
            old = self.initial.get(key)
            if old is None:
                if key[0] in self.stations:
                    return {"status": "편집 전과 일반·직전·직후 구분이 다릅니다"}, {}
                return {"status": "편집 전 같은 측점·구분이 없습니다"}, {}
            ref = Section(route, "", *key, "", _vertices(old, "ground"), _vertices(old, "design"))
        item, lines = _compare(row, ref)
        if mode == "before" and any(row.get(k) != old.get(k) for k in ("e_m", "n_m", "right_e", "right_n")):
            item["axis_changed"] = True
        if not with_paths:
            return item, {}
        if full_width:
            # 폭이 달라진 위치도 보이도록 편집 화면에서는 두 선의 실제 끝까지 그린다.
            # 차이 산출은 여전히 공통폭에만 한정하며, 대조할 수 없는 선은 표시하지 않는다.
            paths = {}
            for role in _ROLES:
                if item.get(role+"_width_m"):
                    paths[role] = row[role]
                    paths["ref_"+role] = [(p.offset_m, p.elevation_m) for p in getattr(ref, role)]
            return item, paths
        return item, _paths(lines, row, ref)


class SiteComparison:
    """단지의 같은 블록과 같은 측선만 대조한다. 외삽이나 인접 측점 대체를 하지 않는다."""

    def __init__(self, baseline, project):
        self.project = project
        self.initial = {}
        for row in baseline["rows"]:
            block = self.initial.setdefault(row["block_id"], {})
            block.setdefault(row["station_m"], {})[row["face"]] = row

    def at(self, row, project):
        for key, name in (("horizontal_crs", "좌표계"), ("vertical_datum", "표고 기준"),
                          ("length_unit", "길이 단위")):
            if self.project.get(key) != project.get(key):
                return {"status": name+" 변경"}, None
        if any(self.project["axis"][k] != project["axis"][k] for k in ("start", "end")):
            return {"status": "기선 시점 또는 종점 변경", "axis_changed": True}, None
        block = self.initial.get(row["block_id"])
        if not block:
            return {"status": "편집 전 같은 블록 ID가 없습니다"}, None
        faces = block.get(row["station_m"])
        if not faces:
            return {"status": "편집 전 이 블록에 같은 측점이 없습니다"}, None
        old = faces.get(row["face"])
        if old is None:
            return {"status": "일반·직전·직후 구분이 다릅니다"}, None
        if any(row[k] != old[k] for k in ("e_m", "n_m", "right_e", "right_n")):
            return {"status": "측선 위치 또는 방향 변경", "axis_changed": True}, None
        for name, source in (("현재", row), ("편집 전", old)):
            if source.get("issue"):
                return {"status": name+" "+source["issue"]}, None
            if not source["ground"] or not source["design"]:
                return {"status": name+" 지반선 또는 계획선 결측"}, None
            if any(source[key][0][0] >= source[key][-1][0] for key in _ROLES):
                return {"status": name+" 경계 꼭짓점의 폭이 0 m입니다"}, None
            if source.get("cut_m2") is None or source.get("fill_m2") is None:
                return {"status": name+" 단면적 미산정"}, None
        ref = Section(row["block_id"], "", row["station_m"], row["face"], "",
                      _vertices(old, "ground"), _vertices(old, "design"))
        item, _ = _compare(row, ref)
        if "delta_cut_m2" not in item:
            return {"status": "지반선과 계획선의 공통폭이 없습니다"}, None
        # 전폭 면적은 원판과 현재 토적표에서 그대로 읽는다. 공통폭으로 잘라 적분한 값과 구별한다.
        for key in ("cut_m2", "fill_m2"):
            item["full_delta_"+key] = row[key]-old[key]
        return item, old


def _common(*lines):
    return max(line[0].left for line in lines), min(line[-1].right for line in lines)


def _clip(line, left, right):
    return [Span(a, b, span.height(a), span.height(b)) for span in line
            if (a := max(span.left, left)) < (b := min(span.right, right))]


def _pair(road, ref):
    data = {}
    for name, spans in (("road", road), ("ref", ref)):
        if spans:
            data[name+"_left_m"] = float(spans[0].left)
            data[name+"_right_m"] = float(spans[-1].right)
            data[name+"_width_m"] = float(spans[-1].right - spans[0].left)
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
    # 단차 위치에서 좌측 접근은 왼쪽 선분의 끝을, 우측 접근은 오른쪽 선분의 시작을 쓴다.
    def height(spans):
        _, x, side = peak
        if side == "우측":
            return next(p.height(x) for p in spans if p.left <= x < p.right)
        return next(p.height(x) for p in spans if p.left < x <= p.right)

    z, z0 = height(road), height(ref)
    data.update(peak_dz_m=float(z-z0), peak_ref_z_m=float(z0), peak_road_z_m=float(z))

    def steps(spans):
        return {p.right: q.start-p.end for p, q in zip(spans, spans[1:])
                if p.end != q.start and a < p.right < b}

    jumps, previous = steps(road), steps(ref)
    locations = jumps.keys() | previous.keys()
    data["step_count"] = len(locations)
    if locations:
        x = max(locations, key=lambda k: (abs(jumps.get(k, 0)-previous.get(k, 0)), -k))
        new, old = jumps.get(x, 0), previous.get(x, 0)
        data.update(step_offset_m=float(x), ref_step_m=float(old), road_step_m=float(new),
                    delta_step_m=float(new-old))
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
        lines[role], _ = _line(_vertices(row, role), role)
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
                if item["area_status"] == "부분 폭":
                    counts["partial"] += 1
            paths = _paths(lines, row, ref)
            if paths:
                drawing.add(item, paths)
            # 그림은 각 항목의 최대 오차가 있는 단면만 기억한다.
            for field in ("ground_max_abs_dz_m", "design_max_abs_dz_m", "delta_cut_m2",
                          "delta_fill_m2", "ground_delta_step_m", "design_delta_step_m"):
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
        area = (f'공통폭 {item["area_width_m"]:.3f} m    /    절토 {signed_value(item["delta_cut_m2"])} ㎡'
                f'    성토 {signed_value(item["delta_fill_m2"])} ㎡')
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
        self.doc.layers.add("최대표고차", color=1, lineweight=35)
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
        for role in _ROLES:
            if item.get(role+"_max_abs_dz_m", 0) >= .00005:
                x = item[role+"_peak_offset_m"]-left
                lo, hi = (item[role+"_peak_"+k+"_z_m"]+shift for k in ("ref", "road"))
                self.model.add_line((x, lo), (x, hi), dxfattribs={"layer": "최대표고차"})
        self.cursor = low+shift-1.
        self.note(self.cursor, f"좌단 횡거리 {left} m   /   최저 표고 {low} m")
        if "area_left_m" in item:
            self.cursor -= .55
            self.note(self.cursor, _area_range(item))
        for role, name in zip(_ROLES, ("지반", "토공선")):
            if item.get(role+"_step_count"):
                self.cursor -= .55
                self.note(self.cursor, name+"  "+_step(item, role))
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


def _area_range(item):
    if "area_left_m" not in item:
        return "면적 미산정   ·   "+item["area_status"]
    return (f'면적 대조 범위  {item["area_left_m"]:+.3f} ~ {item["area_right_m"]:+.3f} m'
            f'    /    공통폭 {item["area_width_m"]:.3f} m')


def _step(item, role):
    return (f'단차 {item[role+"_step_count"]}곳   최대 차이 위치 {item[role+"_step_offset_m"]:+.3f} m'
            f'   기준 {item[role+"_ref_step_m"]:+.3f} m   생성 {item[role+"_road_step_m"]:+.3f} m')


def _render(folder, counts, samples, *, example):
    face = _korean_font()
    if not face:
        raise ValueError("횡단 대조 그림에 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")
    ink, muted, teal = "#122F46", "#496372", "#0B6D72"
    stride = 673
    image = Image.new("RGB", (1200, (505 if samples else 575)+len(samples)*stride), "#EDF3F6")
    d = ImageDraw.Draw(image)

    @lru_cache(maxsize=32)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1])

    def label(x, y, value, size=27, color=ink, anchor="lm", width=1080, bold=False):
        f = font(size)
        if f.getlength(value) > width:
            f = font(max(10, int(size*width/f.getlength(value))))
        d.text((x, y), value, fill=color, font=f, anchor=anchor, stroke_width=int(bold))

    d.rectangle((0, 0, 1200, 216), ink)
    label(54, 42, "KPG    /    도로 횡단 검토     ·     기준 야장과 생성 단면", 26, "#A3DFDB")
    if example:
        label(1146, 42, "합성 예제", 27, "#FFE4A1", "rm")
    label(54, 110, "횡단 차이 검토", 48, "white", bold=True)
    label(1146, 110, _summary(counts), 28, "white", "rm", 705)
    label(54, 178, "표고와 단면적의 차이 = 생성 - 기준     /     체적은 이 그림에서 계산하지 않습니다.", 26, "#C5DEEA")
    for j, (key, (name, _, rgb)) in enumerate(_STYLE.items()):
        x = 60 + j*285
        d.line((x, 263, x+55, 263), rgb, 10 if key.startswith("ref") else 5)
        label(x+68, 263, name, 28)
    missing = counts["paired"]-counts["area"]
    label(55, 317, f'단면적    전체 폭 {counts["area"]-counts["partial"]:,}곳    부분 폭 {counts["partial"]:,}곳'
          f'    미산정 {missing:,}곳', 26, muted)
    label(1145, 317, f"대표 단면 {len(samples)}개", 26, teal, "rm")
    if not samples:
        label(55, 391, _EMPTY, 28)
    for j, (item, paths) in enumerate(samples):
        title, _, _ = _description(item)
        xs, zs = zip(*(p for path in paths.values() for p in path))
        left, right, low, high = min(xs), max(xs), min(zs), max(zs)
        pad = max(.1, .13*(high-low))
        sx, sy = 966/(right-left), 231/(high-low+2*pad)
        y = 355 + j*stride
        d.rounded_rectangle((32, y, 1168, y+653), 19, "white")
        label(62, y+46, title, 34, width=785, bold=True)
        label(1134, y+46, f"높이 배율 {sy/sx:.3g}배", 25, muted, "rm", 282)
        label(62, y+98, _area_range(item), 26, teal, width=1060)
        if "area_left_m" in item:
            x1 = 154+(item["area_left_m"]-left)*sx
            x2 = 154+(item["area_right_m"]-left)*sx
            d.rectangle((x1, y+153, x2, y+384), "#E9F7F6")
            d.line((x1, y+153, x2, y+153), "#63BFB3", 4)
        for k in range(3):
            cy = y+153+231*k/2
            d.line((154, cy, 1120, cy), "#C7D7DF", 1)
            label(138, cy, f"{high+pad-231*k/2/sy:.2f}", 24, muted, "rm", 100)
        for k in range(5):
            cx = 154+966*k/4
            d.line((cx, y+153, cx, y+384), "#C7D7DF", 1)
            label(cx, y+415, f"{left+(right-left)*k/4:+.2f}", 24, muted, "mm", 135)
        if left < 0 < right:
            cx = 154-left*sx
            d.line((cx, y+153, cx, y+384), "#95ABB9", 3)
        for key, (_, _, rgb) in _STYLE.items():
            if key in paths:
                points = [(154+(x-left)*sx, y+153+(high+pad-z)*sy) for x, z in paths[key]]
                d.line(points, rgb, 10 if key.startswith("ref") else 5, joint="curve")
        for k, (role, name) in enumerate(zip(_ROLES, ("지반", "토공선"))):
            color = _STYLE[role][2]
            pos = y+466+44*k
            label(62, pos, name, 26, color, bold=True)
            if role+"_peak_dz_m" not in item:
                label(165, pos, item[role+"_status"], 26, muted)
                continue
            dz = item[role+"_peak_dz_m"]
            x = item[role+"_peak_offset_m"]
            detail = (f'최대 차이 {signed_value(dz)} m   /   횡거리 {x:+.3f} m {item[role+"_peak_side"]} 접근'
                      f'   /   폭 {item[role+"_width_m"]:.3f} m')
            label(165, pos, detail, 26, width=969)
            if abs(dz) >= .00005:
                u = 154+(x-left)*sx
                a, b = (y+153+(high+pad-item[role+"_peak_"+s+"_z_m"])*sy for s in ("ref", "road"))
                d.line((u, a, u, b), "#AF3740", 4)
                for v in (a, b):
                    d.ellipse((u-6, v-6, u+6, v+6), "white", "#AF3740", 3)
        jumps = [key for key in _ROLES if item.get(key+"_step_count")]
        if jumps:
            key = max(jumps, key=lambda r: abs(item[r+"_delta_step_m"]))
            label(62, y+554, ("지반" if key == "ground" else "토공선")+"  "+_step(item, key), 24, muted)
        d.line((62, y+582, 1134, y+582), "#D7E4E9", 2)
        if "delta_cut_m2" in item:
            area = f'절토  {signed_value(item["delta_cut_m2"])} ㎡        성토  {signed_value(item["delta_fill_m2"])} ㎡'
        else:
            area = "미산정"
        label(62, y+616, "단면적 차이", 28, ink, bold=True)
        label(1134, y+616, area, 29, "#914221", "rm", 851, bold=True)
    label(55, image.height-104, "가로는 횡거리(우측 +), 세로는 표고입니다. 단위는 m입니다.", 26, muted)
    label(55, image.height-62, "녹색 음영은 면적 대조 범위이고 붉은 표시는 최대 표고차 위치입니다.", 26, muted)
    image.save(folder / "overlay.png")


def draw_comparison(folder: Path, reference_path: Path, alignment_id: str, rows: list[dict], *,
                    example: bool = False) -> None:
    """지반은 원지반으로 비교한다. 출력 파일은 기존 자료와 겹쳐 쓰지 않는다."""
    reference = load_reference(reference_path)
    counts, best = Counter(), {}
    folder.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=folder) as work:
        stage = Path(work)
        drawing = _Drawing()
        records = _compare_all(alignment_id, rows, reference, counts, best, drawing)
        write_csv(stage / "overlay.csv", _FIELDS, records)
        drawing.save(stage, counts)
        samples = {}
        for key in ("ground_max_abs_dz_m", "design_max_abs_dz_m", "delta_cut_m2", "delta_fill_m2",
                    "ground_delta_step_m", "design_delta_step_m"):
            if key in best and len(samples) < 4:
                r, paths = best[key]
                samples[(r["station_m"], r["face"])] = r, paths
        _render(stage, counts, list(samples.values()), example=example)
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
