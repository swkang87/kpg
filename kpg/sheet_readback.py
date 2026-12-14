"""KPG 횡단 DXF의 계산선 적분과 폐합 경계 면적을 최초 발행값에 대조한다."""
from math import fsum, isfinite
from pathlib import Path

import ezdxf
from shapely import Polygon, STRtree, box, union_all
from shapely.errors import GEOSException

from designcore.section_regions import areas

from .sheet_compare import Trace, metres


_ROLES = {"ground": "원지반선", "stripped": "제거 후 지반선", "surface": "포장면",
          "review_left": "좌측 사면 검토선", "review_right": "우측 사면 검토선",
          "ripping": "리핑암선", "blasting": "발파암선", "formation": "노상 상단",
          "bottom": "노상 하단", "step_path": "층따기선", "design": "토공선", "cut": "절토 경계", "fill": "성토 경계"}
_BOUNDARIES = ("cut", "fill")
# DXF 실수 저장과 단위 변환의 오차만 흡수한다. 과업의 허용오차나 표시 자릿수와 무관하다.
_MM = 1e-7
_M2 = 1e-7


def _tag(obj):
    if obj.has_xdata("KPG_XS"):
        tags = obj.get_xdata("KPG_XS")
        if len(tags) == 3 and all(code == 1000 for code, _ in tags):
            return tuple(value for _, value in tags)
    return None


def _inventory(entries):
    handles = {}
    for sid, entry in entries.items():
        for role, ids in entry["entities"].items():
            if role not in _ROLES or (role not in _BOUNDARIES and len(ids) != 1):
                raise ValueError("발행 기록의 단면 객체 종류와 개수를 확인하세요")
            for handle in ids:
                if handle in handles or handle not in entry["vertices"]:
                    raise ValueError("발행 기록의 객체 핸들이 중복되거나 정점이 없습니다")
                handles[handle] = (sid, role)
    texts = set()
    for entry in entries.values():
        for handle in entry.get("texts", {}):
            if handle in texts or handle in handles:
                raise ValueError("발행 기록의 문자 핸들이 중복되었습니다")
            texts.add(handle)
    return handles, texts


def _unassigned(entries, extras, holds):
    # 추가한 선은 자동으로 계산에 넣지 않는다. 단면 영역과 겹치면 그 행도 검토 대상이다.
    tree = STRtree([box(*entry["bbox"]) for entry in entries])
    for obj in extras:
        if obj.dxftype() == "LINE":
            points = [tuple(obj.dxf.start)[:2], tuple(obj.dxf.end)[:2]]
        elif obj.dxftype() == "LWPOLYLINE" and len(obj):
            points = obj.get_points("xy")
        else:
            continue
        if all(isfinite(v) for p in points for v in p):
            xs, ys = zip(*points)
            for i in tree.query(box(min(xs), min(ys), max(xs), max(ys))):
                holds.setdefault(entries[i]["id"], "단면 영역에 식별할 수 없는 추가 선이 있습니다")


def _index(doc, manifest, layers):
    """핸들과 확장 데이터가 모두 일치해야 한다. 위치가 비슷한 선으로 대체하지 않는다."""
    entries = {row["id"]: row for row in manifest["sections"]}
    if not entries or len(entries) != len(manifest["sections"]):
        raise ValueError("발행 기록의 단면 식별자를 확인하세요")
    expected, texts = _inventory(entries)
    objects, holds, extras = {}, {}, []
    matched = foreign = tagged = False
    reserved = {layer.casefold() for layer in layers.values()}
    for obj in doc.modelspace():
        handle = obj.dxf.handle
        if handle in texts:
            # 새로 쓴 수량 문자를 면적 계산에 사용하지 않는다.
            if obj.dxftype() == "TEXT":
                objects[handle] = obj
            continue
        tag = _tag(obj)
        own = tag is not None and tag[0] == manifest["id"]
        tagged |= own
        foreign |= tag is not None and not own
        if handle not in expected:
            if own and tag[1] in entries:
                holds[tag[1]] = "발행 후 복사되거나 추가된 단면 객체가 있습니다. 핸들 변경 확인"
            elif obj.has_xdata("KPG_XS") or (obj.dxf.layer.casefold() in reserved
                                             and obj.dxftype() not in ("TEXT", "MTEXT")):
                extras.append(obj)
            continue
        matched |= own
        sid, role = expected[handle]
        if handle in objects or tag != (manifest["id"], sid, role):
            holds[sid] = f"{_ROLES[role]}의 핸들 중복 또는 단면 식별 정보 불일치"
        elif obj.dxf.layer.casefold() != layers[role].casefold():
            holds[sid] = f"{_ROLES[role]}의 레이어가 바뀌었습니다"
        objects[handle] = obj
    if expected and not tagged and foreign:
        raise ValueError("발행 기록과 일치하는 단면 식별 정보가 없는 DXF입니다. 다른 발행본입니다. 도서 열기에서 원래 도서의 대조 번호를 확인하세요")
    if expected and not matched and not tagged:
        raise ValueError("발행 기록과 일치하는 단면 식별 정보가 없는 DXF입니다. 원본 도서의 sections/sheets.dxf 사본을 확인하세요")
    for handle, (sid, role) in expected.items():
        if handle not in objects:
            holds.setdefault(sid, f"{_ROLES[role]} 객체 누락")
    if extras:
        _unassigned(manifest["sections"], extras, holds)
    return objects, holds, [obj.dxf.handle for obj in extras]


def _vertices(obj, role, bbox):
    if obj.dxftype() != "LWPOLYLINE" or obj.closed != (role in _BOUNDARIES):
        raise ValueError(f"{_ROLES[role]}의 폴리선 종류 또는 폐합 상태를 확인하세요")
    if (obj.has_arc or obj.has_width or obj.dxf.thickness or obj.dxf.elevation
            or tuple(obj.dxf.extrusion) != (0, 0, 1)):
        raise ValueError(f"{_ROLES[role]}은 폭과 두께가 없는 기본 XY 평면의 직선만 지원합니다")
    left, bottom, right, top = bbox
    points = [(float(x), float(y)) for x, y in obj.get_points("xy")]
    if len(points) < (3 if obj.closed else 2) or not all(
            left - _MM <= x <= right + _MM and bottom - _MM <= y <= top + _MM for x, y in points):
        raise ValueError(f"{_ROLES[role]}의 정점 누락 또는 단면 영역 이탈")
    return points


def _same(points, reference):
    return len(points) == len(reference) and all(
        abs(x - u) <= _MM and abs(y - v) <= _MM for (x, y), (u, v) in zip(points, reference))


def _measure(entry, objects, sx, sy, profiles):
    # 지반과 토공선은 실제 횡거리·표고로 복원한다. 폐합 경계는 종이 면적에 축별 계수를 곱한다.
    traces = []
    ground_role = "stripped" if "stripped" in entry["entities"] else "ground"
    lines, rings, changed = {}, {"cut": [], "fill": []}, []
    for role, handles in entry["entities"].items():
        for number, handle in enumerate(handles, 1):
            points = _vertices(objects[handle], role, entry["bbox"])
            original = entry["vertices"][handle]
            different = not _same(points, original)
            if different and role not in changed:
                changed.append(role)
            if role in _BOUNDARIES:
                polygon = Polygon(points)
                if not polygon.is_valid or polygon.area <= 0:
                    raise ValueError(f"{_ROLES[role]}의 자체 교차 또는 면적 소실")
                rings[role].append(polygon)
            else:
                lines[role] = metres(points, entry, sx, sy)
            if profiles is not None and (different or role in ("design", ground_role)):
                before = metres(original, entry, sx, sy)
                if role in _BOUNDARIES:
                    after = metres(points, entry, sx, sy)
                    before, after = before + before[:1], after + after[:1]
                else:
                    after = lines[role]
                name = _ROLES[role] + (f" {number}" if len(handles) > 1 else "")
                traces.append(Trace(role, name, before, after, different))

    ground = lines.get("stripped", lines.get("ground"))
    if not ground or "design" not in lines:
        raise ValueError("계산에 필요한 지반선 또는 토공선이 없습니다")
    cut, fill = areas(ground, lines["design"], allow_vertical_chain="ledger" in entry)
    boundary = {k: fsum(p.area for p in v) * sx * sy for k, v in rings.items()}
    if not all(map(isfinite, (cut, fill, *boundary.values()))):
        raise ValueError("면적이 수치 범위를 초과했습니다")
    polygons = rings["cut"] + rings["fill"]
    if len(polygons) > 1 and sum(boundary.values()) - union_all(polygons).area * sx * sy > _M2:
        raise ValueError("절토·성토 폐합 경계가 중첩됩니다")
    if profiles is not None:
        profiles[entry["id"]] = sorted(traces, key=lambda t: (not t.changed, t.role != "design"))
    return {"cut": cut, "fill": fill}, boundary, changed


def _row(entry, objects, hold, sx, sy, profiles):
    edited = [handle for handle, text in entry.get("texts", {}).items()
              if handle not in objects or objects[handle].dxf.text != text]
    row = dict(id=entry["id"], sheet=entry["sheet"], label=entry["label"],
               base_cut_m2=entry["cut_m2"], base_fill_m2=entry["fill_m2"],
               cut_m2=None, fill_m2=None, delta_cut_m2=None, delta_fill_m2=None,
               boundary_cut_m2=None, boundary_fill_m2=None, changed_roles=[], changed_text_handles=edited,
               status="hold", issue="")
    if hold or entry["issue"] or entry["cut_m2"] is None or entry["fill_m2"] is None:
        row["issue"] = hold or entry["issue"] or "원판 면적 미산정"
        return row
    try:
        amounts, boundary, changed = _measure(entry, objects, sx, sy, profiles)
    except ValueError as exc:
        row["issue"] = str(exc)
        return row
    except (ArithmeticError, GEOSException, ezdxf.DXFError):
        row["issue"] = "객체 좌표와 단면 형상을 확인하세요"
        return row
    row["changed_roles"] = changed
    reasons = [f"{_ROLES[role]} 형상 변경" for role in changed]
    if "ground" in changed and "stripped" in entry["entities"]:
        reasons.append("제거 후 지반선 기준으로 재계산")
    for key, name in (("cut", "절토"), ("fill", "성토")):
        value = amounts[key]
        delta = value - entry[key + "_m2"]
        row[key + "_m2"] = value
        row["boundary_" + key + "_m2"] = boundary[key]
        row["delta_" + key + "_m2"] = delta
        if abs(delta) > _M2:
            reasons.append(f"{name} 원판 대비 {delta:+.7f} ㎡")
        if abs(boundary[key] - value) > _M2:
            reasons.append(f"{name} 폐합 면적과 토공선 적분 불일치")
    row.update(status="changed" if reasons else "same", issue=", ".join(reasons))
    return row


def audit(manifest: dict, drawing: Path, *, profiles=None) -> dict:
    """단면별 동일·변경·보류를 돌려준다. 원판과 수정 도면은 읽기만 한다."""
    if profiles is not None:
        profiles.clear()
    if Path(drawing).suffix.lower() != ".dxf":
        raise ValueError("KPG에서 만든 횡단면 DXF 사본을 지정하세요")
    try:
        doc = ezdxf.readfile(drawing)
    except (OSError, ezdxf.DXFError, ValueError, TypeError, KeyError, IndexError, ArithmeticError) as exc:
        raise ValueError("수정 DXF를 열 수 없습니다") from exc
    if doc.units != ezdxf.units.MM:
        raise ValueError("도면의 단위가 발행 도면의 mm와 다릅니다")
    try:
        cfg = manifest["template"]
        layers = {role: cfg["layers"][role]["name"] for role in _ROLES if role in cfg["layers"]}
        sx, sy = cfg["scale_x"] / 1000, cfg["scale_y"] / 1000
        if not (0 < sx < float("inf") and 0 < sy < float("inf")):
            raise ValueError("횡단 도면의 축척을 확인하세요")
        objects, holds, extras = _index(doc, manifest, layers)
        rows = [_row(e, objects, holds.get(e["id"]), sx, sy, profiles) for e in manifest["sections"]]
    except (AttributeError, TypeError, KeyError, IndexError, OverflowError, ezdxf.DXFError) as exc:
        raise ValueError("발행 기록과 DXF의 단면 식별 정보 및 수치를 확인하세요") from exc
    for row in rows:
        if row["changed_text_handles"]:
            row["changed_roles"].append("text")
            row["issue"] = (row["issue"] + ", " if row["issue"] else "") + "측점 또는 수량 문자 변경"
            if row["status"] == "same":
                row["status"] = "changed"
    issues = [f"{r['label']}  {r['issue']}" for r in rows if r["status"] != "same"]
    if extras:
        issues.append(f"단면을 식별하지 못한 추가 객체 {len(extras)}개. 핸들 {', '.join(extras[:10])}")
    return dict(format="KPG-sheet-check/1", status="review" if issues else "calculated",
                issues=issues, rows=rows, unassigned_handles=extras, tolerance_mm=_MM, tolerance_m2=_M2)
