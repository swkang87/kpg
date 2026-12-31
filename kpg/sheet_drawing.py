"""실제 단면을 가로·세로 독립 축척으로 종이 공간(mm)에 배치해 검토용 DXF로 작성한다."""
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP, localcontext
from math import floor, fsum, isclose
from unicodedata import east_asian_width

import ezdxf
from ezdxf.enums import TextEntityAlignment
from shapely.geometry import Polygon

from designcore.section_regions import regions
from . import ground_quality
from .civil_sheets_layout import MAX_PAGES
from .sheet_template import arrange, dimensions


FACES = {"single": "", "before": "직전", "after": "직후"}
LINES = ("ripping", "blasting", "formation", "bottom", "step_path", "stripped", "ground",
         "surface", "design", "review_left", "review_right")
PAGE_GAP = 30
APPID = "KPG_XS"


def _label(row, decimals=3):
    value = _number(row["station_m"], decimals)
    if "." in value:
        value = value.rstrip("0").rstrip(".")
    return " ".join(part for part in (row.get("block_id"), "STA "+value, FACES[row["face"]]) if part)


def _number(value, decimals):
    if value is None:
        return "미산정"
    with localcontext() as ctx:
        ctx.prec = 330
        rounded = Decimal(str(value)).quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
    return format(rounded if rounded else abs(rounded), "f")


def _estimate(text):
    return sum(1.45 if east_asian_width(c) in ("F", "W") else
               .46 if c in " .," else .85 if c.isdigit() else 1.05 for c in text)


def _bounds(row):
    points = [p for role in LINES for p in row.get(role, [])]
    if not points:
        raise ValueError(f"{_label(row)}에 표시할 단면이 없습니다")
    xs, zs = zip(*points)
    return min(xs), min(zs), max(xs), max(zs)


def _layout(rows, cfg):
    h = cfg["text_mm"]
    bounds = [_bounds(row) for row in rows]
    sx, sy = 1000/cfg["scale_x"], 1000/cfg["scale_y"]
    extra = 6 if "ledger" in rows[0] else 0
    sizes = [(max((68 if extra else 49)*h, (x1-x0)*sx + 5*h), (15+extra)*h + max(6*h, (z1-z0)*sy + 3*h))
             for x0, z0, x1, z1 in bounds]
    placement = arrange(cfg, sizes)
    if not placement or placement[-1][0] > MAX_PAGES:
        raise ValueError(f"횡단면도 출력은 1~{MAX_PAGES}장 범위로 나눠 주세요")
    page_width, _ = dimensions(cfg)
    labels = [_label(row, cfg["decimals"]) for row in rows]
    counts = Counter(labels)
    for i, (row, limits, size, place) in enumerate(zip(rows, bounds, sizes, placement, strict=True), 1):
        sheet, x, y = place
        x += (sheet-1)*(page_width+PAGE_GAP)
        w, height = size
        x0, z0, x1, z1 = limits
        datum = floor(z0)
        # 도곽 중앙에 도형을 놓는다. 단지의 횡거리 원점은 단면 밖일 수도 있다.
        ox = x + (w - (x1+x0)*sx)/2
        oy = y + (6+extra)*h + (height - (15+extra)*h - (z0+z1-2*datum)*sy)/2
        issue = row.get("issue", "")
        if row["cut_m2"] is None or row["fill_m2"] is None:
            issue = issue or "단면적 미산정"
        elif len(row["design"]) < 2:
            issue = issue or "폭이 없는 단면은 도면 재적분 보류"
        # 인쇄 자릿수가 같아도 측점을 병합하지 않는다. 중복 표기에는 도면 단면 번호를 붙인다.
        label = labels[i-1]
        if counts[label] > 1:
            label += f" (S{i:04d})"
        yield dict(id=f"S{i:04d}", sheet=sheet, label=label, station_m=row["station_m"],
                   face=row["face"], block_id=row.get("selection_run", row.get("block_id", "")), station_id=row.get("station_id"),
                   **({"ledger": row["ledger"]} if extra else {}),
                   removal_m2=row.get("work_items", {}).get("removal_m2"),
                   length_m=row["length_m"], cut_m2=row["cut_m2"], fill_m2=row["fill_m2"],
                   cut_m3=row["cut_m3"], fill_m3=row["fill_m3"], issue=issue,
                   origin=[ox, oy], datum_m=datum, bbox=[x, y, x+w, y+height], entities={}, vertices={}, texts={})


class _Drawing:
    def __init__(self, manifest):
        self.meta = manifest
        self.cfg = cfg = manifest["template"]
        self.doc = ezdxf.new("R2010", units=ezdxf.units.MM)
        self.doc.appids.add(APPID)
        self.doc.styles.add("KPG_KR", font=cfg["font"])
        for spec in cfg["layers"].values():
            self.doc.layers.add(**spec)
        self.model = self.doc.modelspace()
        self.tracking = None
        self.h = cfg["text_mm"]
        self.sx = 1000 / cfg["scale_x"]
        self.sy = 1000 / cfg["scale_y"]

    def layer(self, role):
        return {"layer": self.cfg["layers"][role]["name"]}

    def line(self, start, end, role="grid"):
        if start != end:
            self.model.add_line(start, end, dxfattribs=self.layer(role))

    def box(self, left, bottom, right, top, role="grid"):
        self.model.add_lwpolyline([(left, bottom), (right, bottom), (right, top), (left, top)],
                                  close=True, dxfattribs=self.layer(role))

    def text(self, left, right, y, text, height, role="text"):
        # 입력 문자열을 CAD 제어열로 해석하지 않도록 하고, 표기 공간이 부족하면 검토 기록을 남긴다.
        value = " ".join(text.split())
        if any(token in value for token in ("%%", "%<", "\\")):
            raise ValueError("도면 표기에 CAD 제어 문자를 사용할 수 없습니다")
        if not value:
            return
        capacity = (right-left-2)/height
        if _estimate(value) > capacity/.55:
            self.meta["issues"].append(f"{self.page}장 긴 문자 생략. 원문 {value}")
            value = value[:int(capacity/.84)-3] + "..."
        factor = min(.92, capacity / _estimate(value))
        if factor < .5:
            raise ValueError("도면 문자 폭이 너무 좁습니다. 서식이나 표기 항목을 확인하세요")
        entity = self.model.add_text(value, height=height, dxfattribs={
            **self.layer(role), "style": "KPG_KR", "width": factor})
        entity.set_placement(((left+right)/2, y), align=TextEntityAlignment.MIDDLE_CENTER)
        if self.tracking is not None:
            self.tracking[entity.dxf.handle] = value

    def frame(self, page):
        self.page = page
        cfg = self.cfg
        w, h = dimensions(cfg)
        m = cfg["margin_mm"]
        x = (page-1)*(w+PAGE_GAP) + m
        width = w-2*m
        right, top = x+width, h-m
        self.box(x, m, right, top, "frame")
        self.line((x, top-16), (right, top-16), "frame")
        self.line((x, m+22), (right, m+22), "frame")
        self.text(x, x+width*.24, top-8, cfg["title"], 4.6, "frame")
        self.text(x+width*.24, x+width*.76, top-8, self.meta["name"], 3.3)
        from .terrain_link import notice
        warning = notice(self.meta.get("terrain_review"))
        self.text(x+width*.76, right, top-8, f'{warning or "검토용"}    {page:02d} / {self.meta["pages"]:02d}',
                  2.6 if warning else 3, "warning")
        self.line((x, m+14), (right, m+14))
        legend = [("ground", "원지반"), ("design", "토공선"), ("cut", "절토"), ("fill", "성토")]
        if self.meta.get("kind") == "road":
            legend[1:1] = [("stripped", "제거 후 지반"), ("surface", "포장면")]
        if "basis" in self.meta:
            legend += [("ripping", "리핑암"), ("blasting", "발파암"), ("bottom", "노상 하단")]
        step = width*.56/len(legend)
        for i, (role, label) in enumerate(legend):
            self.text(x+i*step, x+(i+1)*step, m+18, label, 2.45, role)
        self.text(x+width*.56, right, m+18, "길이 m    면적 ㎡    구간량 ㎥   /   종이 좌표 mm", 2.4)
        for a, b, title, value in (
                (0, .16, "작성 기관", cfg["company"]), (.16, .4, "설계 판번호", self.meta["revision"]),
                (.4, .68, f'축척  ({cfg["paper"]})', f'가로 1:{cfg["scale_x"]}    세로 1:{cfg["scale_y"]}'),
                (.68, .84, "도면 번호", f'{cfg["prefix"]}-{page:03d}'),
                (.84, 1, "대조 번호", self.meta["id"][:10].upper())):
            left, end = x+width*a, x+width*b
            if a:
                self.line((left, m), (left, m+14))
            self.text(left, end, m+10.5, title, 2.2, "axis")
            self.text(left, end, m+4, value, 2.9, "frame")

    def geometry(self, row, entry):
        ox, oy = entry["origin"]

        def project(points, *, ring=False):
            result = []
            for x, z in points:
                point = [ox+x*self.sx, oy+(z-entry["datum_m"])*self.sy]
                # 투영된 폐합선이 같은 점으로 바로 돌아올 때(A-B-A) 면적 0인 왕복만 제외한다.
                # 원본 계산선은 그대로 유지하고 제거 후의 전체 면적을 다시 검증한다.
                if ring and len(result) >= 2 and point == result[-2]:
                    result.pop()
                elif not result or result[-1] != point:
                    result.append(point)
            return result

        def add(role, points, closed=False):
            shape = self.model.add_lwpolyline(points, close=closed, dxfattribs=self.layer(role))
            shape.set_xdata(APPID, [(1000, s) for s in (self.meta["id"], entry["id"], role)])
            entry["entities"].setdefault(role, []).append(shape.dxf.handle)
            entry["vertices"][shape.dxf.handle] = points

        if not entry["issue"]:
            ground = row.get("stripped", row["ground"])
            for role, rings in regions(ground, row["design"], allow_vertical_chain="ledger" in row).items():
                values = []
                for ring in rings:
                    vertices = project(ring, ring=True)
                    if vertices[-1] == vertices[0]:
                        vertices.pop()
                    if len(vertices) < 3:
                        continue
                    polygon = Polygon(vertices)
                    if not polygon.is_valid:
                        raise ValueError(f'{entry["label"]}의 폐합 경계 표현 정밀도를 확인하세요')
                    values.append(polygon.area/(self.sx*self.sy))
                    add(role, vertices, closed=True)
                if not isclose(fsum(values), entry[role+"_m2"], abs_tol=1e-7, rel_tol=0):
                    raise ValueError(f'{entry["label"]}의 폐합 경계와 계산 면적이 일치하지 않습니다')
        for role in LINES:
            vertices = project(row.get(role, ()))
            if role == "formation" and row.get("formation") == row["design"]:
                continue
            if role == "stripped" and vertices == project(row["ground"]):
                continue
            if len(vertices) >= 2:
                add(role, vertices)
        # 계산선 위에 덧그리는 표시다. 식별자가 없으므로 DXF 재검산의 단면적에는 들어가지 않는다.
        for points in ground_quality.spans(row):
            vertices = project(points)
            if len(vertices) >= 2:
                # 색을 못 가려도 보이도록 지반선 위아래에 나란히 긋는다.
                for shift in (-.25*self.h, .25*self.h):
                    self.model.add_lwpolyline([(x, y+shift) for x, y in vertices], dxfattribs=self.layer("warning"))

    def dimensions(self, row, entry):
        x, _, end, top = entry["bbox"]
        h, origin = self.h, entry["origin"][0]
        y = top-7.6*h
        def fmt(v):
            return _number(v, self.cfg["decimals"])

        if "block_id" in row:
            a, b = row["left_m"], row["right_m"]
            parts = [(a, b, "폭 " + fmt(b-a))]
        else:
            left, right = row["left_width_m"], row["right_width_m"]

            def side(name, width, edge):
                slope = (edge[1] - row["design_z_m"]) * 100 / width
                if "ledger" in row:
                    return f"{name} {fmt(width)}   (평균 {_number(slope, 2)}%)"
                return f"{name} {fmt(width)}   ({_number(slope, 2)}%)"

            parts = [(-left, 0, side("좌", left, row["surface"][0])),
                     (0, right, side("우", right, row["surface"][-1]))]
        # 단면에 치수가 들어가지 않으면 한 줄 요약으로 바꾼다. 토공선 정점은 이동하지 않는다.
        if any((b-a)*self.sx < (_estimate(label)*.74+2)*h for a, b, label in parts):
            self.text(x, end, y+h, "     ".join(label for _, _, label in parts), h)
            return
        for a, b, label in parts:
            u, v = origin + a*self.sx, origin + b*self.sx
            self.line((u, y), (v, y), "axis")
            self.line((u, y-.48*h), (u, y+.48*h), "axis")
            self.line((v, y-.48*h), (v, y+.48*h), "axis")
            self.text(u, v, y+1.32*h, label, h)

    def section(self, row, entry):
        x, y, right, top = entry["bbox"]
        w, h = right-x, self.h
        def fmt(v):
            return _number(v, self.cfg["decimals"])

        self.box(x, y, right, top)
        self.line((x, top-4*h), (right, top-4*h))
        split = x+w*.45
        self.line((split, top-4*h), (split, top))
        self.tracking = entry["texts"]
        self.text(x, split, top-2*h, entry["label"], 1.23*h, "frame")
        if "block_id" in row:
            info = f'횡거리   {fmt(row["left_m"])} ~ {fmt(row["right_m"])}'
        else:
            info = f'GH {fmt(row["ground_z_m"])}    FH {fmt(row["design_z_m"])}'
        self.text(split, right, top-2*h, info, h)
        ox = entry["origin"][0]
        if x < ox < right:
            self.line((ox, y+(12 if "ledger" in row else 6)*h), (ox, top-9*h), "grid")
        self.dimensions(row, entry)
        self.geometry(row, entry)
        self.line((x, y+6*h), (right, y+6*h))
        self.line((x, y+3*h), (right, y+3*h))
        if entry["issue"]:
            self.text(x, right, y+4.5*h, "검산 보류   " + entry["issue"], h, "warning")
        else:
            for i, (role, name) in enumerate((("cut", "절토"), ("fill", "성토"))):
                start = x+i*w/2
                area = fmt(row[role+"_m2"])
                volume = "시점" if row["length_m"] is None else fmt(row[role+"_m3"])+" ㎥"
                if row.get("selection_run") and row["length_m"] is None:
                    volume = "구간 제외"
                if "ledger" in row:
                    name = "도형 "+name
                self.text(start, start+w/2, y+4.5*h, f"{name}  {area} ㎡   /   {volume}", h)
            self.line((x+w/2, y+3*h), (x+w/2, y+6*h))
        if "ledger" in row:
            from designcore.road_materials import ITEMS
            detail = row["ledger"]
            for y0 in (9, 12):
                self.line((x, y+y0*h), (right, y+y0*h))
            parts = [name + ("*" if k in detail["manual_m2"] else "") + " " + fmt(detail["area_m2"][k])
                     for k, name in ITEMS.items()]
            self.text(x, right, y+10.5*h, "채택 ㎡    " + "    ".join(parts), .9*h)
            flags = "   * 수동" if detail["manual_m2"] else ""
            if detail["warnings"]:
                flags += "   " + " / ".join(detail["warnings"])
            self.text(x, right, y+7.5*h, detail["template"] + flags, h,
                      "warning" if flags else "axis")
        note = "구간 시작" if row["length_m"] is None else f'L {fmt(row["length_m"])} m'
        if row.get("selection_run") and row["length_m"] is None:
            note = "발췌 시작"
        removal = row.get("work_items", {}).get("removal_m2")
        if removal is not None:
            note += f"     철거 {fmt(removal)} ㎡"
        if "block_id" in row and len(row["design"]) >= 2:
            ends = [p for p in row["design"] if row["left_m"] <= p[0] <= row["right_m"]]
            if ends:
                note += f"     계획고 {fmt(ends[0][1])} ~ {fmt(ends[-1][1])} m"
        if row.get("feature_ids"):
            note += "     지반 보완"
        flag = row.get("ground_note", "") if "ledger" not in row else ""
        if row["length_m"] and not entry["issue"] and row.get("terrain_span", {}).get("blocked"):
            flag = "앞 구간 빠짐 (지형 결측)" + ("     " + flag if flag else "")
        self.text(x, right, y+1.5*h, note + ("     " + flag if flag else ""), .9*h, "warning" if flag else "axis")
        self.tracking = None


def draw(path, rows, manifest):
    """표시 좌표와 실좌표 사이의 변환 및 검산 대상 핸들을 목록에 기록한다."""
    cfg = manifest["template"]
    sections = list(_layout(rows, cfg))
    manifest.update(sections=sections, pages=sections[-1]["sheet"])
    drawing = _Drawing(manifest)
    last = 0
    for row, entry in zip(rows, sections, strict=True):
        if entry["sheet"] != last:
            last = entry["sheet"]
            drawing.frame(last)
        if entry["issue"]:
            manifest["issues"].append(f'{entry["label"]}   {entry["issue"]}')
        if row.get("ground_note") and "ledger" not in row:
            manifest["issues"].append(f'{entry["label"]}   {row["ground_note"]}')
        drawing.section(row, entry)
    w, h = dimensions(cfg)
    drawing.doc.set_modelspace_vport(height=h*1.12, center=(w/2, h/2))
    drawing.doc.saveas(path)
