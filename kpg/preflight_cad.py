"""수동으로 지목한 DXF 단면 하나의 경계 면적과 표기 면적을 독립 판독한다."""
import math
import re
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.entities.boundary_paths import ArcEdge, EdgePath, LineEdge, PolylinePath
from ezdxf.math import arc_angle_span_deg
from shapely import Polygon
from shapely.errors import GEOSException

from .config import InputError


_KEYS = {"layout", "bbox", "label_bbox", "scale_x", "scale_y",
         "boundary_handle", "label_handle", "boundary_layer", "label_layer"}
_AREA = re.compile(r"([0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)(\.[0-9]+)?\s*(?:㎡|m²|m2)?", re.I)
_MAX_VERTICES = 50_000


def _finite(n):
    return type(n) in (float, int) and -1e308 <= n <= 1e308


def _validate(spec):
    if not isinstance(spec, dict) or spec.keys() - _KEYS:
        raise InputError("CAD 선택 설정은 지정된 키만 가진 객체여야 합니다")
    for key in ("scale_x", "scale_y"):
        value = spec.get(key)
        if not _finite(value) or value <= 0:
            raise InputError(f"{key}에 도면 한 단위당 미터를 양수로 입력하세요")
    factor = float(spec["scale_x"]) * float(spec["scale_y"])
    if not _finite(factor) or factor <= 0:
        raise InputError("면적 환산 계수가 수치 범위를 벗어납니다")
    for key in ("bbox", "label_bbox"):
        if key not in spec:
            continue
        box = spec[key]
        if (not isinstance(box, list) or len(box) != 4 or not all(map(_finite, box))
                or box[0] >= box[2] or box[1] >= box[3]):
            raise InputError(f"{key}는 [최소X, 최소Y, 최대X, 최대Y]로 입력하세요")
    for key in spec.keys() - {"scale_x", "scale_y", "bbox", "label_bbox"}:
        text = spec[key]
        if not isinstance(text, str) or not text.strip() or text != text.strip():
            raise InputError(f"{key}에 앞뒤 공백 없는 이름 또는 핸들을 입력하세요")
        if key.endswith("_handle") and not re.fullmatch("[0-9A-Fa-f]{1,16}", text):
            raise InputError(f"{key}는 16진수 핸들로 입력하세요")
    if not ("boundary_handle" in spec or {"boundary_layer", "bbox"} <= spec.keys()):
        raise InputError("경계 핸들 또는 경계 레이어와 선택 영역을 지정하세요")
    if "label_bbox" in spec and not ("label_layer" in spec or "label_handle" in spec):
        raise InputError("문자 영역과 함께 문자 핸들이나 레이어를 지정하세요")
    if "label_layer" in spec and not ({"label_handle", "label_bbox", "bbox"} & spec.keys()):
        raise InputError("문자 레이어와 함께 선택 영역을 지정하세요")
    return factor


def _inside(entity, box, label):
    if box is None:
        return True
    if label:
        # 오른쪽/가운데 정렬 TEXT는 두 번째 정렬점이 기준이다.
        point = entity.dxf.insert
        if entity.dxftype() == "TEXT" and (entity.dxf.halign or entity.dxf.valign):
            point = entity.dxf.align_point
        if point is None:
            raise InputError("문자 배치 기준점이 없습니다")
        low = high = point
    else:
        extent = bbox.extents([entity])
        if not extent.has_data:
            raise InputError("경계 범위를 확인할 수 없습니다")
        low, high = extent.extmin, extent.extmax
    return box[0] <= low.x <= high.x <= box[2] and box[1] <= low.y <= high.y <= box[3]


def _select(layout, spec, role):
    label = role == "label"
    kinds = ("TEXT", "MTEXT") if label else ("LWPOLYLINE", "HATCH")
    handle = spec.get(role + "_handle", "").upper()
    layer = spec.get(role + "_layer")
    box = spec.get("label_bbox", spec.get("bbox")) if label else spec.get("bbox")
    selected = None
    for obj in layout:
        if handle and obj.dxf.handle.upper() != handle:
            continue
        if obj.dxftype() not in kinds:
            continue
        if layer and obj.dxf.layer.casefold() != layer.casefold():
            continue
        if not _inside(obj, box, label):
            continue
        if selected is not None:
            raise InputError("후보가 중복됩니다. 영역을 좁히거나 핸들을 지정하세요")
        selected = obj
    if selected is None:
        raise InputError(f"조건에 맞는 {' 또는 '.join(kinds)} 객체가 없습니다")
    if tuple(selected.dxf.extrusion) != (0, 0, 1):
        raise InputError("기본 XY 평면의 객체만 지원합니다")
    return selected


def _read_label(entity):
    text = entity.plain_text().strip()
    match = _AREA.fullmatch(text)
    if not match:
        raise InputError("표기 면적이 하나의 명확한 숫자가 아닙니다")
    digits = match[1].replace(",", "") + (match[2] or "")
    value = float(digits)
    if not _finite(value) or (not value and digits.strip("0.")):
        raise InputError("표기 면적이 수치 범위를 벗어납니다")
    return value


def _edges(path):
    """해치 선·호를 순서대로 읽는다. 떨어진 끝점은 선으로 잇지 않는다."""
    if len(path.edges) > _MAX_VERTICES:
        raise InputError("해치 경계의 선과 원호가 너무 많습니다")
    vertices = []
    previous = None
    for edge in path.edges:
        if not isinstance(edge, (LineEdge, ArcEdge)):
            raise InputError("해치의 타원호와 스플라인은 지원하지 않습니다")
        start, end = edge.real_start_point, edge.real_end_point
        if previous is not None and not previous.isclose(start, rel_tol=0, abs_tol=1e-9):
            raise InputError("해치 경계의 끝점이 연결되지 않았습니다")
        previous = end
        if isinstance(edge, LineEdge):
            vertices.append((start.x, start.y, 0.))
            continue
        angle = arc_angle_span_deg(edge.start_angle, edge.end_angle)
        if (not 0 < angle <= 360 or not 0 < edge.radius < math.inf
                or abs(edge.end_angle - edge.start_angle) > 360):
            raise InputError("해치 원호의 각도 또는 반지름을 확인하세요")
        sign = 1 if edge.ccw else -1
        if angle == 360:
            opposite = 2 * edge.center - start
            vertices.extend([(start.x, start.y, sign), (opposite.x, opposite.y, sign)])
        else:
            vertices.append((start.x, start.y, sign * math.tan(math.radians(angle) / 4)))
    if not vertices or not previous.isclose(path.edges[0].real_start_point, rel_tol=0, abs_tol=1e-9):
        raise InputError("해치 경계가 닫히지 않았습니다")
    return vertices


def _paths(entity):
    if entity.dxftype() == "LWPOLYLINE":
        if not entity.closed:
            raise InputError("닫히지 않은 폴리선입니다")
        if entity.has_width or entity.dxf.thickness:
            raise InputError("폭이나 두께가 있는 폴리선은 보류합니다")
        yield entity.get_points("xyb")
        return
    if not 1 <= len(entity.paths) <= 64 or entity.dxf.hatch_style != 0:
        raise InputError("일반 해치의 경계 1~64개만 지원합니다")
    for path in entity.paths:
        if isinstance(path, PolylinePath) and path.is_closed:
            yield path.vertices
        elif isinstance(path, EdgePath):
            yield _edges(path)
        else:
            raise InputError("닫힌 해치 폴리선 또는 선과 원호로 된 경계가 필요합니다")


def _ring(vertices):
    """현 다각형의 부호 면적에 각 원호와 현 사이의 부호 면적을 더한다."""
    if not 2 <= len(vertices) <= _MAX_VERTICES:
        raise InputError("경계의 꼭짓점 수를 확인하세요")
    vertices = [tuple(map(float, row)) for row in vertices]
    if not all(math.isfinite(n) for row in vertices for n in row):
        raise InputError("경계에 유효하지 않은 좌표가 있습니다")
    x0, y0, _ = vertices[0]
    pieces = []
    outline = []
    max_sag = 0.
    for i, (x, y, b) in enumerate(vertices):
        u, v, _ = vertices[(i + 1) % len(vertices)]
        dx, dy = u - x, v - y
        if not dx and not dy:
            if b:
                raise InputError("시작점과 끝점이 같은 폴리선 원호입니다")
            continue
        outline.append([x, y])
        pieces.append(((x - x0) * (v - y0) - (y - y0) * (u - x0)) / 2)
        if b:
            angle = 4 * math.atan(b)
            radius = math.hypot(dx, dy) * (abs(b) + 1 / abs(b)) / 4
            # 작은 각에서 각도와 사인의 차가 0으로 소실되지 않게 한다.
            segment = (angle - math.sin(angle) if abs(angle) >= .001 else
                       angle ** 3 / 6 * (1 - angle ** 2 / 20))
            pieces.append(radius * radius * segment / 2)

            # 표시와 위상 검사에만 현을 쓴다. 반지름 벡터를 시점 기준으로 회전한다.
            count = max(2, math.ceil(abs(math.degrees(angle)) * 2))
            if len(outline) + count > _MAX_VERTICES:
                raise InputError("표시할 경계 절점이 너무 많습니다")
            max_sag = max(max_sag, 2 * radius * math.sin(angle / (4 * count)) ** 2)
            k = (1 / b - b) / 4
            rx, ry = -dx / 2 + dy * k, -dy / 2 - dx * k
            for j in range(1, count):
                t = angle * j / count
                c, s = -2 * math.sin(t / 2) ** 2, math.sin(t)
                outline.append([x + (rx*c - ry*s), y + (rx*s + ry*c)])
    area = abs(math.fsum(pieces))
    if not _finite(area) or not area or not 3 <= len(outline) <= _MAX_VERTICES:
        raise InputError("경계 면적이나 절점 수를 확인하세요")
    polygon = Polygon(outline)
    if not polygon.is_valid or not polygon.area:
        raise InputError("경계가 자체 교차하거나 퇴화했습니다")
    outline.append(outline[0])
    return polygon, area, outline, max_sag


def _geometry(entity, factor):
    rings = []
    total_nodes = 0
    for vertices in _paths(entity):
        ring = _ring(vertices)
        total_nodes += len(ring[2]) - 1
        if total_nodes > _MAX_VERTICES:
            raise InputError("표시할 경계 절점이 너무 많습니다")
        rings.append(ring)
    values = []
    for shape, area, _, sag in rings:
        depth = 0
        for other, _, _, other_sag in rings:
            if shape is other:
                continue
            # 근사선 사이가 두 호의 최대 시고 합보다 좁으면 접촉을 배제할 수 없다.
            eps = 16 * max(map(math.ulp, shape.bounds + other.bounds))
            if shape.boundary.distance(other.boundary) <= sag + other_sag + eps:
                raise InputError("해치 경계가 교차하거나 접촉 여부가 불확실합니다")
            depth += int(other.contains(shape))
        values.append(-area if depth % 2 else area)
    total = math.fsum(values) * factor
    if not _finite(total) or total <= 0:
        raise InputError("환산 면적이 수치 범위를 벗어납니다")
    return total, [line for _, _, line, _ in rings]


def read_section(path: Path, spec: dict) -> dict:
    """설정·파일 오류는 InputError, 개별 객체 판독 보류는 issues와 None으로 반환한다."""
    factor = _validate(spec)
    if Path(path).suffix.lower() != ".dxf":
        raise InputError("변환된 DXF 파일을 지정하세요")
    try:
        doc = ezdxf.readfile(path)
        layout = doc.layouts.get(spec.get("layout", "Model"))
    except (OSError, ezdxf.DXFError, ValueError, KeyError, IndexError) as exc:
        raise InputError("DXF 파일과 지정한 배치 이름을 확인하세요") from exc

    result = dict(area_m2=None, label_m2=None, boundary_handle=None, label_handle=None,
                  outlines=[], issues=[])
    for role, name in (("boundary", "단면 경계"), ("label", "표기 면적")):
        if role == "label" and not ({"label_handle", "label_layer"} & spec.keys()):
            continue
        try:
            entity = _select(layout, spec, role)
            result[role + "_handle"] = entity.dxf.handle
            if role == "label":
                result["label_m2"] = _read_label(entity)
            else:
                result["area_m2"], result["outlines"] = _geometry(entity, factor)
        except InputError as exc:
            result["issues"].append(f"{name} 보류: {exc}")
        except (ezdxf.DXFError, ArithmeticError, ValueError, IndexError, GEOSException):
            result["issues"].append(f"{name} 보류: 객체 형상과 값을 확인하세요")
    return result
