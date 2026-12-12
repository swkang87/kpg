"""검증된 종횡단 결과와 승인 지형지물로 관보 검토용 도면 세트를 만든다."""
from bisect import bisect_left
from collections import defaultdict
import json
from math import isfinite
from pathlib import Path

from .civil_sheets_layout import MAX_PAGES, PAPERS, paper_dxf, read_plan, world_dxf
from .config import InputError
from .crs import projected
from .evidence import read_record, verify_result
from .field_tasks import _check
from .report import write_csv
from .road_features_model import LABELS, table

DEFAULT_TEMPLATE = {
    "company": "(주)관보종합기술단", "project": "도면 검토용 예시", "number": "KPG",
    "author": "", "reviewer": "", "datum": "",
    "plan_paper": "A3", "profile_paper": "A1", "section_paper": "A3",
    "plan_scale": 500, "profile_scale": 600, "vertical_scale": 300, "section_scale": 100,
    "per_sheet": 3,
}
_LENGTHS = dict(company=20, project=30, number=10, author=6, reviewer=6, datum=16)


def validate_template(data):
    if not isinstance(data, dict) or set(data) - DEFAULT_TEMPLATE.keys():
        raise InputError("도면 서식에 지원하지 않는 키가 있습니다")
    cfg = {**DEFAULT_TEMPLATE, **data}
    for key, value in cfg.items():
        if key in _LENGTHS:
            if (not isinstance(value, str) or not value.isprintable() or len(value.strip()) > _LENGTHS[key]
                    or "%%" in value or "\\" in value or "%<" in value
                    or (key == "number" and value.strip().startswith(("=", "+", "-", "@")))
                    or (key in ("company", "project", "number") and not value.strip())):
                raise InputError(f"도면 서식 {key} 글자와 길이(최대 {_LENGTHS[key]}자)를 확인하세요")
            cfg[key] = value.strip()
        elif key.endswith("_paper"):
            if not isinstance(value, str) or value not in PAPERS:
                raise InputError(f"도면 서식 {key} 용지는 A1, A2, A3을 지원합니다")
        else:
            low, high = (1, 3) if key == "per_sheet" else (10, 100000)
            if type(value) is not int or not low <= value <= high:
                raise InputError(f"도면 서식 {key} 값은 {low}~{high} 정수여야 합니다")
    return cfg


def _num(value, key):
    try:
        result = float(value)
        if isfinite(result) and abs(result) <= 1e8:
            return result
    except (TypeError, ValueError, OverflowError):
        pass
    raise InputError(f"{key} 수치와 단위(m)를 확인하세요")


def _profile(path, rows, cancel):
    from .sections import LONG_FIELDS

    stations = {r["station"]: r for r in rows}
    profile = []
    for r in table(path, LONG_FIELDS, 100000, cancel):
        x = _num(r["station_m"], "종단 거리")
        z = _num(r["elevation_m"], "지반고") if r["elevation_m"] else None
        if profile and x <= profile[-1][0]:
            raise InputError("종단 거리 중복 또는 순서를 확인하세요")
        if r["station"]:
            section = stations.pop(r["station"], None)
            if not section or x != section["station_m"] or z != section["center_elevation_m"]:
                raise InputError("종단과 횡단의 측점 거리 또는 지반고가 일치하지 않습니다")
        profile.append((x, z))
    if not profile or stations:
        raise InputError("종단에 횡단 측점이 빠졌습니다")
    return profile


def _design(path, profile, datum, cancel):
    if not path:
        return []
    if not datum:
        raise InputError("계획고 대조에 사용할 점군의 표고 기준을 확인하고 서식의 datum에 입력하세요")
    design = []
    for r in table(path, ("station_m", "design_m", "datum"), 100000, cancel):
        x, z = _num(r["station_m"], "계획고 거리"), _num(r["design_m"], "계획고")
        if not profile[0][0] <= x <= profile[-1][0] or (design and x <= design[-1][0]):
            raise InputError("계획고 거리는 종단 범위 안에서 중복 없이 증가해야 합니다")
        if r["datum"].strip() != datum:
            raise InputError("계획고와 점군의 표고 기준이 다릅니다")
        design.append((x, z))
    if len(design) < 2:
        raise InputError("계획고를 두 측점 이상 입력하세요")
    return design


def _interpolate(knots, x):
    """계획고의 두 절점 사이만 선형 보간한다. 지반고의 결측은 메우지 않는다."""
    i = bisect_left(knots, x, key=lambda point: point[0])
    if i < len(knots) and x == knots[i][0]:
        return knots[i][1]
    if not 0 < i < len(knots):
        return None
    a, z = knots[i-1]
    b, v = knots[i]
    return z+(v-z)*((x-a)/(b-a))


def _levels(rows, profile, design):
    names = {r["station_m"]: r["station"] for r in rows}
    for x, z in profile:
        planned = _interpolate(design, x)
        delta = z-planned if planned is not None and z is not None else None
        yield dict(station=names.get(x, ""), station_m=x, ground_m=z, design_m=planned,
                   cut_m=None if delta is None else max(0., delta),
                   fill_m=None if delta is None else max(0., -delta))


def build(source: Path, folder: Path, *, features=None, template=None, design=None, cancel=None):
    from .civil_render import render
    from .civil_sheets_views import draw_plans, draw_profiles, draw_sections
    from .road_features import approved, read_sections

    _check(cancel)
    if any(folder.iterdir()):
        raise InputError("도면 세트는 새 빈 폴더에만 저장합니다")
    cfg = validate_template(read_record(template, 65536) if template else {})
    record, rows, sections = read_sections(source, cancel=cancel)
    if not {"profile.csv", "section_plan.dxf"} <= record.get("artifacts", {}).keys():
        raise InputError("종단 CSV와 평면 DXF가 검증된 cad-sheets 결과가 필요합니다")
    if len(rows) > (MAX_PAGES-2)*cfg["per_sheet"]:
        raise InputError("횡단 수가 많아 도면이 100장을 초과합니다. 구간을 나누세요")
    report = record["summary"]
    original = report.get("vertical_reference")
    if original and cfg["datum"] and original != cfg["datum"]:
        raise InputError("서식과 원본의 표고 기준이 다릅니다")
    if original:
        cfg = validate_template(dict(cfg, datum=original))
    _, crs = projected(report["crs"])
    profile = _profile(source / "profile.csv", rows, cancel)
    knots = _design(design, profile, cfg["datum"], cancel)
    levels = list(_levels(rows, profile, knots))
    summary = [r for r in levels if r["station"]]
    axis, spans = read_plan(source / "section_plan.dxf", rows)
    related = verify_result(features, cancel) if features else None
    points = approved(features, source, cancel=cancel) if features else []
    groups = defaultdict(list)
    by_section = defaultdict(list)
    for p in points:
        groups[p["segment"]].append(p)
        by_section[p["station"]].append(p)
    for group in groups.values():
        group.sort(key=lambda p: p["station_m"])
    warnings, pages = [], []
    if not cfg["datum"]:
        warnings.append("점군의 표고 기준이 미확인입니다")
    if not knots:
        warnings.append("계획고를 입력하지 않아 설계와 절토고·성토고를 표시하지 않았습니다")
    if any(r["ground_m"] is None for r in levels):
        warnings.append("지반고가 없는 위치에서 종단 지반선을 끊었습니다")
    gap = _num(report["sections"].get("max_gap_m", .5), "최대 결측 간격")
    draw_plans(pages, cfg, axis, spans, rows, groups.values(), warnings, cancel)
    draw_profiles(pages, cfg, profile, knots, summary, cancel)
    draw_sections(pages, cfg, rows, sections, by_section, summary, gap, cancel)
    records = [p.finish(i, len(pages), cfg, crs) for i, p in enumerate(pages, 1)]
    if points:
        table_rows = [dict(label=LABELS[p["kind"]], **p) for p in points]
        write_csv(folder / "features.csv", tuple(table_rows[0]), table_rows)
    world_dxf(folder, axis, spans, rows, groups.values())
    paper_dxf(folder, pages, records, cancel)
    for name, data in (("levels", levels), ("pages", records), ("origins", [o for p in pages for o in p.origins])):
        write_csv(folder / f"{name}.csv", tuple(data[0]), data)
    (folder / "template.json").write_text(json.dumps(cfg, indent=2, ensure_ascii=False)+"\n", encoding="utf-8")
    printed = render(pages, folder, cancel=cancel)
    if printed["print_warnings"]:
        warnings.append("인쇄 전 글자와 선의 간격을 print_check.csv에서 확인하세요")
    for path, before in ((source, record), (features, related)):
        if path and verify_result(path, cancel)["record_sha256"] != before["record_sha256"]:
            raise InputError("도면 작성 중 원본 결과가 바뀌었습니다")
    return dict(pages=len(pages), plan_pages=sum(p.kind == "plan" for p in pages),
                profile_pages=sum(p.kind == "profile" for p in pages),
                section_pages=sum(p.kind == "sections" for p in pages), stations=len(rows),
                crs=crs, datum=cfg["datum"], design_points=len(knots), features=len(points),
                source_record=record["record_sha256"], feature_record=related["record_sha256"] if related else None,
                warnings=warnings, **printed)
