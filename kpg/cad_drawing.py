"""설계와 독립된 평면 CAD 도면. 원도는 읽기만 하고 검증한 DXF 사본을 발행한다."""
from dataclasses import dataclass
from math import cos, dist, isfinite, radians, sin
from pathlib import Path
from tempfile import TemporaryDirectory
import os

import ezdxf
from ezdxf.math import ConstructionArc
from .report import sha256


@dataclass(frozen=True)
class Shape:
    kind: str
    points: tuple
    layer: str = "0"
    closed: bool = False
    radius: float = 0.
    start: float = 0.
    sweep: float = 360.
    handle: str = ""
    template: str = ""
    color: int = 256
    text: str = ""
    height: float = 0.

    def __post_init__(self):
        if not self.points or not all(isfinite(v) for p in self.points for v in p):
            raise ValueError("도형 좌표를 확인하세요.")
        if self.kind in ("LINE", "LWPOLYLINE"):
            if len(self.points) < 2 or any(a == b for a, b in zip(self.points, self.points[1:])):
                raise ValueError("선의 길이가 0입니다.")
        if self.kind in ("ARC", "CIRCLE"):
            if not isfinite(self.radius) or self.radius <= 0 or not 0 < self.sweep <= 360:
                raise ValueError("반지름과 원호 범위를 확인하세요.")

    def polar(self, angle):
        x, y = self.points[0]
        return x+self.radius*cos(radians(angle)), y+self.radius*sin(radians(angle))

    def vertices(self):
        if not self.radius:
            return self.points
        return (self.polar(self.start), self.polar(self.start+self.sweep)) + tuple(
            self.polar(a) for a in (0, 90, 180, 270) if (a-self.start) % 360 <= self.sweep)

    def segments(self):
        pairs = list(zip(self.points, self.points[1:]))
        if self.closed:
            pairs.append((self.points[-1], self.points[0]))
        return pairs


def arc3(a, b, c, layer="0"):
    try:
        cross = (b[0]-a[0])*(c[1]-a[1]) - (b[1]-a[1])*(c[0]-a[0])
        if not cross:
            raise ValueError
        arc = ConstructionArc.from_3p(a, c, b, ccw=cross > 0)
    except (ValueError, ArithmeticError) as exc:
        raise ValueError("일직선에 있지 않은 세 점으로 호를 지정하세요.") from exc
    return Shape("ARC", (tuple(arc.center),), layer, radius=arc.radius,
                 start=arc.start_angle % 360, sweep=(arc.end_angle-arc.start_angle) % 360)


def _shape(e):
    d = e.dxf
    kind = e.dxftype()
    args = dict(handle=d.handle, layer=d.layer, color=d.color)
    def xy(v):
        if v.z != 0:
            raise ValueError("입체 좌표")
        return v.x, v.y

    if not d.extrusion.isclose((0, 0, 1)) or d.get("thickness", 0):
        raise ValueError("입체 도형")
    if kind == "LINE":
        return Shape(kind, (xy(d.start), xy(d.end)), **args)
    if kind == "LWPOLYLINE":
        if d.elevation or e.has_arc or e.has_width:
            raise ValueError("표고·곡선·폭이 있는 연결선")
        return Shape(kind, tuple((float(x), float(y)) for x, y in e.get_points("xy")),
                     closed=e.closed, **args)
    if kind == "TEXT":
        point = d.align_point if (d.halign or d.valign) and d.hasattr("align_point") else d.insert
        return Shape(kind, (xy(point),), text=d.text, height=d.height, start=d.rotation, **args)
    if kind == "CIRCLE":
        return Shape(kind, (xy(d.center),), radius=d.radius, **args)
    return Shape(kind, (xy(d.center),), radius=d.radius, start=d.start_angle % 360,
                 sweep=(d.end_angle-d.start_angle) % 360, **args)


def read_shapes(doc):
    result, unsupported = [], set()
    for e in doc.modelspace():
        tag = f"{e.dxftype()} ({e.dxf.layer})"
        if e.dxftype() not in {"LINE", "LWPOLYLINE", "CIRCLE", "ARC", "TEXT"}:
            unsupported.add(tag)
            continue
        try:
            result.append(_shape(e))
        except ValueError as exc:
            unsupported.add(f"{tag} {exc}")
    return tuple(result), sorted(unsupported)


def _write(space, obj, original=None):
    attributes = dict(layer=obj.layer, color=obj.color)
    if original is None:
        if obj.kind == "LINE":
            return space.add_line(*obj.points, dxfattribs=attributes)
        if obj.kind == "LWPOLYLINE":
            return space.add_lwpolyline(obj.points, close=obj.closed, dxfattribs=attributes)
        if obj.kind == "CIRCLE":
            return space.add_circle(obj.points[0], obj.radius, dxfattribs=attributes)
        if obj.kind == "ARC":
            return space.add_arc(obj.points[0], obj.radius, obj.start, (obj.start+obj.sweep) % 360,
                                 dxfattribs=attributes)
        raise ValueError("지원하지 않는 새 객체입니다.")
    if obj == _shape(original):
        return original
    d = original.dxf
    d.layer = obj.layer
    if obj.kind == "LINE":
        d.start, d.end = obj.points
    elif obj.kind == "LWPOLYLINE":
        original.set_points(obj.points, format="xy")
        original.closed = obj.closed
    elif obj.kind in ("CIRCLE", "ARC"):
        d.center, d.radius = obj.points[0], obj.radius
        if obj.kind == "ARC":
            d.start_angle, d.end_angle = obj.start, (obj.start+obj.sweep) % 360
    else:
        raise ValueError("문자는 열람만 지원합니다.")
    return original


def _same(a, b):
    return (a.kind, a.layer, a.closed, a.color, a.text) == (b.kind, b.layer, b.closed, b.color, b.text) and (
        len(a.points) == len(b.points) and all(dist(p, q) < 1e-8 for p, q in zip(a.points, b.points))
        and abs(a.radius-b.radius) < 1e-8 and abs(a.height-b.height) < 1e-8
        and abs(a.sweep-b.sweep) < 1e-8 and abs((a.start-b.start+180) % 360-180) < 1e-8)


class Drawing:
    def __init__(self, source=None):
        self.source = Path(source).resolve(strict=True) if source else None
        if self.source and self.source.suffix.lower() != ".dxf":
            raise ValueError("DXF 도면을 선택하세요.")
        self.digest = sha256(self.source) if self.source else ""
        doc = self._read()
        self.units = doc.units
        self.layers = {l.dxf.name: l.color for l in doc.layers}
        self.hidden = {l.dxf.name for l in doc.layers if l.is_off() or l.is_frozen()}
        self.locked = {l.dxf.name for l in doc.layers if l.is_locked()} | self.hidden
        self.objects, self.issues = read_shapes(doc)
        for layer in sorted({obj.layer for obj in self.objects} - self.layers.keys()):
            self.issues.append("정의되지 않은 도면층 " + layer)
        if doc.dxfversion < "AC1015":
            self.issues.append("2000 이전 형식")
        if any(len(layout) for layout in doc.layouts if layout.name.lower() != "model"):
            self.issues.append("종이 공간 객체")
        self.saved = self.objects
        self.saved_layers = self.layers.copy()
        self.past, self.future = [], []

    def _read(self):
        if self.source is None:
            return ezdxf.new("R2010", units=ezdxf.units.M)
        if sha256(self.source) != self.digest:
            raise ValueError("원도가 변경됐습니다. 다시 여세요.")
        return ezdxf.readfile(self.source)

    @property
    def unit(self):
        return {0: "단위 미지정", 4: "mm", 6: "m"}.get(self.units, f"INSUNITS {self.units}")

    @property
    def dirty(self):
        return self.objects != self.saved or self.layers != self.saved_layers

    def add_layer(self, name, color):
        from ezdxf.lldxf.validator import is_valid_layer_name
        name = name.strip()
        if (not name or len(name) > 255 or not is_valid_layer_name(name) or not 1 <= color <= 255
                or name.casefold() in {k.casefold() for k in self.layers}):
            raise ValueError("새 도면층 이름과 색 번호(1~255)를 확인하세요.")
        self.change(self.objects, layers={**self.layers, name: color})

    def change(self, objects, layers=None):
        if self.issues:
            raise ValueError("읽기 전용 도면입니다.")
        objects = tuple(objects)
        if objects != self.objects or layers is not None:
            self.past = self.past[-99:] + [(self.objects, self.layers)]
            self.objects = objects
            if layers is not None:
                self.layers = layers
            self.future.clear()

    def undo(self, redo=False):
        source, target = (self.future, self.past) if redo else (self.past, self.future)
        if source:
            target.append((self.objects, self.layers))
            self.objects, self.layers = source.pop()

    def save_copy(self, target):
        dest = Path(target).absolute()
        if self.issues:
            raise ValueError("저장 보류   " + ", ".join(self.issues))
        if dest.suffix.lower() != ".dxf" or dest.exists() or dest.is_symlink():
            raise ValueError("원본과 기존 파일을 보존합니다. 새 DXF 파일명을 지정하세요.")
        doc = self._read()
        space = doc.modelspace()
        for name, color in self.layers.items():
            if name not in doc.layers:
                doc.layers.add(name, color=color)
        existing = {e.dxf.handle: e for e in space}
        expected = {}
        for obj in self.objects:
            source = existing.pop(obj.handle) if obj.handle else None
            if obj.template:
                source = doc.entitydb[obj.template].copy()
                space.add_entity(source)
            entity = _write(space, obj, source)
            expected[entity.dxf.handle] = obj
        for e in existing.values():
            space.delete_entity(e)
        with TemporaryDirectory(dir=dest.parent) as folder:
            tmp = Path(folder)/"drawing.dxf"
            doc.saveas(tmp)
            reread = ezdxf.readfile(tmp)
            audit = reread.audit()
            actual, issues = read_shapes(reread)
            if (audit.has_errors or audit.has_fixes or issues or reread.units != self.units
                    or len(expected) != len(actual)
                    or any(o.handle not in expected or not _same(o, expected[o.handle]) for o in actual)
                    or any(layer not in reread.layers or reread.layers.get(layer).color != color
                           for layer, color in self.layers.items())):
                raise ValueError("DXF 재판독에서 객체·단위·도면층을 확인하지 못했습니다.")
            if self.source and sha256(self.source) != self.digest:
                raise ValueError("저장 중 원도가 변경됐습니다.")
            os.link(tmp, dest)
        self.saved = self.objects
        self.saved_layers = self.layers.copy()
        return dest
