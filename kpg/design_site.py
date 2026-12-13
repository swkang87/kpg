"""직선 기선과 단지 경계로 측선을 생성해 블록별 토공량과 검토 도면을 작성한다."""
from copy import deepcopy
from fractions import Fraction
from math import ceil, floor, sqrt, ulp
from pathlib import Path

from designcore.alignment import build_alignment
from designcore.geometry import number
from designcore.project import parse_json
from designcore.site import calculate

from . import __version__
from .terrain_link import describe, notice
from . import terrain_span
from .design_road import _label, _positive, _source, _terrain
from .design_task import _digest, _file, _publish, _save, _verify_inputs
from .report import write_csv


_LIMIT = 10_000
_SECTION_FIELDS = ("block_id station_m face e_m n_m right_e right_n left_m right_m cut_m2 fill_m2 "
                   "length_m cut_m3 fill_m3 cumulative_cut_m3 cumulative_fill_m3 issue").split()


def _xy(point, name):
    if not isinstance(point, list) or len(point) != 2:
        raise ValueError(f"{name}에 [동, 북] 좌표를 입력하세요")
    return tuple(number(value, name) for value in point)


def _stations(axis, blocks):
    if not isinstance(axis, dict) or axis.keys() != {"start", "end", "interval_m", "left_m", "right_m"}:
        raise ValueError("기선 axis의 start, end, interval_m, left_m, right_m을 확인하세요")
    start = _xy(axis["start"], "기선 시점")
    end = _xy(axis["end"], "기선 종점")
    line = build_alignment([dict(e_m=e, n_m=n) for e, n in (axis["start"], axis["end"])])
    length = line.end_sta_m
    step = number(axis["interval_m"], "기선 측점 간격")
    left = _positive(axis["left_m"], "좌측 지형 폭")
    right = _positive(axis["right_m"], "우측 지형 폭")
    tol = max(1.e-8, 8*max(map(ulp, (*start, *end, length))))
    if length <= tol or step <= tol:
        raise ValueError("기선 길이와 측점 간격은 좌표의 계산 정밀도보다 커야 합니다")
    count = Fraction(str(length)) // step
    if count >= _LIMIT:
        raise ValueError("단지 측선은 1만 개까지 생성합니다. 측점 간격을 늘리세요")
    marks = {0., length}
    marks.update(float(i*step) for i in range(1, count+1))
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("단지 블록 목록 blocks를 입력하세요")
    p = line.at(0)
    # 계산 코어와 같은 소수 기준으로 기선과 직교하는 횡거리를 구한다.
    u, v = Fraction(str(p.right_e)), Fraction(str(p.right_n))
    for block in blocks:
        if not isinstance(block, dict) or not isinstance(block.get("boundary"), list):
            raise ValueError("각 블록의 경계 좌표 목록 boundary를 확인하세요")
        name = _label(block.get("id"), "블록 이름")
        for vertex in block["boundary"]:
            e, n = _xy(vertex, f"블록 {name} 경계점")
            de, dn = e-start[0], n-start[1]
            station = float(-de*v + dn*u)
            offset = float(de*u + dn*v)
            if not -tol <= station <= length+tol:
                raise ValueError(f"블록 {name}의 경계가 기선 시종점 범위를 벗어납니다")
            if not -left-tol <= offset <= right+tol:
                raise ValueError(f"블록 {name}의 경계가 측선 좌우 폭을 벗어납니다")
            marks.add(station)

    stations = []
    for s in sorted(marks):
        # 시종점은 정확히 고정하고, 정규 측점과 꼭짓점 투영점이 겹치면 한 번만 자른다.
        s = 0. if abs(s) <= tol else length if abs(s-length) <= tol else s
        if not stations or s-stations[-1] > tol:
            stations.append(s)
    if len(stations) > _LIMIT:
        raise ValueError("블록 경계 투영점을 포함한 측선이 1만 개를 초과합니다")
    return [line.at(s) for s in stations], left, right


def _compute(path, data, tracked, terrain=None):
    keys = {"schema_version", "name", "revision", "length_unit", "horizontal_crs", "vertical_datum",
            "axis", "terrain", "blocks"}
    if (not isinstance(data, dict) or data.keys() != keys or data["schema_version"] != "KPG-site/1"
            or data["length_unit"] != "m"):
        raise ValueError("단지 입력은 KPG-site/1 규격과 길이 단위 m를 사용하세요. 필수 항목을 확인하세요")
    for field in ("name", "revision", "horizontal_crs", "vertical_datum"):
        _label(data[field], field)
    positions, left, right = _stations(data["axis"], data["blocks"])
    terrain_path, digest = _source(path.parent, data["terrain"], tracked)
    if terrain is None:
        terrain = _terrain(terrain_path, data["terrain"], data)
    sections = [dict(station_m=p.station_m, e_m=p.e_m, n_m=p.n_m, right_e=p.right_e, right_n=p.right_n,
                     ground=terrain.section(p, left, right)) for p in positions]
    result = calculate(data["blocks"], sections)
    terrain_span.site_spans(terrain, result)
    return dict(format="KPG-site-result/1", kpg_version=__version__, input=data,
                source_sha256={"terrain": digest}, terrain_review=describe(terrain), stations_m=[p.station_m for p in positions],
                **result)


def preview(project_path: Path, data: dict, *, terrain=None) -> dict:
    """편집 중인 입력을 계산한다. terrain은 같은 파일과 조건으로 검증한 편집 세션의 지형이다."""
    tracked = {}
    record = _compute(Path(project_path).resolve(), deepcopy(data), tracked, terrain)
    _verify_inputs(tracked)
    return record


def run(project_path, output):
    path = _file(Path(project_path))
    raw = path.read_bytes()
    inputs = {path: _digest(raw)}
    try:
        data = parse_json(raw.decode("utf-8-sig"))
    except UnicodeDecodeError as exc:
        raise ValueError("단지 JSON은 UTF-8로 저장하세요") from exc

    def build(folder):
        record = _compute(path, data, inputs)
        record["source_sha256"]["site"] = inputs[path]
        terrain_span.write(folder, record, record["rows"])
        _save(folder / "site.json", record)
        write_csv(folder / "site_blocks.csv", "block_id area_m2 cut_m3 fill_m3 quantity_complete".split(),
                  record["summaries"])
        write_csv(folder / "site_sections.csv", _SECTION_FIELDS, record["rows"])
        _draw(folder, record)
        _verify_inputs(inputs)
        return record

    return _publish(output, "design-site", build)


def command(args):
    folder, record = run(args.project, args.output)
    print(f"단지 블록 {len(record['summaries'])}개 / 블록별 횡단 {len(record['rows'])}개  {folder}")
    print(record["terrain_review"].get("status", "DXF 지형선"))
    if not record["quantity_complete"]:
        print("미산정 단면이 있어 전체 수량을 보류했습니다. site_sections.csv를 확인하세요.")
        return 3
    print(f"단지 절토 {record['cut_m3']:.3f} m3, 성토 {record['fill_m3']:.3f} m3")
    return 0


def _plan(record):
    data = record["input"]
    axis = data["axis"]
    line = build_alignment([dict(e_m=e, n_m=n) for e, n in (axis["start"], axis["end"])])
    lines = []
    for station in record["stations_m"]:
        p = line.at(station)
        lines.append([(p.e_m+d*p.right_e, p.n_m+d*p.right_n) for d in (-axis["left_m"], axis["right_m"])])
    return lines


def _bounds(points):
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _title(row):
    face = {"before": " 직전", "after": " 직후", "single": ""}[row["face"]]
    return f'{row["block_id"]}   /   {row["station_m"]:.3f} m{face}'


def _area(row):
    if row["issue"]:
        return "미산정   " + row["issue"]
    return f'절토 {row["cut_m2"]:,.3f} ㎡      성토 {row["fill_m2"]:,.3f} ㎡'


def _drawing(record, lines):
    import ezdxf

    doc = ezdxf.new("R2010", units=ezdxf.units.M)
    doc.styles.add("KPG_KR", font="malgun.ttf")
    for layer, color in (("AXIS", 5), ("BLOCK", 2), ("STATION", 8), ("TEXT", 7), ("GROUND", 3), ("DESIGN", 1)):
        doc.layers.add("SITE_"+layer, color=color)
    model = doc.modelspace()

    def note(x, y, text, h, limit):
        model.add_text(text, height=h, dxfattribs={
            "layer": "SITE_TEXT", "insert": (x, y), "style": "KPG_KR",
            "width": min(1., limit/(max(1, len(text))*h*1.2))})

    data, rows = record["input"], record["rows"]
    axis = data["axis"]
    x0, y0, x1, y1 = _bounds(p for line in lines for p in line)
    size = max(x1-x0, y1-y0)/90
    for a, b in lines:
        model.add_line(a, b, dxfattribs={"layer": "SITE_STATION"})
    model.add_line(axis["start"], axis["end"], dxfattribs={"layer": "SITE_AXIS"})
    warning = notice(record.get("terrain_review"))
    if warning:
        note(x0, y1+5*size, warning, size, 90*size)
    note(x0, y1+2*size, f'{data["name"]}  /  단지 평면  (m)', size*1.4, 90*size)
    for block in data["blocks"]:
        points = block["boundary"]
        if points[0] == points[-1]:
            points = points[:-1]
        model.add_lwpolyline(points, close=True, dxfattribs={"layer": "SITE_BLOCK"})
        e, n = points[0]
        note(e, n, f'{block["id"]}  EL {block["elevation_m"]:.3f}', size, size*38)

    # 횡단은 축척을 바꾸지 않고 평면 아래로 옮긴다. 도곽 안의 세로 기준선은 횡거리 0이다.
    span = axis["left_m"] + axis["right_m"]
    h = span/85
    columns = min(4, ceil(sqrt(len(rows))))
    step = span+8*h
    top = y0-6*h
    for first in range(0, len(rows), columns):
        group = rows[first:first+columns]
        limits = [_bounds(row["design"] + row["ground"]) for row in group]
        baseline = top - max(b[3]-floor(b[1]) for b in limits) - 12*h
        for i, (row, box) in enumerate(zip(group, limits)):
            x = x0+i*step
            center, datum = x+axis["left_m"], round(floor(box[1])-2*h, 3)
            note(x, top-2*h, _title(row), 1.3*h, span)
            note(x, top-5*h, _area(row), h, span)
            note(x, baseline-3*h, f"기준고 {datum:.3f} m     우측 (+)     높이 배율 1", h, span)
            model.add_line((x, baseline), (x+span, baseline), dxfattribs={"layer": "SITE_STATION"})
            model.add_line((center, baseline), (center, top-7*h), dxfattribs={"layer": "SITE_STATION"})
            for key in ("ground", "design"):
                coords = [(center+d, baseline+z-datum) for d, z in row[key]]
                attrs = {"layer": "SITE_"+key.upper()}
                if len(coords) > 1:
                    model.add_lwpolyline(coords, dxfattribs=attrs)
                elif coords:
                    model.add_point(coords[0], dxfattribs=attrs)
        top = baseline-7*h
    x1 = max(x1, x0+columns*step, x0+90*size)
    y1 += 6*size
    doc.set_modelspace_vport(height=max(y1-top, (x1-x0)*.8)*1.12, center=((x0+x1)/2, (top+y1)/2))
    return doc


def _picture(record, lines):
    from functools import lru_cache
    from PIL import Image, ImageDraw, ImageFont
    from .cad_preview import _korean_font

    face = _korean_font()
    if not face:
        raise ValueError("단지 검토 그림에는 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")

    @lru_cache(maxsize=12)
    def font(size):
        return ImageFont.truetype(face[0], size, index=face[1])

    def label(x, y, text, size=26, color="#16354B", anchor="lm", width=1080):
        f = font(size)
        if f.getlength(text) > width:
            while text and f.getlength(text+"…") > width:
                text = text[:-1]
            text += "…"
        d.text((x, y), text, fill=color, font=f, anchor=anchor)

    data = record["input"]
    axis = data["axis"]
    groups = {}
    for row in record["rows"]:
        groups.setdefault(row["block_id"], []).append(row)
    samples = [next((r for r in rows if r["issue"]), rows[len(rows)//2]) for rows in groups.values()]
    samples = sorted(samples, key=lambda row: not row["issue"])[:3]
    image = Image.new("RGB", (1200, 932+386*len(samples)), "#EEF3F6")
    d = ImageDraw.Draw(image)
    d.rectangle((0, 0, 1200, 157), "#15374C")
    label(52, 43, "KPG    /    단지 설계    ·    검토용", 26, "#AEE9E4")
    label(52, 101, data["name"], 41, "white", width=810)
    label(1140, 100, f'{len(groups)}블록  ·  {len(lines)}측선', 26, "white", "rm", 260)
    if record["quantity_complete"]:
        summary = f'절토   {record["cut_m3"]:,.3f} ㎥        성토   {record["fill_m3"]:,.3f} ㎥'
    else:
        summary = "전체 수량 보류   ·   미산정 단면 확인"
    label(52, 211, summary, 35, "#16354B" if record["quantity_complete"] else "#9F4223")

    d.rounded_rectangle((33, 263, 1167, 784), 16, "white")
    label(62, 310, "평면   /   북쪽 ↑", 28)
    label(1138, 310, "실선  기선       가는 선  횡단 측선", 23, "#50697B", "rm")
    x0, y0, x1, y1 = _bounds(p for line in lines for p in line)
    scale = min(1010/(x1-x0), 374/(y1-y0))

    def plan_xy(p):
        return 600 + (p[0]-(x0+x1)/2)*scale, 557 - (p[1]-(y0+y1)/2)*scale

    for block in data["blocks"]:
        d.polygon(list(map(plan_xy, block["boundary"])), "#E2F3EF", "#008777", 4)
    for line in lines:
        d.line(list(map(plan_xy, line)), "#A1B9C8", 2)
    d.line((plan_xy(axis["start"]), plan_xy(axis["end"])), "#245BA5", 5)
    for key, text in (("start", "시점"), ("end", "종점")):
        x, y = plan_xy(axis[key])
        d.ellipse((x-7, y-7, x+7, y+7), "#245BA5")
        label(x, y-25, text, 21, "#245BA5", "mm")
    for block in data["blocks"]:
        x, y, u, v = _bounds(map(plan_xy, block["boundary"]))
        label((x+u)/2, (y+v)/2, block["id"], 25, "#055949", "mm", max(60, u-x))

    label(54, 836, f'대표 횡단 {len(samples)}곳   /   횡거리와 표고 (m)', 27)
    label(882, 836, "━ 지반", 26, "#008777")
    label(1030, 836, "━ 계획", 26, "#BC472F")
    for i, row in enumerate(samples):
        y = 886 + i*386
        d.rounded_rectangle((33, y, 1167, y+359), 16, "white")
        label(64, y+47, _title(row), 30, width=530)
        label(1134, y+47, _area(row), 25, "#A54127" if row["issue"] else "#15374C", "rm", 520)
        a, b, c, h = _bounds(row["ground"] + row["design"])
        if a == c:
            a, c = a-.5, c+.5
        pad = max(.15, (h-b)*.15)
        b, h = b-pad, h+pad
        sx, sy = 920/(c-a), 151/(h-b)
        label(64, y+94, f"우측 (+)    ·    높이 배율 {sy/sx:.3g}배", 23, "#566D7D")
        for j in range(3):
            v = y+140+j*75.5
            d.line((167, v, 1087, v), "#DAE4EA", 2)
            label(153, v, f"{h-(h-b)*j/2:.2f}", 22, "#566D7D", "rm", 110)
        for j in range(5):
            label(167+230*j, y+324, f"{a+(c-a)*j/4:.2f}", 22, "#566D7D", "mm", 145)
        for key, color in (("ground", "#008777"), ("design", "#BC472F")):
            pts = [(167+(x-a)*sx, y+140+(h-z)*sy) for x, z in row[key]]
            if len(pts) > 1:
                d.line(pts, color, 5, joint="curve")
            for x, v in pts:
                d.ellipse((x-4, v-4, x+4, v+4), color)
    return image


def _draw(folder, record):
    lines = _plan(record)
    _drawing(record, lines).saveas(folder / "site.dxf")
    _picture(record, lines).save(folder / "site.png")
