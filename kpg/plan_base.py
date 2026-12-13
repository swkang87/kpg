"""현황 DXF의 모델 공간을 읽는다. 검토용 평면 형상과 실제 CAD 객체를 구분한다."""
from collections import Counter
from dataclasses import dataclass
from math import asin, atan, ceil, cos, isfinite, pi, sin, sqrt, ulp
from pathlib import Path

import ezdxf
from shapely import LineString, Point

from .design_task import _file, _verify_inputs
from .design_width import _edges
from .report import sha256

ROLES = {"building": "건물", "wall": "담장", "parcel": "지적경계"}
AXES = {"LINE", "LWPOLYLINE", "ARC"}
FLATNESS = .001
MAX_VERTICES = 500_000


@dataclass(frozen=True)
class Feature:
    handle: str
    layer: str
    kind: str
    shape: object
    label: str = ""
    closed: bool = False
    vertices: tuple = ()


def _divisions(radius, angle):
    # 중심선 계산에서 사용하는 원호는 원형 그대로 둔다. 배경과 간섭 검사만 현으로 분할한다.
    if not isfinite(radius) or radius <= 0:
        raise ValueError("유효하지 않은 원호 반지름입니다")
    step = min(pi/36, 4*asin(sqrt(min(1., FLATNESS/(2*radius)))))
    if not step or step*MAX_VERTICES < abs(angle):
        raise ValueError("원호 범위가 너무 큽니다")
    return max(1, ceil(abs(angle)/step))


def _points(entity):
    if entity.dxftype() == "CIRCLE":
        d = entity.dxf
        if d.extrusion.x or d.extrusion.y or not isfinite(d.extrusion.z) or not d.extrusion.z:
            raise ValueError("XY 평면 밖의 원입니다")
        x, y, _ = entity.ocs().to_wcs(d.center)
        n = _divisions(d.radius, 2*pi)
        for i in range(n):
            yield x+d.radius*cos(2*pi*i/n), y+d.radius*sin(2*pi*i/n)
        yield x+d.radius, y
        return
    for i, (a, b, bulge) in enumerate(_edges(entity)):
        if not i:
            yield a.real, a.imag
        if bulge and a != b:
            angle = 4*atan(bulge)
            radius = abs(b-a)/(2*sin(abs(angle)/2))
            count = _divisions(radius, angle)
            phase = (b-a)/abs(b-a)*complex(cos(angle/2), -sin(angle/2))
            for j in range(1, count):
                half = angle*j/(2*count)
                p = a + phase*(2*radius*abs(sin(half)))*complex(cos(half), sin(half))
                yield p.real, p.imag
        yield b.real, b.imag


def _feature(entity, layer, available):
    d, kind = entity.dxf, entity.dxftype()
    if kind in ("TEXT", "MTEXT", "POINT"):
        pos = d.location if kind == "POINT" else d.insert
        if kind == "TEXT":
            pos = entity.ocs().to_wcs(pos)
        label = "" if kind == "POINT" else " ".join(entity.plain_text().split())[:80]
        if not all(ulp(v) <= 1e-6 for v in (pos.x, pos.y)):
            raise ValueError("표기 좌표 범위를 확인하세요")
        return Feature(d.handle, layer, kind, Point(pos.x, pos.y), label, vertices=((pos.x, pos.y),))
    coords = []
    for p in _points(entity):
        if not all(ulp(v) <= 1e-6 for v in p):
            raise ValueError("평면 좌표 범위를 확인하세요")
        if len(coords) >= available:
            raise OverflowError("현황도 분할 정점이 50만 개를 넘습니다. 대상 구간을 잘라 주세요")
        if not coords or p != coords[-1]:
            coords.append(p)
    if len(coords) < 2:
        raise ValueError("길이가 없는 도형입니다")
    # 원호 배경을 그리기 위해 잘게 나눈 점은 설계 입력에 스냅하지 않는다.
    vertices = () if kind == "CIRCLE" else tuple((a.real, a.imag) for a, _, _ in _edges(entity)) + (coords[-1],)
    return Feature(d.handle, layer, kind, LineString(coords), closed=coords[0] == coords[-1], vertices=vertices)


def read_dxf(path):
    try:
        doc = ezdxf.readfile(path)
    except (ezdxf.DXFError, OSError, ValueError, IndexError, TypeError, ArithmeticError) as exc:
        raise ValueError("현황 DXF의 형식과 손상 여부를 확인하세요") from exc
    if doc.units not in (0, ezdxf.units.M):
        raise ValueError("현황 DXF의 삽입 단위가 m가 아닙니다. 좌표와 단위를 m로 통일한 사본을 사용하세요")
    if doc.dxfversion < "AC1015":
        raise ValueError("현황도를 DXF 2000 이상으로 저장하세요")
    return doc


class BaseMap:
    """블록·치수 등 해석하지 않는 객체도 사본에 유지하며 검토에서 빠졌음을 알린다."""

    def __init__(self, source, *, expected=None):
        self.path = path = _file(Path(source))
        if path.suffix.lower() != ".dxf" or path.stat().st_size > 96*1024**2:
            raise ValueError("현황도는 96 MiB 이하의 DXF 파일을 선택하세요")
        self.digest = sha256(path)
        if expected is not None and self.digest != expected:
            raise ValueError("저장 당시와 현황도 지문이 다릅니다. 원본 사본을 확인하세요")
        self.doc = doc = read_dxf(path)
        self.layers = Counter()
        self.hidden = set()
        self.features = []
        self.skipped = Counter()
        self.unread = []
        self.candidates = set()
        names = {layer.dxf.name.casefold(): layer.dxf.name for layer in doc.layers}
        available = MAX_VERTICES
        for i, entity in enumerate(doc.modelspace()):
            if i >= 100_000 or available <= 0:
                raise ValueError("현황도는 객체 10만 개, 분할 정점 50만 개 이내로 나눠 주세요")
            raw = entity.dxf.layer
            layer = names.get(raw.casefold(), raw)
            self.layers[layer] += 1
            kind = entity.dxftype()
            if layer in doc.layers:
                table = doc.layers.get(layer)
                if table.is_off() or table.is_frozen():
                    self.hidden.add(layer)
            try:
                feature = _feature(entity, layer, available)
            except OverflowError as exc:
                raise ValueError("현황도 좌표와 정점 수를 확인하세요") from exc
            except (ValueError, ezdxf.DXFError, TypeError, IndexError, ArithmeticError):
                self.skipped[layer, kind] += 1
                self.unread.append(dict(layer=layer, kind=kind, handle=entity.dxf.handle))
                continue
            available -= len(feature.shape.coords)
            self.features.append(feature)
            if kind in AXES and not feature.closed:
                self.candidates.add(layer)
        if not self.features:
            raise ValueError("현황도의 모형 공간에 표시할 선이나 점이 없습니다")
        self.bounds = (min(f.shape.bounds[0] for f in self.features), min(f.shape.bounds[1] for f in self.features),
                       max(f.shape.bounds[2] for f in self.features), max(f.shape.bounds[3] for f in self.features))
        self.verify()

    def verify(self):
        _verify_inputs({self.path: self.digest})

    def warnings(self, roles):
        issues = []
        for (layer, kind), count in sorted(self.skipped.items()):
            scope = "간섭 검사 보류" if layer in roles else "배경 미표시"
            issues.append(f"{layer} · {kind} {count}개 {scope}. CAD 사본에서 확인하세요")
        if not roles:
            issues.append("간섭 검사 레이어 미지정")
        return issues
