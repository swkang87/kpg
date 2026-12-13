"""관보 도면 세트의 공통 용지. 아래 왼쪽 원점, mm. 문자 위치는 가로·세로 중앙이다."""
from dataclasses import dataclass, field
from math import dist, isfinite

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .config import InputError
from .field_tasks import _check
from .road_features_model import xy

PAPERS = {"A3": (420, 297), "A2": (594, 420), "A1": (841, 594)}
LAYERS = {"FRAME": (7, 35), "TITLE": (5, 35), "GRID": (9, 13), "NOTE": (7, 18),
          "STATION": (4, 20), "AXIS": (5, 35), "GROUND": (3, 35), "DESIGN": (1, 35),
          "FEATURE": (6, 35), "LEVEL": (4, 20)}
TITLES = {"plan": "평면도", "profile": "종단면도", "sections": "횡단면도"}
MAX_PAGES = 100


@dataclass
class Page:
    name: str
    width: float
    height: float
    lines: list = field(default_factory=list)
    texts: list = field(default_factory=list)
    # 실좌표 한 점과 그 점에 대응하는 용지 내 위치. 횡단도는 한 장에 여러 축이 있을 수 있다.
    origins: list = field(default_factory=list)
    segments: int = 0

    def line(self, layer, *points):
        self.segments += len(points)-1
        if self.segments > 100_000:
            raise InputError("한 장에 선분이 10만 개를 넘습니다. 선형을 나누거나 축척 분모를 줄이세요")
        self.lines.append((layer, list(points)))

    def box(self, x, y, right, top, layer="GRID"):
        self.line(layer, (x, y), (right, y), (right, top), (x, top), (x, y))

    def text(self, x, y, value, layer="NOTE", h=2.7):
        if len(self.texts) >= 10000:
            raise InputError("한 장에 글자가 1만 항목을 넘습니다")
        self.texts.append((layer, x, y, h, str(value)))

    def mark(self, x, y, layer, size=1.2):
        self.line(layer, (x-size, y), (x+size, y))
        self.line(layer, (x, y-size), (x, y+size))

    def register(self, station, x, y, u, v, sx, sy):
        self.origins.append(dict(page=self.name, station=station, x_m=x, y_m=y,
                                 paper_x_mm=u, paper_y_mm=v, scale_x=sx, scale_y=sy))

    @property
    def kind(self):
        return self.name.split("_")[0]

    def finish(self, index, total, cfg, crs, *, revision=None):
        """도곽·표제란을 배치한다. y=48부터 용지 높이 - 23까지가 도면 본문이다."""
        w, h = self.width, self.height
        title = TITLES[self.kind]
        s = self.origins[0]
        scale = f"1:{s['scale_x']}"
        if self.kind == "profile":
            scale = f"H {scale}   V 1:{s['scale_y']}"
        paper = cfg[("section" if self.kind == "sections" else self.kind) + "_paper"]
        number = f"{cfg['number']}-{index:03}"
        self.box(10, 10, w-10, h-10, "FRAME")
        self.line("FRAME", (10, 42), (w-10, 42))
        self.line("FRAME", (10, h-23), (w-10, h-23))
        self.text(47, h-16.5, f"{index:02} / {total:02}     {title}", "TITLE", 4.2)
        self.text(w/2, h-16.5, f"{crs}     |     표고 기준   {cfg['datum'] or '미확인'}     |     단위  m")
        stamp = f"KPG   검토용   |   {revision}" if revision else "KPG     검토용 가변 서식"
        if cfg.get("warning"):
            self.text(w-55, h-19.3, cfg["warning"], "NOTE", 2.45)
        self.text(w-55, h-(14 if cfg.get("warning") else 16.5), stamp, "NOTE", 2.45 if revision else 3)
        # 최소 A3에서도 회사 20자, 공사명 30자, 도면번호 10자와 서명 6자가 들어간다.
        x = 10
        for label, value, size in (("회사명", cfg["company"], 76), ("공사명", cfg["project"], w-316),
                                   ("도면명", title, 39), ("도면번호", number, 45),
                                   (f"축척   ({paper})", scale, 66), ("작성", cfg["author"], 35),
                                   ("검토", cfg["reviewer"], 35)):
            self.line("GRID", (x, 30), (x+size, 30))
            self.text(x+size/2, 36, label, "NOTE", 2.8)
            if value:
                self.text(x+size/2, 20, value, "TITLE", 4 if label == "도면명" else 3.)
            x += size
            if x < w-10:
                self.line("FRAME", (x, 10), (x, 42))
        return dict(page=self.name, drawing_no=number, title=title, paper=paper, width_mm=w,
                    height_mm=h, scale_x=s["scale_x"], scale_y=s["scale_y"], preview=self.name+".png")


def new_page(pages, kind, cfg):
    if len(pages) >= MAX_PAGES:
        raise InputError("도면이 100장을 초과합니다. 구간을 나누거나 축척과 용지를 조정하세요")
    number = 1 + sum(p.kind == kind for p in pages)
    paper = cfg[("section" if kind == "sections" else kind) + "_paper"]
    page = Page(f"{kind}_{number:03}", *PAPERS[paper])
    pages.append(page)
    return page


def _drawing(units):
    doc = ezdxf.new("R2010", units=units)
    doc.styles.add("KPG", font="gulim.ttc")
    for layer, (color, weight) in LAYERS.items():
        doc.layers.add(layer, color=color, lineweight=weight)
    return doc


def paper_dxf(folder, pages, records, cancel):
    """모델 공간의 각 도곽을 mm 단위로 나란히 두고 페이지별 원점을 기록한다."""
    doc = _drawing(ezdxf.units.MM)
    space = doc.modelspace()
    offset = 0.
    for page, record in zip(pages, records):
        _check(cancel)
        record.update(dxf_x_mm=offset, dxf_y_mm=0.)
        for layer, points in page.lines:
            if any(not (0 <= x <= page.width and 0 <= y <= page.height) for x, y in points):
                raise InputError(f"{page.name} 선이 용지를 벗어납니다. 축척과 용지를 확인하세요")
            points = [(x+offset, y) for x, y in points]
            if len(points) == 2:
                space.add_line(*points, dxfattribs={"layer": layer})
            else:
                space.add_lwpolyline(points, dxfattribs={"layer": layer})
        for layer, x, y, height, text in page.texts:
            entity = space.add_text(text, height=height, dxfattribs={"layer": layer, "style": "KPG", "width": .85})
            entity.set_placement((x+offset, y), align=TextEntityAlignment.MIDDLE_CENTER)
        offset += page.width + 20
    doc.saveas(folder / "civil_sheets.dxf")


def read_plan(path, rows):
    """원본 평면의 곡선 절점과 사교 횡단 끝점을 반올림한 CSV로 역산하지 않는다."""
    if path.stat().st_size > 64*1024**2:
        raise InputError("원본 평면 DXF가 64 MiB를 초과합니다")
    try:
        space = ezdxf.readfile(path).modelspace()
        axes = space.query('POLYLINE[layer=="KPG_CENTERLINE"]')
        cuts = space.query('LINE[layer=="KPG_SECTION_LINE"]')
        if len(axes) != 1 or len(cuts) != len(rows):
            raise InputError("원본 평면 DXF의 중심선과 횡단 수를 확인하세요")
        axis = [(v.x, v.y) for v in axes[0].points()]
        spans = [[(v.x, v.y) for v in (e.dxf.start, e.dxf.end)] for e in cuts]
    except ezdxf.DXFError as exc:
        raise InputError("평면 DXF를 읽지 못했습니다") from exc
    if len(axis) < 2 or any(not isfinite(c) for line in [axis, *spans] for pt in line for c in pt):
        raise InputError("평면 DXF의 중심선 또는 횡단선 좌표를 확인하세요")
    for row, span in zip(rows, spans):
        for end, offset in zip(span, (-row["left_m"], row["right_m"])):
            # 횡단 요약은 mm와 0.001도 단위지만 원본 DXF는 0.1 mm 단위다.
            if dist(end, xy(row, offset)) > .002+abs(offset)*.000009:
                raise InputError("평면 DXF의 횡단선과 원본 측점 위치가 일치하지 않습니다")
    return axis, spans


def world_dxf(folder, axis, spans, rows, groups):
    """원위치 검토용. 도곽·축척을 적용하지 않은 동·북 좌표와 승인점의 표고를 보존한다."""
    doc = _drawing(ezdxf.units.M)
    space = doc.modelspace()
    space.add_lwpolyline(axis, dxfattribs={"layer": "AXIS"})
    for line, row in zip(spans, rows):
        space.add_line(*line, dxfattribs={"layer": "STATION"})
        space.add_text(row["station"], height=.3, dxfattribs={"layer": "NOTE", "style": "KPG"}).set_placement(line[1])
    for group in groups:
        layer = "FEATURE_" + group[0]["kind"].upper()
        if layer not in doc.layers:
            doc.layers.add(layer, color=6)
        points = [(f["easting_m"], f["northing_m"], f["elevation_m"]) for f in group]
        for point in points:
            space.add_point(point, dxfattribs={"layer": layer})
        if len(points) > 1:
            space.add_polyline3d(points, dxfattribs={"layer": layer})
    doc.saveas(folder / "plan_world.dxf")
