"""저장한 설계와 공종판에서 같은 좌표·같은 채택값으로 CAD 도면을 만든다."""
from dataclasses import asdict, dataclass, replace
from itertools import pairwise
from math import atan2, ceil, degrees, dist, floor, isfinite
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment
from ezdxf import zoom

from designcore.road import build_profile
from designcore.road_plan import geometry
from .design_task import _file, _publish, _save, _verify_inputs
from .report import sha256
from .road_link import outside
from .road_layout import check_section
from .road_cross_table import draw_table
from . import road_detail_plot, road_detail_items
from .road_profile_sheets import _segment, _vertical
from .road_plan_ip import draw_ips, station_text
from .road_plan_marks import apply_moves, draw_marks
from .road_sheets import road_input
from .terrain_link import notice
from . import road_publication as publication

KINDS = ("횡단면도", "종단면도", "선형도", "계획평면도")
FORMS = ("전체", "토적표없이", "토적표만")
NUMBER_MODES = ("출력안함", "자동출력", "수동출력")
COLORS = {"지반선": 1, "중심선": 1, "횡단계획선": 4, "토공선": 4, "철거후지반": 2, "사용자요소": 1,
          "표주요선": 3, "표내용문자": 3, "표제목문자": 4, "인출문자": 3,
          "보조그리드선": 1, "종단지반선": 3, "종단계획선": 7, "수직그리드": 1,
          "선형중심선": 2, "길어깨선": 4, "절성토경계": 4, "측점문자": 3,
          "도각선": 1, "도각좌표문자": 4, "주보조측점심볼": 1, "IP문자": 4, "IP심볼": 2}


@dataclass(frozen=True)
class Options:
    horizontal: int = 100
    vertical: int = 100
    first: int = 0
    last: int | None = None
    interval: float = 0
    columns: int = 0
    per_column: int = 0
    form: str = "전체"
    ground_only: bool = False
    grid: bool = False
    pole: float | None = None
    chain: float = 20
    grid_step: float = 100
    number_mode: str = "출력안함"
    manual_numbers: str = ""
    number_offset: int = 0
    rp_gap: bool | None = False  # None은 검증한 형상에서만 자동 적용. 이전 배치의 명시값은 유지한다.
    rp_start: bool = False  # 이전 배치의 가산 규칙을 유지한다.
    selection: list[int] | None = None
    column_counts: list[int] | None = None
    wrap_last: bool = False
    rp_table: bool | None = False
    plan_step: float = 1.
    shoulders: bool = True
    grid_labels: int = 1
    ip_boxes: bool = True
    plan_marks: bool | None = None
    extra_marks: bool = True
    plan_moves: dict[str, list[float]] | None = None
    detail_style: dict | None = None
    rp_detail: bool | None = False  # 이전 발행판은 전 정점·형상 기준 도면층을 유지한다.

    def sheet_numbers(self, count):
        if (self.number_mode not in NUMBER_MODES or type(self.manual_numbers) is not str or type(self.rp_start) is not bool
                or type(self.number_offset) is not int or abs(self.number_offset) > 999999):
            raise ValueError("도면번호 출력 설정을 확인하세요.")
        if self.number_mode == NUMBER_MODES[0]:
            return []
        if self.number_mode == NUMBER_MODES[1]:
            if self.rp_start and self.number_offset > 0:
                if self.number_offset + count - 1 > 999999:
                    raise ValueError("마지막 도면번호가 999999를 넘습니다.")
                return list(range(self.number_offset, self.number_offset + count))
            numbers = range(1, count+1)
        else:
            fields = [s.strip() for s in self.manual_numbers.split(",")]
            if len(fields) != count or not all(s.isdecimal() and len(s) <= 6 for s in fields):
                raise ValueError(f"수동출력은 {count}장의 번호를 쉼표로 나누어 입력하세요. "
                                 "장수를 바꾸려면 먼저 자동출력을 선택하세요.")
            numbers = [int(s) for s in fields]
        result = [n + self.number_offset for n in numbers]
        if min(numbers) < 1 or min(result) < 1 or max(result) > 999999 or len(set(result)) != count:
            raise ValueError("가산 전후 도면번호는 1~999999 안에서 중복 없이 지정하세요.")
        return result


def defaults(kind):
    return Options(horizontal=1200 if kind == "종단면도" else 100, rp_start=kind == "횡단면도",
                   rp_gap=None if kind == "횡단면도" else False, wrap_last=kind == "횡단면도",
                   rp_detail=None if kind in ("횡단면도", "계획평면도") else False,
                   rp_table=None if kind == "횡단면도" else False)


def caption(row):
    face = {"single": "", "before": " 직전", "after": " 직후"}[row["face"]]
    return station_text(row["station_m"]) + face


class Plot:
    def __init__(self, kind, layout=2):
        self.kind = kind
        self.layout = layout
        self.native_detail = False
        self.doc = ezdxf.new("R2010", units=ezdxf.units.M if kind in KINDS[2:] else ezdxf.units.MM)
        self.doc.styles.add("KPG", font="malgun.ttf")
        self.space = self.doc.modelspace()
        for layer, color in COLORS.items():
            if kind == "종단면도":
                color = {"표주요선": 1, "표제목문자": 6}.get(layer, color)
            self.doc.layers.add(layer, color=color)
        if kind == "횡단면도" and layout >= 2:
            pattern = [2., 1.25, -.25, .25, -.25] if layout >= 9 else [20., 12., -3., 2., -3.]
            self.doc.linetypes.add("CENTER", pattern=pattern, description="중심선")
            self.doc.layers.get("중심선").dxf.linetype = "CENTER"
            if layout >= 9:
                self.doc.linetypes.add("CONTIN", pattern=[0.], description="연속선")
                for layer in ("표주요선", "표내용문자", "표제목문자", "횡단계획선", "지반선"):
                    self.doc.layers.get(layer).dxf.linetype = "CONTIN"
        if kind == "종단면도" and layout >= 10:
            self.doc.linetypes.add("CONTIN", pattern=[0.], description="연속선")
            for layer in ("표주요선", "표내용문자", "표제목문자", "종단계획선", "종단지반선", "수직그리드"):
                self.doc.layers.get(layer).dxf.linetype = "CONTIN"
            self.doc.layers.add("기타일반선(가늠)", color=1, linetype="CONTIN")
        self.positions = []
        self.pick_widths = []
        self.numbers = []
        self.layout_checks = []
        self.slope_shapes = []
        self.issues = []
        self.annotations = {}

    def visible_items(self):
        for entity in self.space:
            key = self.annotations.get(entity)
            if entity.dxftype() == "INSERT":
                for child in entity.virtual_entities():
                    yield child, key
            else:
                yield entity, key

    def visible_entities(self):
        for entity, _ in self.visible_items():
            yield entity

    def line(self, layer, a, b):
        if a != b:
            self.space.add_line(a, b, dxfattribs={"layer": layer})

    def path(self, layer, points):
        if len(points) >= 2:
            self.space.add_lwpolyline(points, dxfattribs={"layer": layer})

    def text(self, layer, pos, value, height=2.4, rotation=0, width=None, *,
             align=TextEntityAlignment.MIDDLE_CENTER, factor=1.):
        text = str(value)
        if not text:
            return
        size = sum(1 if ord(c) > 127 else .61 for c in text)*height
        attrs = dict(layer=layer, style="KPG", width=min(factor, width/size) if width else factor)
        obj = self.space.add_text(text, height=height, rotation=rotation, dxfattribs=attrs)
        obj.set_placement(pos, align=align)

    def frame(self, page, cfg, warning):
        x = page*840.
        self.path("도각선", [(x, 0), (x+800, 0), (x+800, 560), (x, 560), (x, 0)])
        y = 550 if self.kind == "횡단면도" else 515
        if self.kind == "종단면도" and self.layout >= 10:
            self.text("표제목문자", (x+400, 510), self.kind, 12, align=TextEntityAlignment.CENTER)
            for dx, dy, label in ((700, 515, "SCALE"), (731, 523, f"H=1:{cfg.horizontal}"),
                                  (731, 508, f"V=1:{cfg.vertical}")):
                self.text("표제목문자", (x+dx, dy), label, 4, align=TextEntityAlignment.LEFT)
            self.text("표제목문자", (x+90, y), warning or "검토용", 3, width=165)
            return
        if self.kind == "횡단면도" and self.layout >= 4:
            def title(dx, dy, value, height, width):
                self.text("표제목문자", (x+dx, dy), value, height, width=width, align=TextEntityAlignment.LEFT)
            title(350, 545, self.kind, 10, 95)
            if self.numbers:
                if cfg.rp_start and cfg.number_mode == NUMBER_MODES[1]:
                    title(450, 545, f"({self.numbers[page]})", 10, 70)
                else:
                    title(525, 548, f"도면번호 {self.numbers[page]}", 4, 100)
            if cfg.horizontal == cfg.vertical:
                title(700, 550, f"SCALE : {cfg.horizontal}", 4, 98)
            else:
                title(700, 550, "SCALE", 4, 28)
                title(730, 555, f"H:{cfg.horizontal}", 4, 68)
                title(730, 545, f"V:{cfg.vertical}", 4, 68)
            self.text("표제목문자", (x+90, y), warning or "검토용", 3, width=165)
            return
        self.text("표제목문자", (x+400, y), self.kind, 10)
        if self.numbers:
            if cfg.rp_start and cfg.number_mode == NUMBER_MODES[1]:
                self.text("표제목문자", (x+450, y), f"({self.numbers[page]})", 6, width=52)
            else:
                self.text("표제목문자", (x+565, y), f"도면번호 {self.numbers[page]}", 4, width=100)
        self.text("표제목문자", (x+716, y), f"H=1:{cfg.horizontal}   V=1:{cfg.vertical}", 4)
        self.text("표제목문자", (x+90, y), warning or "검토용", 3, width=165)


def _table(p, row, cx, top):
    # 열 세 묶음, 폭 108 mm. 표 안의 토사는 공종판에서 채택한 값이다.
    def rule(x1, n1, x2, n2):
        p.line("표주요선", (cx+x1, top-6*n1), (cx+x2, top-6*n2))
    for i in range(12):
        rule(-44 if 7 <= i <= 9 else -54, i, 54, i)
    rule(-44, 6, -44, 10)
    p.text("표제목문자", (cx-49, top-48), "흙깎기", 2.3, width=9)
    for x in (-54, 54):
        rule(x, 0, x, 11)
    for x in (-30, -18, 6, 18, 42):
        rule(x, 1, x, 10)
    p.text("표제목문자", (cx-18, top-3), "STA.", 2.5)
    if p.layout >= 4:
        p.text("표내용문자", (cx+18.2, top-4.5), caption(row), 1.9, width=29, align=TextEntityAlignment.RIGHT)
    else:
        p.text("표내용문자", (cx+18, top-3), caption(row), 2.6)
    a = row.get("area_m2", {})
    def value(v, digits=None):
        if v is None:
            return ""
        if digits is not None:
            return f"{v:.{digits}f}"
        if row.get("cross_detail", {}).get("auto_gutter") and len(str(float(v))) > 16:
            return f"{v:.12g}"
        return str(float(v))
    def item(key):
        if a.get(key) is None:
            return "미지원" if a and key not in a else "미산정"
        return value(a[key])
    raw = row.get("manual_m2", {}).get("soil")
    state = ("미산정" if not a else "수동" if raw is not None else
             "수동 유지" if row.get("hold_soil") else "자동")
    # 공종판 합계는 채택 수량이고 단순 설계판의 단면적은 형상 기준이다.
    cut, fill = "절토 합계 ㎡", "성토 합계 ㎡"
    if p.layout >= 2 and (row.get("derived_mass") or not a):
        cut, fill = "형상 절토 ㎡", "형상 성토 ㎡"
    cols = [
        [("지 반 고", value(row["ground_z_m"], 2)), ("계 획 고", value(row["design_z_m"], 2)),
         ("절 토 고", value(max(0., row["ground_z_m"]-row["design_z_m"]), 2)),
         ("성 토 고", value(max(0., row["design_z_m"]-row["ground_z_m"]), 2)),
         (cut, value(row["cut_m2"])), ("토 사", item("soil")),
         ("리핑암", item("ripping")), ("발파암", item("blasting")), ("기타", "미지원")],
        [(fill, value(row["fill_m2"])), ("노 상", item("subgrade")),
         ("노 체", item("embankment")), ("철 거 ㎡", value(row.get("waste_m2"))),
         ("토사 계산", value(row.get("auto_m2", {}).get("soil"))),
         ("토사 입력", value(raw)), ("앞 구간 m", value(row["length_m"])),
         ("절 토 ㎥", value(row["cut_m3"])), ("성 토 ㎥", value(row["fill_m3"]))],
        [("좌측 반폭 m", value(row["left_width_m"], 2)), ("우측 반폭 m", value(row["right_width_m"], 2)),
         ("토사 구간 ㎥", value(row.get("volume_m3", {}).get("soil"))),
         ("토사 채택", state), ("면적 단위", "㎡")]
    ]
    if p.layout >= 2:
        cols[2].append(("노반준비공 절토", "미산정"))
    for j, column in enumerate(cols):
        for i, (label, val) in enumerate(column):
            x, y = cx-42+36*j, top-9-6*i
            grouped = j == 0 and i >= 5
            p.text("표제목문자", (x+5 if grouped else x, y), label, 2.4, width=13 if grouped else 22)
            if p.layout >= 4:
                p.text("표내용문자", (x+23.8, y-1.5), val, 1.9, width=11, align=TextEntityAlignment.RIGHT)
            else:
                p.text("표내용문자", (x+17.8 if j == 0 else x+18, y), val, 2., width=11)
    if not a or row.get("derived_mass"):
        basis = "단순 도로 · 공종 자동계산 / 노상 0 m" if a else "공종 미산정"
        if "base_m" in row:
            basis = f'노반준비공 절토 {row["base_m"]:.1f} m · 거적 절토 {row["cover_m"]:.1f} m'
        p.text("표제목문자", (cx, top-63), basis, 2.1, width=88)


def _cross(p, rows, cfg, warning):
    if cfg.rp_table is not None and type(cfg.rp_table) is not bool:
        raise ValueError("토공테이블 서식을 확인하세요.")
    use_rp_table = p.layout >= 9 and (cfg.rp_table if cfg.rp_table is not None
                                      else all(r.get("derived_mass") for r in rows))
    if cfg.rp_gap is not None and type(cfg.rp_gap) is not bool:
        raise ValueError("좌측 표시 간격 설정을 확인하세요.")
    sx, sy = 1000/cfg.horizontal, 1000/cfg.vertical
    table, drawing = cfg.form != FORMS[1], cfg.form != FORMS[2]
    def ground(r):
        return r.get("entered_ground") or r.get("full_ground") or r["ground"]
    def paths(r):
        yield "지반선", ground(r)
        if not cfg.ground_only:
            if r["stripped"] != r["ground"]:
                yield "철거후지반", r["stripped"]
            if "cross_detail" in r:
                yield from road_detail_plot.cross_paths(r)
            else:
                if r["surface"] != r["design"]:
                    yield "횡단계획선", r["surface"]
                yield "토공선" if r["surface"] != r["design"] else "횡단계획선", r["design"]
            for segment in r.get("cad_lines", ()):
                yield "사용자요소", segment
    points = [(abs(x)*sx, (z-r["ground_z_m"])*sy) for r in rows for _, pts in paths(r) for x, z in pts]
    half = max(x for x, _ in points) if drawing else 0
    up = max(20, max(y for _, y in points)+16) if drawing else 0
    down = max(30, -min(y for _, y in points)+5) if drawing else 0
    width, height = max(118, 2*half+18), up+down+(66 if table else 0)+12
    fit_x, fit_y = int(798//width), int(520//height)
    mixed = p.native_detail and any(not side["cut"] for r in rows for side in r["cross_detail"]["slopes"])
    def extent(r):
        levels = [(z-r["ground_z_m"])*sy for _, pts in paths(r) for _, z in pts]
        return min(levels), max(levels)
    fits = (all(high-low <= 23 for low, high in map(extent, rows))
            if mixed else use_rp_table and up == 20 and down == 30)
    compact = (p.native_detail and fits and drawing and table and not cfg.ground_only
               and not cfg.grid and cfg.horizontal == cfg.vertical == 100 and fit_x == 2
               and width <= 385 and not any(r.get("cad_lines") for r in rows))
    p.native_detail = compact
    if compact:
        # 상세 평지의 2열 배치. 2열째는 표와 인출문자 여백을 포함해 104 mm씩 사용한다.
        fit_y = 5
    if not fit_x or not fit_y or cfg.columns > fit_x or cfg.per_column > fit_y:
        raise ValueError("단면이 유효범위 800 x 560 mm를 벗어납니다. 축척이나 줄 수를 확인하세요.")
    count = cfg.per_column or min(len(rows), fit_y)
    cols = cfg.columns or min(ceil(len(rows)/count), fit_x)
    # RP 기본자료에서 1줄 2단 지정 후 마지막 한 단면까지 같은 장에 놓인 경우.
    # F7·저장 배치·수동 번호에는 입력한 줄 수를 그대로 사용한다.
    if type(cfg.wrap_last) is not bool:
        raise ValueError("마지막 단면의 배치 설정을 확인하세요.")
    if (p.layout >= 8 and cfg.wrap_last and cfg.columns == 1 and cfg.per_column == 2
            and len(rows) == count+1
            and cfg.column_counts is None and cfg.number_mode == NUMBER_MODES[0]
            and fit_x >= 2):
        cols = 2
    sizes = [min(count, len(rows)-i) for i in range(0, len(rows), count)]
    if compact and not cfg.columns and not cfg.per_column and cfg.column_counts is None:
        cols = min(2, ceil(len(rows)/4))
        sizes = []
        left = len(rows)
        while left:
            count = 4 if len(sizes) % 2 == 0 else 5
            sizes.append(min(count, left))
            left -= sizes[-1]
    if cfg.column_counts is not None:
        sizes = cfg.column_counts
        if (not isinstance(sizes, list) or any(type(n) is not int or not 1 <= n <= fit_y for n in sizes)
                or sum(sizes) != len(rows)):
            raise ValueError("세로줄별 단면수와 출력 범위 또는 용지 높이를 확인하세요.")
    p.columns, p.capacity, p.sizes = cols, fit_y, sizes.copy()
    p.numbers = cfg.sheet_numbers(ceil(len(sizes)/cols))
    cells = [(j, k, n) for j, n in enumerate(sizes) for k in range(n)]
    # RP의 3열 평탄 단면은 표 중심과 선 중심이 다르고 같은 단의 계획선을 맞춘다.
    three = p.layout >= 6 and cols == 3 and width <= 770/3
    def use_gap(r):
        if cfg.rp_gap is not None:
            return cfg.rp_gap
        line = r["design"]
        g = ground(r)
        depth = (r["ground_z_m"]-line[0][1])*sy
        return (p.layout >= 8 and drawing and table and not cfg.ground_only
                and cfg.horizontal == cfg.vertical == 100 and cols in (1, 3)
                and r["surface"] == line and r["ground"] == r["stripped"] and not r.get("cad_lines")
                and g[0][0] < line[0][0] < 0 < line[-1][0] < g[-1][0]
                and (line[1][0]-line[0][0])*sx > .5 and 0 < depth <= 10
                and all(z == line[0][1] for _, z in line) and all(z == r["ground_z_m"] for _, z in g))

    common = {}
    if three and drawing and not cfg.ground_only and table:
        for r, (j, k, n) in zip(rows, cells, strict=True):
            if not use_gap(r):
                continue
            key = j//cols, k, n
            depth = (r["ground_z_m"]-r["design"][0][1])*sy
            common[key] = max(common.get(key, depth), depth)
    for r, (j, level, size) in zip(rows, cells, strict=True):
        page, col = divmod(j, cols)
        if p.layout >= 5:
            count = size  # 빈 칸을 남기지 않고 각 줄 안에서 아래부터 균등 배치
        if col == level == 0:
            p.frame(page, cfg, warning)
            if table and use_rp_table:
                p.text("표제목문자", (page*840+400, 538),
                       ("토사절토(㎡)  ·  노반준비공 절토 / 거적 절토(m)  ·  나머지 미산정" if "base_m" in r
                        else "채택 면적(㎡)  토사·리핑암·노체·노상  /  자동 0 생략  /  그 외 공종 미산정"), 2.5, width=320)
        inset = 14 if three or (p.layout >= 3 and cols == 2 and width <= 385) else 0
        table_x = page*840+1.5+inset+(col+.5)*(798-2*inset)/cols
        centered = compact and col == 0 and j == len(sizes)-1 and cols == 2
        if centered:
            table_x = page*840+400.5
        gap = use_gap(r)
        aligned = gap and bool(common)
        cx = floor(table_x) if aligned else table_x
        cy = 12+(level+.5)*520/count
        gy = cy+min((down+(66 if table else 0)-up)/2+(12 if drawing and table else 0), 260/count-up-4)
        if compact:
            gy = cy+50
        top = gy-down
        if compact and mixed:
            # 혼합 단면의 실제 높이와 표 66 mm, 간격 6 mm를 배치 칸 안에 둔다.
            low, high = extent(r)
            gy = cy+(72-low-high)/2
            top = gy+low-6
        base = r["ground_z_m"]
        if p.layout >= 3 and gap and drawing and not cfg.ground_only and table:
            # 평탄 절토의 경계선은 지반 위 20, 표는 수평 계획선 아래 20에서 시작한다.
            depth = (base-r["design"][0][1])*sy
            gy = cy+45+depth/2
            if aligned:
                gy = cy+45+depth-common[page, level, count]/2
            top = gy-depth-20
            if top-66 < 12+level*520/count or gy+20 > 12+(level+1)*520/count:
                raise ValueError("평탄 절토 표시가 배치 칸을 벗어납니다. 줄당 단면수를 줄이세요.")
        start = len(p.space)
        p.positions.append(dict(station=r["station_m"], face=r["face"], page=page+1,
                                center_x=table_x, ground_y=gy, elevation=base, label=caption(r),
                                foot=top-66 if table else top-3))
        if p.layout >= 5:
            p.positions[-1].update(column=col+1, level=level+1)
        if aligned:
            p.positions[-1]["axis_x"] = cx
        reach = max(abs(x*sx+cx-table_x) for _, pts in paths(r) for x, _ in pts) if drawing else 0
        p.pick_widths.append(min((798-2*inset)/cols, max(204, 2*reach+16)))
        if p.numbers:
            p.positions[-1]["drawing_number"] = p.numbers[page]
        def xy(x, z):
            point = cx+x*sx, gy+(z-base)*sy
            # DWG 재저장 시 이진 부동소수점이 검산 자릿수의 경계를 넘지 않도록 한다.
            return tuple(round(v, 7) for v in point) if "cross_detail" in r else point
        if drawing:
            if cfg.grid:
                for j in range(ceil(-half/10), floor(half/10)+1):
                    p.line("보조그리드선", (cx+10*j, top), (cx+10*j, gy+up))
                for j in range(ceil(-down/10), floor(up/10)+1):
                    p.line("보조그리드선", (cx-half, gy+10*j), (cx+half, gy+10*j))
            p.line("중심선", (cx, gy-1), (cx, gy+1))
            for layer, pts in paths(r):
                if layer in ("사용자요소", "측구구조물"):
                    p.line(layer, xy(*pts[0]), xy(*pts[1]))
                else:
                    if layer in ("땅깎기선", "흙쌓기선"):
                        # 한 장 분리 시 원점 이동과 DXF 정밀도에 영향받지 않는 형상.
                        p.slope_shapes.append([(x*sx, (z-base)*sy) for x, z in pts])
                        # 관찰한 평지 전단면 절토의 장별 출력 관행. 수량·절성토 판정과 분리한다.
                        if compact and (level+1 < size or col+1 < cols and j+1 < len(sizes)):
                            layer = "흙쌓기선"
                    points = [xy(x, z) for x, z in pts]
                    if gap and layer == "횡단계획선":
                        # RP 평탄 절토에서 관찰한 도면 간격만 적용한다. 수직 경계·설계 좌표는 유지한다.
                        x, y = points[0]
                        if (r["surface"] != r["design"] or not all(zy == y for _, zy in points)
                                or not y < gy or points[1][0] - x <= .5
                                or not all(z == base for _, z in ground(r))):
                            raise ValueError(f'{caption(r)}은 좌측 표시 간격을 검증한 평탄 절토 조건이 아닙니다.')
                        points[0] = (x+.5, y)
                        p.positions[-1]["left_gap_mm"] = .5
                    if "cross_detail" in r and layer == "횡단계획선":
                        for a, b in pairwise(points):
                            p.line(layer, a, b)
                    else:
                        p.path(layer, points)
            if not cfg.ground_only:
                for index, step in ((0, 1), (-1, -1)):
                    if "cross_detail" in r:
                        continue
                    x, z = r["design"][index]
                    x0, z0 = r["design"][index+step]
                    # 사면 교점에 수직 벽을 덧그리지 않는다. 실제 마지막 선분의 비율을 기입한다.
                    if (abs(x) > abs(r["surface"][index][0]) and x != x0 and z != z0
                            and tuple(r["stripped"][index]) == (x, z)):
                        grade = abs((x-x0)/(z-z0))
                        angle = degrees(atan2((z-z0)*sy, (x-x0)*sx))
                        angle = (angle+90) % 180 - 90
                        px, py = xy((x+x0)/2, (z+z0)/2)
                        p.text("횡단계획선", (px, py+3), f"1:{grade:.3g}", 2, angle, 10)
                    else:
                        # 한 줄과 세 줄의 평탄 절토 원도에서 세로선은 지반 아래 30 mm까지다.
                        fixed = (p.layout >= 7 and aligned) or (p.layout >= 8 and gap and cols == 1 and table)
                        bottom = gy-30 if fixed and down == 30 else top
                        p.line("횡단계획선", (cx+x*sx, gy+up), (cx+x*sx, bottom))
            last = -1e99
            leaders = []
            marks = ground(r)
            # 평탄한 자동 지형에서만 불필요한 TIN 교차점의 반복 표기를 줄인다.
            # RP 합성 원도의 단면 끝 표기는 횡거리/중심 지반고 차다.
            ends_only = (p.layout == 15 and (use_rp_table or compact) and table and not cfg.ground_only
                         and r.get("ground_source") == "terrain" and not r.get("feature_ids")
                         and not r.get("entered_ground") and all(z == base for _, z in marks))
            if ends_only:
                marks = [marks[0], marks[-1]]
            elif (r.get("cross_detail", {}).get("auto_gutter") and r.get("ground_source") == "terrain"
                  and not r.get("feature_ids") and not r.get("entered_ground")):
                # 한 직선 위의 TIN 내부 교차점은 표고를 반복 기입하지 않는다.
                # 지반선 자체와 경사가 달라지는 단면의 모든 절점은 그대로 둔다.
                x0, z0 = marks[0]
                x1, z1 = marks[-1]
                if x1 > x0 and all(abs(z-z0-(z1-z0)*(x-x0)/(x1-x0)) < 1e-9 for x, z in marks):
                    marks = [marks[0], marks[-1]]
            for x, z in marks:
                px, py = xy(x, z)
                if abs(x) > 1e-8 and px-last >= 3:
                    if p.layout >= 4:
                        value = z-base if ends_only else z
                        leaders.append((px, py+1, f"{abs(x):.2f}/{value:.2f}"))
                    else:
                        p.text("인출문자", (px+8.5, py+4), f"{abs(x):.2f}/{z:.2f}", 2, 17.19, 13)
                    last = px
            if p.layout >= 12 and leaders and all(z == base for _, z in ground(r)):
                # 평탄 지반의 촘촘한 측점은 횡거리를 고정하고 두 줄로 나눈다.
                # 경사 지반과 두 줄로도 겹치는 곳은 기존 출력 전 점검에 남긴다.
                lift = 6
                lower = upper = float("inf")
                for j in reversed(range(len(leaders))):
                    x, y, text = leaders[j]
                    end = x + len(text)*2*(2/3)*.7 + .5
                    # 인접 지반점 간격보다 더 멀리 옮기면 어느 점인지 혼동할 수 있다.
                    clear = not j or x-leaders[j-1][0] >= lift
                    if clear and end > lower and end <= upper and min(lower, upper)-x >= lift:
                        leaders[j] = x, y+lift, text
                        upper = x
                    else:
                        lower = x
            if ends_only:
                # 0.00을 절대표고로 오독하지 않도록 해당 단면의 표에 기준을 명시한다.
                p.text("표제목문자", (table_x-35, top-3), "끝점 거리/고저차(m)", 1.8, width=29)
            for px, py, text in leaders:
                p.text("인출문자", (px, py), text, 2, degrees(.3),
                       align=TextEntityAlignment.LEFT, factor=2/3)
        if table and use_rp_table:
            draw_table(p, r, table_x, top, caption(r))
        elif table:
            _table(p, r, table_x, top)
        else:
            p.text("표제목문자", (cx, top), caption(r), 3.5)
        bounds = (page*840+1.5+col*798/cols, 12+level*520/count, 798/cols, 520/count)
        if compact:
            # 지반 기준점이 올라간 5단은 표 하단 여유 6 mm를 인출문자 쪽으로 나눈다.
            bounds = (page*840+1.5+(0 if centered else col*798/cols),
                      12+level*520/count+(5 if count == 5 and not mixed else 0), 798 if centered else 798/cols, 520/count)
        p.layout_checks.append(check_section(p.positions[-1], p.space[start:], bounds, table))


def _profile(p, rows, project, cfg, warning, interval):
    rp = p.layout >= 10
    profile = build_profile(project["profile"])
    breaks = _vertical(project["profile"])[0]
    sx, sy = 1000/cfg.horizontal, 1000/cfg.vertical
    unique = []
    for r in rows:
        if abs(profile.at(r["station_m"])-r["design_z_m"]) > 1e-7:
            raise ValueError("계획고와 종단면의 중심 표고가 다릅니다.")
        if unique and unique[-1]["station_m"] == r["station_m"]:
            if unique[-1]["ground_z_m"] != r["ground_z_m"]:
                raise ValueError("직전·직후 지반고가 다른 측점은 일괄 도서로 확인하세요.")
            continue
        unique.append(r)
    if len(unique) < 2:
        raise ValueError("종단면도에는 서로 다른 두 측점 이상이 필요합니다.")
    first = page = 0
    while first+1 < len(unique):
        last = first
        start = unique[first]["station_m"]
        while last+1 < len(unique) and (unique[last+1]["station_m"]-start)*sx <= 690:
            last += 1
        if last == first:
            raise ValueError("종단 한 구간이 용지보다 깁니다. 수평 축척을 확인하세요.")
        group = unique[first:last+1]
        ground = [(r["station_m"], r["ground_z_m"]) for r in group]
        design = _segment(profile, breaks, start, ground[-1][0], sy)
        zs = [z for _, z in ground+design]
        pole = cfg.pole if cfg.pole is not None else floor(min(zs))-max(1, floor(50/sy))
        if min(zs) < pole or (max(zs)-pole)*sy > 340:
            raise ValueError("폴 최하단 높이나 종단 수직 축척을 확인하세요.")
        p.frame(page, cfg, warning)
        x0 = page*840+85
        def xy(s, z):
            return x0+(s-start)*sx, 145+(z-pole)*sy
        xs = [xy(s, z)[0] for s, z in ground]
        p.path("종단지반선", [xy(s, z) for s, z in ground])
        p.path("종단계획선", [xy(s, z) for s, z in design])
        step = max(1, ceil((100 if rp else 10)/sy))
        if rp:
            p.line("기타일반선(가늠)", (x0, 145), (xs[-1], 145))
            ticks = [pole]
            tick = (floor(pole/step)+1)*step
            extent = min(340, max(200, (max(zs)-pole)*sy))
            while (tick-pole)*sy <= extent:
                ticks.append(tick)
                tick += step
            for z in ticks:
                y = 145+(z-pole)*sy
                p.text("표내용문자", (x0-7, y+1.5), f"{z:.2f}", 2.5, align=TextEntityAlignment.RIGHT)
                p.line("보조그리드선", (x0-6, y), (xs[-1] if cfg.grid else x0, y))
            p.line("보조그리드선", (x0-6, 145), (x0-6, 145+extent))
        for delta in range(0, ceil(max(zs)-pole)+step, step) if not rp else ():
            y = 145+delta*sy
            if y > 495:
                break
            p.text("표내용문자", (x0-13, y), f"{pole+delta:g}", 3)
            p.line("표주요선", (x0-6, y), (x0, y))
            if cfg.grid:
                p.line("보조그리드선", (x0, y), (xs[-1], y))
        if not rp:
            p.line("표주요선", (x0-6, 145), (x0-6, 485))
        left, divider, right = (x0-65, x0-15, xs[-1]+10) if rp else (x0-60, x0-20, xs[-1]+7)
        columns = ("평면선형", "측점", "누가거리", "지반고", "계획고", "절토고", "성토고", "종단선형")
        for i, label in enumerate(columns):
            p.text("표제목문자", (x0-40, 22.5+15*i), label, 4)
        for n in range(9):
            y = 15+15*n
            p.line("표주요선", (left, y), (right, y))
        for x in (left, divider, right):
            p.line("표주요선", (x, 15), (x, 135))
        if rp:
            # 종곡선 안의 현 기울기를 일정 구배로 표시하지 않는다.
            nodes = project["profile"]
            for a, b in zip(nodes, nodes[1:]):
                if a.get("curve_length_m") or b.get("curve_length_m"):
                    continue
                lo, hi = max(start, a["station_m"]), min(ground[-1][0], b["station_m"])
                length = hi-lo
                if length <= 0:
                    continue
                delta = profile.at(hi)-profile.at(lo)
                center = x0+((lo+hi)/2-start)*sx+.3
                width = length*sx-3.4
                if width < 4:
                    p.issues.append("종단 구배 문자 간격 부족 · 수평 축척 분모를 줄이세요.")
                    continue
                for y, text in ((130.85, f"S={100*delta/length:.4f}%"),
                                (120.85, f"H={abs(delta):.2f} L={length:.2f}")):
                    p.text("표내용문자", (center, y), text, 2.5, width=width,
                           align=TextEntityAlignment.CENTER, factor=.6)
        indices = [j for j, r in enumerate(group)
                   if not rp or not cfg.interval or abs(r["station_m"]-round(r["station_m"]/cfg.interval)*cfg.interval) < 1e-6]
        if not indices:
            raise ValueError("해당 구간에 텍스트 간격의 배수인 측점이 없습니다. 간격을 줄이거나 0을 지정하세요.")
        spacing = {}
        for i, j in enumerate(indices):
            spacing[j] = min((abs(xs[j]-xs[indices[k]]) for k in (i-1, i+1)
                              if 0 <= k < len(indices)), default=15)
        for j, (r, x) in enumerate(zip(group, xs)):
            gh, fh = r["ground_z_m"], r["design_z_m"]
            s = r["station_m"]
            p.positions.append(dict(page=page+1, station=s, x=x, pole=pole, y=xy(s, fh)[1]))
            p.line("수직그리드", (x, 145), xy(s, max(gh, fh)))
            if j not in spacing:
                continue
            size = min(2.5 if rp else 2.6, .72*spacing[j])
            if size < .8:
                raise ValueError("종단 수치표의 측점이 너무 가깝습니다. 수평 축척 분모를 줄이세요.")
            station = caption(r)
            if rp and interval and abs(s-round(s/interval)*interval) < 1e-6:
                station = f"No   {round(s/interval)}"
            for i, label in enumerate((station, f"{s:.2f}", f"{gh:.2f}", f"{fh:.2f}",
                                       f"{gh-fh:.2f}" if gh>fh else "", f"{fh-gh:.2f}" if fh>gh else "",
                                       f"{fh:.3f}")):
                if not rp:
                    p.text("표내용문자", (x, 37.5+i*15), label, size, 90, 13)
                elif i == 6:
                    p.text("표내용문자", (x+size/2, 127.5), label, size, 90, 13,
                           align=TextEntityAlignment.CENTER, factor=.6)
                else:
                    p.text("표내용문자", (x+size*.52, 44+i*15), label, size, 90, 13,
                           align=TextEntityAlignment.RIGHT)
        first, page = last, page+1


def station_text_width(d):
    return sum(1.35 if ord(c) > 127 else .8 for c in d.text)*d.height


def _fit_station_labels(p):
    """출력 순서상 이웃한 수평 측점 문자의 정렬점과 높이를 고정한다."""
    for first, second in pairwise(p.space.query('TEXT[layer=="측점문자"]')):
        a, b = first.get_placement()[1], second.get_placement()[1]
        height = max(first.dxf.height, second.dxf.height)
        if abs(a.y-b.y) >= 1.25*height:
            continue
        # 맑은 고딕 숫자·기호의 예상 폭과 글자 사이 여백. 너무 가까우면 압축을 멈춘다.
        half = (station_text_width(first.dxf)+station_text_width(second.dxf))/2
        factor = (abs(a.x-b.x)-.4*height)/half
        if factor < .55:
            p.issues.append(f"{first.dxf.text}~{second.dxf.text} 측점 문자 간격 부족 · 측점 표시간격을 늘리세요.")
        for label in (first, second):
            label.dxf.width = min(label.dxf.width, max(.55, factor))


def _plan(p, rows, project, line, cfg, warning):
    rp = p.layout >= 11
    if type(cfg.extra_marks) is not bool or type(cfg.plan_marks) not in (bool, type(None)):
        raise ValueError("주·보조 측점 표시를 확인하세요.")
    if type(cfg.ip_boxes) is not bool:
        raise ValueError("IP 박스 출력 여부를 확인하세요.")
    if (type(cfg.grid_labels) is not int or not 1 <= cfg.grid_labels <= 1000
            or type(cfg.shoulders) is not bool or type(cfg.plan_step) not in (float, int)
            or not isfinite(cfg.plan_step) or not .01 <= cfg.plan_step <= 100000):
        raise ValueError("도각 표기 간격, 길어깨 출력과 계산간격을 확인하세요.")
    if rp:
        p.doc.linetypes.add("CONTIN", pattern=[0.], description="연속선")
        for layer in ("도각선", "도각좌표문자", "선형중심선", "길어깨선", "주보조측점심볼",
                      "측점문자", "IP문자", "IP심볼"):
            p.doc.layers.get(layer).dxf.linetype = "CONTIN"
    data = geometry(rows, line, project["templates"])
    if p.kind == "계획평면도":
        p.issues.extend(data["issues"])
    axis = data["axis_cad"]
    pts = [v for seg in data["segments"] for v in seg["axis"]]
    step = cfg.grid_step
    if step:
        def ticks(values):
            a, b = floor(min(values)/step)-1, floor(max(values)/step)+(2 if rp else 3)
            if b-a > 500:
                raise ValueError("도각 1개의 거리를 늘리세요.")
            return [i*step for i in range(a, b+1)]
        xs, ys = ticks([v[0] for v in pts]), ticks([v[1] for v in pts])
        if len(xs)*len(ys) > 5000:
            raise ValueError("도각이 너무 많습니다. 도각 1개의 거리를 늘리세요.")
        for i, x in enumerate(xs):
            if rp:
                for j, y in enumerate(ys):
                    if i+1 < len(xs):
                        p.line("도각선", (x, y), (xs[i+1], y))
                    if j+1 < len(ys):
                        p.line("도각선", (x, y), (x, ys[j+1]))
                    if not i % cfg.grid_labels and not j % cfg.grid_labels:
                        p.text("도각좌표문자", (x+2, y+2), f"{x:g}", 3, 270, align=TextEntityAlignment.RIGHT)
                        p.text("도각좌표문자", (x-2, y+2), f"{y:g}", 3, align=TextEntityAlignment.RIGHT)
                continue
            p.line("도각선", (x, ys[0]), (x, ys[-1]))
            for y in ys:
                p.text("도각좌표문자", (x+2, y+10), f"{x:g}", 2, 270)
                p.text("도각좌표문자", (x-8, y+5), f"{y:g}", 2)
        if not rp:
            for y in ys:
                p.line("도각선", (xs[0], y), (xs[-1], y))
    p.space.add_lwpolyline(axis, format="xyb", dxfattribs={"layer": "선형중심선"})
    detailed = p.kind == "계획평면도" and "cross_detail" in rows[0]
    if detailed:
        road_detail_plot.draw_plan(p, rows, line, cfg, data["segments"])
    remaining = 200000
    for side in (() if detailed else ("left", "right")):
        sign = -1 if side == "left" else 1
        for seg, a, b in zip(data["segments"], rows, rows[1:]):
            edge = seg[side+"_edge"]
            if not rp:
                p.path("길어깨선", edge)
            elif cfg.shoulders and edge:
                # 설계 코어가 만든 꺾임을 유지하면서 긴 직선만 추가 분할한다.
                sampled = [edge[0]]
                for start, end in zip(edge, edge[1:]):
                    n = max(1, ceil(dist(start, end)/cfg.plan_step-1e-9))
                    remaining -= n
                    if remaining < 0:
                        raise ValueError("길어깨선 점이 너무 많습니다. 계산간격을 늘리세요.")
                    sampled.extend((start[0]+(end[0]-start[0])*k/n, start[1]+(end[1]-start[1])*k/n)
                                   for k in range(1, n))
                    sampled.append(end)
                p.path("길어깨선", sampled)
            if p.kind == "계획평면도" and seg["axis"]:
                # 절성토경계는 실제 계산선 끝을 잇는다. 사면의 지반 교점과 구분한다.
                index = 0 if sign < 0 else -1
                ends = [(r["e_m"]+r["right_e"]*r["design"][index][0],
                         r["n_m"]+r["right_n"]*r["design"][index][0]) for r in (a, b)]
                if seg[side+"_toe"]:
                    p.path("절성토경계", seg[side+"_toe"])
                elif all(abs(r["design"][index][0]-sign*r[side+"_width_m"]) < 1e-7 for r in (a, b)):
                    p.path("절성토경계", seg[side+"_edge"])
                elif len(seg["axis"]) == 2:
                    p.path("절성토경계", ends)
                else:
                    raise ValueError("곡선부의 토공 끝선 연결을 확인하세요.")
    show_ips = p.kind == "계획평면도" and p.layout >= 13
    marks = show_ips and p.layout >= 14 and cfg.plan_marks is not False
    if marks:
        draw_marks(p, line, rows, cfg, caption)
    for i, row in enumerate(rows):
        x, y = row["e_m"], row["n_m"]
        p.positions.append(dict(station=row["station_m"], face=row["face"], x=x, y=y))
        if marks:
            continue
        if not show_ips and i in (0, len(rows)-1):
            p.space.add_circle((x, y), 1., dxfattribs={"layer": "IP심볼"})
            # 시·종점 기호는 각 측점의 진행 방향을 따라 도로 바깥에 놓는다.
            along = (6 if rp else 11)*(1 if i else -1)
            anchor = x-along*row["right_n"], y+along*row["right_e"]
            if rp:
                p.text("IP문자", anchor, "BP" if not i else "EP", 3.5,
                       align=TextEntityAlignment.RIGHT if anchor[0] < x else TextEntityAlignment.LEFT)
            else:
                p.text("IP문자", anchor, "BP" if not i else "EP", 2.4)
        if rp:
            s = row["station_m"]
            if not cfg.chain or abs(s-round(s/cfg.chain)*cfg.chain) < 1e-6 or i in (0, len(rows)-1):
                p.line("주보조측점심볼", (x-row["right_e"], y-row["right_n"]), (x+row["right_e"], y+row["right_n"]))
            if not cfg.interval or abs(s-round(s/cfg.interval)*cfg.interval) < 1e-6:
                p.text("측점문자", (x-.5*row["right_e"], y-.5*row["right_n"]),
                       caption(row), 2, align=TextEntityAlignment.CENTER)
            continue
        if (p.kind == "선형도" or not cfg.chain or i in (0, len(rows)-1)
                or abs((row["station_m"]-rows[0]["station_m"])/cfg.chain
                       - round((row["station_m"]-rows[0]["station_m"])/cfg.chain)) < 1e-7):
            p.line("주보조측점심볼", (x-row["right_e"], y-row["right_n"]), (x+row["right_e"], y+row["right_n"]))
            p.text("측점문자", (x-4, y+1.5), caption(row), 1.5, width=8)
    if p.layout >= 12 and not marks:
        _fit_station_labels(p)
    if show_ips:
        draw_ips(p, line, rows[0]["axis_station_m"], rows[-1]["axis_station_m"], cfg.ip_boxes, step)
        apply_moves(p, cfg.plan_moves)
    if warning:
        top = ys[-1]+20 if step else max(v[1] for v in pts)+20
        p.text("표제목문자", (pts[0][0], top), warning, 1.5, width=40)


def _drawing_items(source, project, rows, tracked):
    """단순 도로도 공종판과 같은 입력 변환과 형상 검사를 통과해야 채택값을 쓴다."""
    from designcore.project import parse_json
    from . import road_mass
    from .road_mass_example import from_road
    if source.name.lower() == "history.json":
        source = source.parent/"input/road.json"
        tracked[source] = sha256(source)
        project = parse_json(source.read_text(encoding="utf-8-sig"))
    data = from_road(project, source, tracked, keep_edges=True)
    calculated = road_mass.compute(data, source.parent, tracked)["sections"]
    road_mass.verify_sections(rows, calculated)
    for row, result in zip(rows, calculated):
        row.update(derived_mass=True, **{k: result[k] for k in ("area_m2", "volume_m3", "auto_m2", "waste_m2")})


class Source:
    def __init__(self, path, digest, revision):
        self.path = _file(Path(path).absolute())
        if sha256(self.path) != digest:
            raise ValueError("저장한 설계 입력이 달라졌습니다.")
        doc, self.project, record, self.revision, self.line = road_input(self.path)
        self.station_interval = self.project["alignment"].get("station_interval_m", getattr(doc, "interval", None))
        if revision != self.revision:
            raise ValueError("작도할 설계 판번호가 다릅니다.")
        self.tracked = {**doc.tracked, self.path: digest}
        self.warning = notice(record.get("terrain_review"))
        self.item_issue = ""
        self.rows = [dict(r, sheet_id=str(i+1), sheet_label=caption(r)) for i, r in enumerate(record["sections"])]
        publication.check_stations(self.rows)
        self.ledger, self.review = publication.ledger(self)
        self.detail_table = road_detail_items.ledger(self.project, self.rows)
        self.detail_rows = (list(road_detail_items.drawing_rows(self.rows, self.detail_table))
                            if self.detail_table else self.rows)
        if any(r["issue"] or not r["design"] or r.get("terrain_span", {}).get("blocked") or
               r["cut_m2"] is None for r in self.rows):
            raise ValueError("미산정 단면이나 측선 사이 지형 결측을 먼저 확인하세요.")
        _verify_inputs(self.tracked)
        if self.project["schema_version"] == "KPG-road/1":
            try:
                _drawing_items(self.path, self.project, self.rows, self.tracked)
            except ValueError as exc:
                self.item_issue = f"공종 미산정 · {exc}"
            _verify_inputs(self.tracked)

    def native_detail(self, kind, cfg, layout=None):
        if cfg.rp_detail is not None and type(cfg.rp_detail) is not bool:
            raise ValueError("상세 작도 설정을 확인하세요.")
        plan = kind == "계획평면도" and layout in (None, 16) and "cross_detail" in self.project
        flat = (kind == "횡단면도" and self.project.get("cross_detail", {}).get("auto_gutter")
                and all(z == r["ground_z_m"] for r in self.rows for _, z in r["ground"]))
        if (cfg.rp_detail is False or cfg.detail_style is not None
                or kind not in ("횡단면도", "계획평면도") or not (plan or flat or self.detail_table)):
            return False
        curves = self.line.curves
        return (len(curves) == 2 and curves[0].direction != curves[1].direction
                and hasattr(curves[0], "ts_m") and not hasattr(curves[1], "ts_m")
                and len({r[s+"_width_m"] for s in ("left", "right") for r in self.rows}) == 1)

    def draw(self, kind, cfg, *, layout=None):
        if layout is None:
            layout = 13 if kind == "계획평면도" else 12
            if kind == "횡단면도" and "cross_detail" in self.project:
                layout = 15
            if kind == "계획평면도" and (cfg.plan_moves is not None or cfg.plan_marks is not None
                                      or cfg.first or cfg.last is not None or len(self.line.curves) > 1
                                      or any(hasattr(c, "ts_m") for c in self.line.curves)):
                layout = 14
            if kind == "계획평면도" and "cross_detail" in self.project and cfg.detail_style is None:
                layout = 16
        if layout == 16 and (kind != "계획평면도" or "cross_detail" not in self.project):
            raise ValueError("상세 계획평면도 전용 도면 서식입니다.")
        if layout < 14 and (cfg.plan_moves is not None or cfg.plan_marks is not None or not cfg.extra_marks):
            raise ValueError("계획평면도 전용 설정입니다.")
        if cfg.column_counts is not None and (kind != "횡단면도" or layout < 5):
            raise ValueError("이 형식에는 세로줄 배치를 적용할 수 없습니다.")
        if kind not in KINDS or cfg.form not in FORMS:
            raise ValueError("도면 종류와 출력 양식을 확인하세요.")
        if (not all(type(n) is int and 1 <= n <= 10000 for n in (cfg.horizontal, cfg.vertical))
                or not all(type(n) is int and n >= 0 for n in (cfg.columns, cfg.per_column))
                or not all(isfinite(n) and n >= 0 for n in (cfg.interval, cfg.chain, cfg.grid_step))
                or (cfg.pole is not None and not isfinite(cfg.pole))):
            raise ValueError("축척, 간격, 줄 수와 기준 높이를 확인하세요.")
        last = len(self.rows)-1 if cfg.last is None else cfg.last
        if not 0 <= cfg.first <= last < len(self.rows):
            raise ValueError("시작측점과 끝측점 순서를 확인하세요.")
        if layout == 15 and (kind != "횡단면도" or "cross_detail" not in self.project):
            raise ValueError("상세 횡단 전용 도면 서식입니다.")
        source_rows = self.detail_rows if layout == 15 else self.rows
        rows = source_rows[cfg.first:last+1]
        if kind == "계획평면도" and rows[0]["axis_station_m"] >= rows[-1]["axis_station_m"]:
            raise ValueError("계획평면도 시작측점과 끝측점은 서로 다른 위치를 선택하세요.")
        if cfg.selection is not None:
            order = cfg.selection
            if (kind != "횡단면도" or not isinstance(order, list) or not order or cfg.interval or cfg.first
                    or last != len(self.rows)-1
                    or any(type(i) is not int or not 0 <= i < len(self.rows) for i in order)
                    or len(set(order)) != len(order)):
                raise ValueError("임의 횡단면의 측점 순서, 중복 및 범위를 확인하세요.")
            rows = [source_rows[i] for i in order]
        p = Plot(kind, layout)
        p.native_detail = self.native_detail(kind, cfg, layout) and layout >= 14
        if kind == "계획평면도" and p.native_detail:
            p.native_detail = cfg.plan_step == 1 and cfg.first == 0 and last == len(self.rows)-1
            if p.native_detail:
                p.issues.append("평면 표시용 측구선 간소화 · 원 정점과 최대 0.125 m 차이")
        if "cross_detail" in self.project:
            layers = {"횡단면도": {"측구구조물": 3, "땅깎기선": 4, "흙쌓기선": 4},
                      "계획평면도": {"중앙분리대선": 4, "L형측구1": 3, "절토사면": 1, "성토사면": 3}}
            for layer, color in layers.get(kind, {}).items():
                p.doc.layers.add(layer, color=color)
        if kind == "횡단면도":
            if layout == 15:
                p.doc.units = ezdxf.units.M
            if layout == 15 and self.detail_table and cfg.form != FORMS[1]:
                p.issues.append("공종별 검산 3종 · 평지 전단면 토사 절토 가정")
            elif self.item_issue and cfg.form != FORMS[1]:
                p.issues.append(self.item_issue)
            if cfg.interval:
                def on_chain(r):
                    n = (r["station_m"]-rows[0]["station_m"])/cfg.interval
                    return abs(n-round(n)) < 1e-7
                rows = [r for r in rows if on_chain(r) or r["station_m"] == rows[-1]["station_m"]]
            _cross(p, rows, cfg, self.warning)
            if p.native_detail:
                p.issues.append("장별 사면 도면층은 절성토 판정과 다를 수 있습니다.")
        elif kind == "종단면도":
            _profile(p, rows, self.project, cfg, self.warning, self.station_interval)
        else:
            _plan(p, rows, self.project, self.line, cfg, self.warning)
        if cfg.detail_style is not None:
            from .road_reference import apply
            if "cross_detail" not in self.project:
                raise ValueError("상세 횡단에서만 측구·사면을 참조할 수 있습니다.")
            apply(p, cfg.detail_style)
        zoom.extents(p.space, factor=1.05)
        return p

    def single_sheet(self, cfg, plot, page):
        """현재 장을 원점으로 옮겨 독립 발행한다. 저장판 전체와 기존 배치에는 쓰지 않는다."""
        if plot.kind != "횡단면도" or not 1 <= page <= plot.positions[-1]["page"]:
            raise ValueError("출력할 횡단면도 쪽을 확인하세요.")
        positions = [p for p in plot.positions if p["page"] == page]
        indices = {(r["station_m"], r["face"]): i for i, r in enumerate(self.rows)}
        selection = [indices[p["station"], p["face"]] for p in positions]
        start = (page-1)*plot.columns
        sizes = plot.sizes[start:start+plot.columns]
        one = replace(cfg, selection=selection, first=0, last=None, interval=0,
                      columns=plot.columns, per_column=max(sizes), column_counts=sizes)
        if cfg.number_mode == NUMBER_MODES[1]:
            one = replace(one, rp_start=True, number_offset=plot.numbers[page-1])
        elif cfg.number_mode == NUMBER_MODES[2]:
            one = replace(one, manual_numbers=cfg.manual_numbers.split(",")[page-1])
        saved = self.draw(plot.kind, one)
        for a, b in zip(positions, saved.positions, strict=True):
            if (a["label"] != b["label"] or a.get("drawing_number") != b.get("drawing_number")
                    or any(abs(a[k]-b[k]) > 1e-7 for k in ("ground_y", "foot"))
                    or any(abs(a.get(k,a["center_x"])-b.get(k,b["center_x"])-840*(page-1)) > 1e-7
                           for k in ("center_x", "axis_x"))):
                raise ValueError("한 장으로 분리하면 위치가 바뀝니다. 전체 배치로 출력하세요.")
        return one

    def publish(self, folder, settings, *, name=None, include_table=None):
        protected = self.path.parent
        if protected.name == "input":
            protected = protected.parent
        outside(folder, protected)
        if not settings:
            raise ValueError("도면을 선택하세요.")
        if name is not None and len(settings) != 1:
            raise ValueError("일괄 출력은 종류별 도면 이름을 사용합니다.")
        table_kind = "횡단면도" if "횡단면도" in settings else next(iter(settings))
        if include_table is None:
            include_table = (table_kind == "횡단면도" and settings[table_kind].form != FORMS[1])
        def build(target):
            _verify_inputs(self.tracked)
            report = dict(revision=self.revision, source_sha256=self.tracked[self.path],
                          project_key=publication.project_key(self), drawings={})
            for kind, cfg in settings.items():
                plot = self.draw(kind, cfg)
                path = target/((publication.stem(name) if name is not None else kind)+".dxf")
                records = publication.inspect_plot(self, plot, cfg)
                if include_table and kind == table_kind:
                    report["table"] = publication.attach_table(target, self, plot, records)
                plot.doc.saveas(path)
                saved = ezdxf.readfile(path)
                audit = saved.audit()
                if (audit.has_errors or audit.has_fixes or saved.units != plot.doc.units
                        or len(saved.modelspace()) != len(plot.space)):
                    raise ValueError(f"{kind} DXF 검증에 실패했습니다.")
                report["drawings"][kind] = dict(layout=plot.layout, options=asdict(cfg), positions=plot.positions, units=saved.units,
                                                issues=plot.issues, entities=len(plot.space), sha256=sha256(path),
                                                file=path.name, layers=sorted({e.dxf.layer for e in plot.space}),
                                                coordinates=("도면 mm · 삽입 m" if plot.layout == 15 else
                                                             "도면 mm" if kind in KINDS[:2] else "동·북 실좌표 m"))
                if plot.layout_checks:
                    report["drawings"][kind]["layout_checks"] = plot.layout_checks
            _save(target/"cad.json", report)
            _verify_inputs(self.tracked)
            return report
        return _publish(folder, "road-cad", build)
