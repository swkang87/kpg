"""평면·종단의 표제란, 실척 인쇄와 발행 직후 측점·도면 좌표 검산."""
from math import dist

import ezdxf

from . import civil_render
from .civil_sheets_layout import paper_dxf
from .sheet_template import _text


def _heading(text, limit, title, issues):
    value = " ".join(text.split())
    if len(value) > limit:
        issues.append(f"표제란 {title}을 줄여 표시했습니다. 전체 값은 road_sheets.json에서 확인하세요")
        value = value[:limit-3] + "..."
    _text(value, title, limit)
    return value


def _read_points(path, layer):
    doc = ezdxf.readfile(path)
    audit = doc.audit()
    if doc.units != ezdxf.units.MM or audit.has_errors or audit.has_fixes:
        raise ValueError(f"{path.name} 도면 단위와 객체를 확인하세요")
    points, ground = set(), {}
    for entity in doc.modelspace():
        if entity.dxf.layer == "GROUND" and entity.dxftype() == "LINE":
            a, b = entity.dxf.start, entity.dxf.end
            # 고립된 지반고는 선분 연결이 없어도 십자 표시의 중심으로 검산한다.
            if a.x == b.x and abs(abs(a.y-b.y)-2) <= 1e-7:
                ground.setdefault(a.x, []).append((a.y+b.y)/2)
        if entity.dxf.layer != layer:
            continue
        if entity.dxftype() == "LWPOLYLINE":
            points.update(entity.get_points("xy"))
        elif entity.dxftype() == "LINE":
            a, b = entity.dxf.start, entity.dxf.end
            points.update(((a.x, a.y), (b.x, b.y)))
    return points, ground


def _check(pages, records, rows, path, cfg):
    plan = pages[0].kind == "plan"
    keys = ("e_m", "n_m") if plan else ("station_m", "design_z_m")
    scales = (cfg["plan_scale"],)*2 if plan else (cfg["profile_scale_x"], cfg["profile_scale_y"])
    points, ground = _read_points(path, "AXIS" if plan else "DESIGN")
    indexed = {row["sheet_id"]: row for row in rows}
    for page, meta in zip(pages, records, strict=True):
        first = page.origins[0]
        meta["anchors"] = page.origins
        for anchor in page.origins:
            row = indexed.get(anchor["station"])
            if not row or page.name in row[page.kind+"_pages"]:
                raise ValueError(f"{page.name} 단면 식별자 오류 또는 중복입니다")
            x, y = (row[k] for k in keys)
            u, v = anchor["paper_x_mm"], anchor["paper_y_mm"]
            expected = (first["paper_x_mm"]+(x-first["x_m"])*1000/scales[0],
                        first["paper_y_mm"]+(y-first["y_m"])*1000/scales[1])
            if ((anchor["scale_x"], anchor["scale_y"]) != scales
                    or dist((x, y), (anchor["x_m"], anchor["y_m"])) > 1e-7
                    or dist((u, v), expected) > 1e-6
                    or (u+meta["dxf_x_mm"], v) not in points):
                raise ValueError(f'{page.name} {row["sheet_label"]} DXF 좌표와 설계판 또는 축척이 다릅니다')
            if not plan and row["ground_z_m"] is not None:
                gh = v+(row["ground_z_m"]-y)*1000/scales[1]
                if not any(abs(z-gh) <= 1e-6 for z in ground.get(u+meta["dxf_x_mm"], ())):
                    raise ValueError(f'{page.name} {row["sheet_label"]} 종단 지반고가 횡단과 다릅니다')
            row[page.kind+"_pages"].append(page.name)
    if any(not r[pages[0].kind+"_pages"] for r in rows):
        raise ValueError(f"{path.name}에 누락된 단면이 있습니다")


def publish(folder, plans, profiles, cfg, manifest):
    issues = manifest["issues"]
    crs = _heading(manifest["horizontal_crs"], 24, "평면 좌표계", issues)
    title = _heading(cfg["project"] or manifest["name"], 30, "공사명", issues)
    datum = _heading(manifest["vertical_datum"], 20, "표고 기준", issues)
    revision = _heading(manifest["revision"], 30 if manifest["revision"].isascii() else 12, "판번호", issues)
    from .terrain_link import notice
    frame = dict(cfg, project=title, datum=datum, warning=notice(manifest.get("terrain_review")))
    offset = 0
    for pages in (plans, profiles):
        if not pages or any(not p.origins for p in pages):
            raise ValueError("평면·종단 도면에 측점이 없는 장이 있습니다")
        kind = pages[0].kind
        target = folder/kind
        target.mkdir()
        records = [p.finish(i, len(plans)+len(profiles), frame, crs, revision=revision)
                   for i, p in enumerate(pages, offset+1)]
        offset += len(pages)
        paper_dxf(target, pages, records, None)
        dxf = target/f"{kind}.dxf"
        (target/"civil_sheets.dxf").rename(dxf)
        _check(pages, records, manifest["stations"], dxf, cfg)
        result = civil_render.render(pages, target)
        (target/result["pdf"]).rename(target/f"{kind}.pdf")
        if result["print_warnings"]:
            issues.append(f'{records[0]["title"]} 인쇄 여백과 문자 배치 확인 '
                          f'{result["print_warnings"]}건 ({kind}/print_check.csv)')
        manifest[kind+"_pages"] = records
