"""보관자가 모형 공간에서 직접 확인한 현황 기하만 새 DXF로 전달한다."""
from collections import Counter
from math import isfinite

import ezdxf

from .design_road import _fields, _label
from .design_task import _file, _publish, _save, _verify_inputs
from .evidence import fingerprint, read_record
from .report import sha256


def _shape(e):
    kind = e.dxftype()
    d = e.dxf
    if kind == "LINE":
        points = [list(d.start), list(d.end)]
    elif kind == "POINT":
        points = [list(d.location)]
    elif kind == "LWPOLYLINE" and tuple(d.extrusion) == (0, 0, 1):
        if d.const_width or any(a or b for _, _, a, b, _ in e):
            return None
        points = [list(p) for p in e.get_points("xyb")]
        if len(points) < 2:
            return None
        points.append([int(e.closed), d.elevation])
    elif kind in ("ARC", "CIRCLE") and tuple(d.extrusion) == (0, 0, 1):
        points = [list(d.center), [d.radius]]
        if kind == "ARC":
            points.append([d.start_angle, d.end_angle])
    else:
        return None
    if d.get("thickness", 0) or not all(isfinite(v) for p in points for v in p):
        return None
    return kind, points


def _draw(space, kind, points):
    if kind == "LINE":
        space.add_line(*points)
    elif kind == "POINT":
        space.add_point(*points)
    elif kind == "LWPOLYLINE":
        closed, z = points[-1]
        space.add_lwpolyline(points[:-1], format="xyb", close=bool(closed), dxfattribs={"elevation": z})
    elif kind == "ARC":
        space.add_arc(points[0], *points[1], *points[2])
    else:
        space.add_circle(points[0], *points[1])


def _entities(doc):
    for block in doc.blocks:
        space = block.name
        for entity in block:
            yield space, entity
            if entity.dxftype() == "INSERT":
                for attribute in entity.attribs:
                    yield space, attribute


def handoff(source, mapping, output):
    source, mapping = _file(source), _file(mapping)
    tracked = {p: sha256(p) for p in (source, mapping)}
    rule = read_record(mapping)
    _fields(rule, "source_sha256 reviewer operator existing exclude")
    if (tracked[source] != rule["source_sha256"] or
            _label(rule["reviewer"], "검토자").casefold() == _label(rule["operator"], "입력자").casefold()):
        raise ValueError("원도 지문과 별도 사본 검토자를 확인하세요")
    allow, exclude = rule["existing"], rule["exclude"]
    if (not isinstance(allow, list) or not all(isinstance(h, str) for h in allow)
            or len(set(allow)) != len(allow) or not isinstance(exclude, dict) or set(allow) & exclude.keys()):
        raise ValueError("현황 핸들 목록과 제외 사유를 중복 없이 지정하세요")
    for reason in exclude.values():
        _label(reason, "제외 사유")
    try:
        doc = ezdxf.readfile(source)
    except ezdxf.DXFError as exc:
        raise ValueError("DXF 원도를 확인하세요") from exc
    if doc.units != ezdxf.units.M:
        raise ValueError("현황 사본은 m 단위를 확인한 원도만 지원합니다")
    accepted, holds, removed = [], [], Counter()
    model = doc.modelspace().block_record.dxf.name
    allowed, seen = set(allow), set()
    for space, e in _entities(doc):
        h, layer = e.dxf.handle, e.dxf.layer
        seen.add(h)
        role = doc.layers.get(layer) if layer in doc.layers else None
        reason = exclude.get(h)
        if space != model:
            reason = "배치·블록 정의"
        elif role is None:
            holds.append(h)
            continue
        elif role.is_off() or role.is_frozen() or e.dxf.invisible:
            reason = "동결·끄기·숨김"
        if reason:
            if h in allowed:
                holds.append(h)
            removed[space, layer, reason] += 1
        elif h in allowed and (shape := _shape(e)):
            accepted.append(shape)
        else:
            holds.append(h)
    holds.extend(sorted((allowed | exclude.keys()) - seen))

    def build(folder):
        result = dict(format="KPG-handoff/1", source_sha256=tracked[source], rules_sha256=tracked[mapping],
                      reviewer=rule["reviewer"], operator=rule["operator"], approved=len(accepted),
                      removed=[dict(space=s, layer=l, reason=r, count=n) for (s, l, r), n in removed.items()],
                      unresolved=holds, ready=False)
        if accepted and not holds and len(accepted) == len(allowed):
            target = folder/"input"
            target.mkdir()
            path = target/"existing.dxf"
            draft = ezdxf.new("R2010", units=ezdxf.units.M)
            for shape in accepted:
                _draw(draft.modelspace(), *shape)
            draft.saveas(path)
            copy = ezdxf.readfile(path)
            shapes = [_shape(e) for _, e in _entities(copy)]
            if copy.units != doc.units or shapes != accepted or copy.audit().has_errors:
                raise ValueError("사본의 좌표·단위·객체가 승인 목록과 다릅니다")
            result.update(ready=True, geometry_sha256=fingerprint(shapes), input_sha256=sha256(path))
        _verify_inputs(tracked)
        _save(folder/"holder.json", result)
        return result

    return _publish(output, "design-handoff", build)
