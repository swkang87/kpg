"""명시한 지형과 평면선형으로 계산용 야장과 종횡단 도면을 함께 만든다."""
from dataclasses import asdict, replace
import json
from pathlib import Path

from designcore.alignment import build_road_alignment
from designcore.fieldbook import COLUMNS
from designcore.geometry import number
from designcore.ground_features import apply_features, build_features, clip
from designcore.model import Section
from designcore.project import parse_json, parse_project
from designcore.quantity import calculate
from designcore.revisions import resolve
from designcore.road import build_profile, make_template
from designcore import road_detail
from designcore.road_edges import build_edges
from designcore.road_items import build_items

from . import __version__, design_alignment, ground_quality, terrain_span
from .design_section import edited_spec, index_edits
from .section_lines import attach_lines
from .ground_levels import apply_level, entered_profile, index_levels
from .design_task import _digest, _file, _inputs, _publish, _render, _save, _verify_inputs
from .report import sha256, write_csv


def _fields(spec, required, optional=""):
    keys = set(required.split())
    if not isinstance(spec, dict) or not keys <= spec.keys() <= keys | set(optional.split()):
        raise ValueError(f"도로 입력 항목을 확인하세요. 필수 [{required}] 선택 [{optional}]")


def _label(text, field):
    if (not isinstance(text, str) or not text.isprintable() or not text.strip() or
            text.strip() != text or len(text) > 128 or text[0] in "=+-@"):
        raise ValueError(f"{field}에 앞뒤 공백과 수식 기호가 없는 1~128자 이름을 입력하세요")
    return text


def _positive(value, name):
    if number(value, name) <= 0:
        raise ValueError(f"{name}에는 양수가 필요합니다")
    return float(value)


def _source(base, spec, tracked):
    if not isinstance(spec, dict) or not isinstance(spec.get("path"), str) or not spec["path"].strip():
        raise ValueError("평면선형과 지형의 입력 파일 path를 확인하세요")
    path = _file(base / spec["path"])
    digest = sha256(path)
    if digest != spec.get("sha256", digest) or digest != tracked.setdefault(path, digest):
        raise ValueError(f"입력 파일의 SHA-256이 다릅니다. {path.name}")
    return path, digest


def _alignment(path, spec):
    if path.suffix.lower() == ".dxf":
        from .design_dxf import load_alignment

        _fields(spec, "path layer start_sta_m station_interval_m", "reverse sha256")
        line = load_alignment(path, _label(spec["layer"], "중심선 레이어"),
                              spec["start_sta_m"], spec.get("reverse", False))
        return line, _positive(spec["station_interval_m"], "측점 간격")
    _fields(spec, "path", "sha256")
    data = design_alignment._project(path.read_bytes())
    return build_road_alignment(data["ips"], data["start_sta_m"]), data["station_interval_m"]


def _terrain(path, spec, project=None):
    if spec.get("kind") == "tin_link":
        from .terrain_link import read
        from .design_terrain import Terrain
        return Terrain(read(path, spec, project)[1])
    if spec.get("kind") == "lines":
        from .design_lines import LineTerrain

        _fields(spec, "kind path layer max_gap_m", "sha256")
        return LineTerrain(path, _label(spec["layer"], "지형선 레이어"), spec["max_gap_m"])
    if spec.get("kind") != "tin":
        raise ValueError("terrain.kind에 tin_link, tin 또는 lines를 지정하세요")
    import numpy as np
    from . import tin
    from .design_terrain import Terrain

    _fields(spec, "kind path max_edge_m max_slope_deg", "breaklines sha256")
    edge = _positive(spec["max_edge_m"], "최대 변 길이")
    slope = _positive(spec["max_slope_deg"], "최대 경사각")
    if slope >= 90:
        raise ValueError("최대 경사각은 90도보다 작아야 합니다")
    nodes = tin._csv(path, tin.MAX_NODES, None)
    points = np.array(list(nodes.values()), dtype=float)
    tin._validate_mesh_points(None, points)
    constraints = tin._index_lines(spec.get("breaklines", []), nodes)
    return Terrain(tin.triangulate(points, constraints, edge, slope))


def _locations(data, line, interval):
    """지정한 측점은 그대로 쓰고 자동 방식에서만 정규점과 설계 경계를 보탠다."""
    if "axis_stations_m" in data and "stations" not in data:
        raise ValueError("axis_stations_m은 명시한 stations와 함께 사용하세요")
    if "stations" in data:
        if "additional_stations_m" in data:
            raise ValueError("고정 측점 목록과 추가 지반 측점을 함께 지정할 수 없습니다.")
        raw = data["stations"]
        if not isinstance(raw, list) or len(raw) < 2:
            raise ValueError("stations에 증가하는 측점 두 곳 이상이 필요합니다")
        marks = {}
        previous = None
        for value in raw:
            s = float(number(value, "측점"))
            if s < 0 or previous is not None and s <= previous:
                raise ValueError("stations의 측점은 중복 없이 오름차순으로 지정하세요")
            marks[s] = "지정"
            previous = s
        if "axis_stations_m" in data:
            actual = data["axis_stations_m"]
            if not isinstance(actual, list) or len(actual) != len(raw):
                raise ValueError("평면 측선 위치 axis_stations_m은 stations와 개수가 같아야 합니다")
            last = None
            for value in actual:
                x = float(number(value, "평면 측선 위치"))
                if last is not None and x <= last:
                    raise ValueError("평면 측선 위치도 중복 없이 오름차순으로 입력하세요")
                last = x
        return marks

    marks = {p["station_m"]: p["kind"] for p in design_alignment._stations(line, interval)}
    for row in data["profile"]:
        s = number(row["station_m"], "종단 측점")
        h = number(row.get("curve_length_m", 0), "종곡선장") / 2
        for at in (s-h, s, s+h):
            if line.start_sta_m <= float(at) <= line.end_sta_m:
                marks.setdefault(float(at), "종단")
    extra = data.get("additional_stations_m", [])
    if not isinstance(extra, list) or len(extra) > design_alignment._LIMIT:
        raise ValueError("추가 지반 측점 목록을 확인하세요.")
    previous = line.start_sta_m
    for value in extra:
        s = float(number(value, "추가 지반 측점"))
        if not previous < s < line.end_sta_m:
            raise ValueError("추가 지반 측점은 시종점 사이에 중복 없이 오름차순으로 지정하세요.")
        marks.setdefault(s, "추가")
        previous = s
    return marks


def _schedule(data, line, interval, templates, features):
    def key(v):
        if not isinstance(v, str) or v not in templates:
            raise ValueError(f"정의되지 않은 표준횡단입니다. {v}")
        return v

    current = key(data["template"])
    marks = _locations(data, line, interval)
    assignments = {}
    first, last = min(marks), max(marks)
    for field in ("changes", "overrides"):
        items = data.get(field, [])
        if not isinstance(items, list):
            raise ValueError(f"{field}는 측점별 표준횡단 목록이어야 합니다")
        for row in items:
            _fields(row, "station_m template")
            s = float(number(row["station_m"], field))
            if s in assignments or not first <= s <= last:
                raise ValueError("표준횡단 지정 측점이 중복되거나 구간 밖입니다")
            if s in (first, last) and field == "changes":
                raise ValueError("직전과 직후가 모두 있는 내부 측점에서만 표준횡단을 변경하세요")
            if "stations" in data and s not in marks:
                raise ValueError("표준횡단 지정 측점이 stations 목록에 없습니다")
            assignments[s] = field, key(row["template"])
            marks.setdefault(s, "단면")
    for feature in features:
        for station in feature.stations:
            s = float(station)
            if not first <= s <= last or "stations" in data and s not in marks:
                raise ValueError(f"{feature.source_id} 보완 측점이 입력 측점 범위 또는 목록에 없습니다")
            if feature.face != "both" and assignments.get(s, (None,))[0] != "changes":
                raise ValueError("직전 또는 직후 보완에는 같은 위치의 changes 항목이 필요합니다")
            marks.setdefault(s, "지반 경계")
    if len(marks) + len(data.get("changes", [])) > design_alignment._LIMIT:
        raise ValueError("생성할 단면이 10만 개를 초과합니다")
    # 평면에서 측선을 놓을 위치만 바꾼다. 계획고와 수량 거리는 표기 측점을 유지한다.
    axis = dict(zip(data.get("stations", []), data.get("axis_stations_m", [])))
    for s in sorted(marks):
        action, selected = assignments.get(s, (None, current))
        if action == "changes":
            yield s, axis.get(s, s), marks[s], "before", current
            current = selected
            yield s, axis.get(s, s), marks[s], "after", current
        else:
            yield s, axis.get(s, s), marks[s], "single", selected


def _pairs(points):
    return [[p.offset_m, p.elevation_m] for p in points]


def _observe(terrain, position, edges, base, *, survey_half=None):
    """사면 탐색 폭 밖이 결측이어도 고정 토공선에서 이어지는 지형은 사용한다."""
    outer = edges.bounds(base)
    if survey_half is not None:
        if max(edges.bounds(base, with_slopes=False)) > survey_half:
            raise ValueError("조사 반폭이 토공선 본체 폭보다 좁습니다")
        outer = tuple(min(v, survey_half) for v in outer)
    ground = terrain.section(position, *outer)
    if ground or not (edges.left.slope or edges.right.slope):
        return ground
    # 본체나 구조물 구간이 미피복이면 거기서 멈춘다. 좌우를 독립적으로 넓힌다.
    widths = list(edges.bounds(base, with_slopes=False))
    ground = terrain.section(position, *widths)
    if not ground:
        return ()
    for i, limit in enumerate(outer):
        low, high = widths[i], limit
        for attempt in range(32):
            if high <= low:
                break
            at = high if attempt == 0 else (low+high)/2
            if at == low:
                break
            widths[i] = at
            trial = terrain.section(position, *widths)
            if trial:
                ground, low = trial, at
            else:
                high = at
        widths[i] = low
    return ground


def _template(raw):
    if not isinstance(raw, dict):
        raise ValueError("표준횡단 설정을 확인하세요")
    spec = dict(raw)
    edges = build_edges(spec.pop("edges", {}))
    return make_template(spec), edges


def _generate(data, line, interval, terrain, boundary, items, *, section_cache=None):
    profile = build_profile(data["profile"])
    features = build_features(data.get("ground_features", []))
    roles = {f.source_id: f.role for f in features}
    if not isinstance(data["templates"], dict):
        raise ValueError("templates에 이름별 표준횡단을 입력하세요")
    templates = {_label(k, "표준횡단 이름"): _template(v) for k, v in data["templates"].items()}
    detail = road_detail.read_detail(data["cross_detail"]) if "cross_detail" in data else None
    sections, rows = [], []
    individual = index_edits(data)
    levels = index_levels(data)
    removals = {}
    if "removal_by_station" in data:
        from designcore.widen import bands
        if not isinstance(data["removal_by_station"], list):
            raise ValueError("단면별 철거 목록을 확인하세요")
        for item in data["removal_by_station"]:
            _fields(item, "station_m face ranges depth_m position")
            slot = float(number(item["station_m"], "철거 측점")), item["face"]
            ranges = bands(item["ranges"])
            if ranges is None or slot in removals or slot[1] not in ("single", "before", "after"):
                raise ValueError("철거 구간과 전후 측점 중복을 확인하세요")
            removals[slot] = (ranges, _positive(item["depth_m"], "철거 깊이"), item["position"])
    if data["terrain"].get("stage") == "post_demo" and (
            removals or any("removal" in v for v in data["templates"].values())):
        raise ValueError("철거 후 측량한 지형에 철거 두께를 다시 적용할 수 없습니다")
    schedule = _schedule(data, line, interval, templates, features)
    for s, axis_m, kind, face, key in schedule:
        template, edges = templates[key]
        change = individual.pop((s, face), None)
        if change:
            template, edges = _template(edited_spec(data, change, key))
        position = line.at(axis_m)
        fh = profile.at(s)
        observed = None
        if boundary is not None and data["pavement_boundary"].get("purpose") == "existing_observed":
            observed = boundary.widths(position)
        elif boundary is not None:
            left, right = boundary.widths(position)
            template = replace(template, left=replace(template.left, width_m=left),
                               right=replace(template.right, width_m=right))
        removal = None
        if "removal_by_station" in data:
            record = removals.pop((s, face), None)
            if not record or record[2] != [position.e_m, position.n_m, position.right_e, position.right_n]:
                raise ValueError("철거 승인 측선이 변경됐습니다. 현황도에서 범위를 다시 확인하세요")
            removal = record[:2]
        # 확장 대안의 같은 지형, 측선과 표준단면만 재사용한다. 구간량은 항상 다시 계산한다.
        level = levels.pop((s, face), None)
        cacheable = section_cache is not None and not features and not level and not detail
        if cacheable:
            key_cache = (terrain, position, template, edges, items, fh,
                         (tuple(removal[0]), removal[1]) if removal else None)
        if cacheable and key_cache in section_cache:
            original, ground, applied, stripped, design = section_cache[key_cache]
        else:
            if detail:
                surface, base, edges, info = road_detail.section(
                    detail, s, template, edges, fh, change["values"] if change else {})
            else:
                base = template.design(fh)
            original = _observe(terrain, position, edges, base)
            ground, applied = apply_features(original, features, s, face)
            if level:
                if applied:
                    raise ValueError(f"{s:g} m 보완 지반과 직접 입력 지반고가 겹칩니다")
                ground = apply_level(ground, position, level)
            terrain_line = items.strip(template, ground, bands=removal)
            if detail and detail.auto_gutter:
                edges = road_detail.select_gutters(edges, terrain_line, surface, base, info)
            stripped, design = edges.extend(base, terrain_line)
            if detail:
                full_ground = ground
                if not stripped:
                    raise ValueError(f"{s:g} m 측구 밖 사면 교점이 없습니다. 지형과 탐색 폭을 확인하세요.")
                stripped, design = road_detail.finish(detail, edges, terrain_line, design, info)
            if stripped:
                ground = clip(ground, design[0].offset_m, design[-1].offset_m)
            if cacheable and len(section_cache) < 10000:
                section_cache[key_cache] = original, ground, applied, stripped, design
        station = str(s).removesuffix(".0")
        section = Section(data["alignment_id"], "S"+station, s, face, "STA "+station, stripped, design)
        sections.append(section)
        row = {
            **asdict(position), "axis_station_m": position.station_m, "station_m": s,
            "station_id": section.station_id, "station_label": section.station_label,
            "kind": kind, "template": key, "face": face, "design_z_m": fh,
            "left_width_m": template.left.width_m, "right_width_m": template.right.width_m,
            "ground_z_m": next((p.elevation_m for p in ground if p.offset_m == 0), None),
            "ground": _pairs(ground), "stripped": _pairs(stripped),
            "surface": _pairs(surface if detail else template.surface(fh)), "design": _pairs(design),
            "feature_ids": list(applied),
            "ground_source": ", ".join(roles[k] for k in applied) or "terrain",
        }
        if detail:
            row["cross_detail"] = info
            row["full_ground"] = _pairs(full_ground)
        if level:
            row.update(ground_source="manual_" + level["scope"], feature_ids=["ground_level"],
                       original_ground=_pairs(original), ground_level=level)
            if level.get("sides"):
                row["entered_ground"] = entered_profile(row)
        if observed:
            row["observed_left_m"], row["observed_right_m"] = observed
        if change:
            row["section_edit"] = change["values"]
            if "planning" in change:
                row["planning"] = change["planning"]
        if applied:
            row["original_ground"] = _pairs(original)
        if "work_items" in data:
            row["work_items"] = items.areas(template, ground, design, stripped=stripped, bands=removal)
        rows.append(row)
    if levels:
        raise ValueError("직접 입력 지반고의 측점 또는 전후 구분이 달라졌습니다")
    if removals:
        raise ValueError("철거 범위가 연결되지 않은 측점이 있습니다")
    if individual:
        station, face = next(iter(individual))
        raise ValueError(f"개별 편집한 {station} m ({face}) 단면이 없습니다. 측점과 전후 구분을 확인하세요")
    attach_lines(data, rows)
    terrain_span.road_spans(terrain, rows, line)
    ground_quality.annotate(terrain, rows)
    return sections, rows


def _fieldbook(sections):
    for s in sections:
        for role, points in (("ground", s.ground), ("design", s.design)):
            for i, p in enumerate(points, 1):
                yield dict(alignment_id=s.alignment_id, station_id=s.station_id, station_m=s.station_m,
                           face=s.face, station_label=s.station_label, line_role=role, point_seq=i,
                           offset_m=p.offset_m, elevation_m=p.elevation_m)


def _ground_log(rows):
    for row in rows:
        if not row["feature_ids"]:
            continue
        for stage, key in (("관측 범위", "original_ground"), ("횡단 입력 범위", "entered_ground"),
                           ("보완 후 계산 범위", "ground")):
            if key not in row:
                continue
            for i, (x, z) in enumerate(row[key], 1):
                yield dict(station_m=row["station_m"], face=row["face"], stage=stage,
                           source_ids=" / ".join(row["feature_ids"]), roles=row["ground_source"],
                           point_seq=i, offset_m=x, elevation_m=z)


def _design(data):
    source = dict(source_id="ROAD", role="fieldbook", path="fieldbook.csv", encoding="utf-8-sig",
                  length_unit="m", positive_offset="right", vertical_datum=data["vertical_datum"],
                  horizontal_crs=data["horizontal_crs"])
    spec = {k: data[k] for k in ("name", "revision", "standards", "quantity_policy",
                                 "geometry_checks", "change_note", "scenario_role", "base_revision") if k in data}
    spec.update(schema_version="designcore/2", mode="road", sources=[source])
    return parse_project(json.dumps(spec, ensure_ascii=False))


def _output(folder, sections, rows, project, warning=""):
    if all(s.ground for s in sections) and not any(map(terrain_span.blocked, rows)):
        # 이후 design-run에서 같은 계산을 재현할 수 있도록 저장한 야장을 다시 읽어 계산한다.
        write_csv(folder / "fieldbook.csv", COLUMNS, _fieldbook(sections))
        project["sources"][0]["sha256"] = sha256(folder / "fieldbook.csv")
        path = folder / "design.json"
        _save(path, project)
        original, parsed, tracked = _inputs(path)
        result = _render(folder, resolve(original), parsed, original, tracked[path], terrain_notice=warning,
                         ground_notes=[row.get("ground_note", "") for row in rows])
        calculated = result["rows"]
        totals = result["summaries"]
    else:
        # 빠진 측점을 생략하면 결측 양쪽이 한 구간으로 연결된다. 재계산용 야장도 발행하지 않는다.
        calculated = [asdict(row) for row in calculate(sections, "existing_only").rows]
        totals = []
    _assign_quantities(rows, calculated)
    if not totals and any(r["cut_m3"] is not None and r["length_m"] for r in rows):
        from .partial_quantity import write
        write(folder / "earthwork_partial.xlsx", project, rows, warning)
    return totals


def _assign_quantities(rows, calculated):
    for row, item in zip(rows, calculated, strict=True):
        row.update({k: item[k] for k in ("length_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3", "issue")})
        if terrain_span.blocked(row):
            row.update(cut_m3=None, fill_m3=None)
        if not row["ground"]:
            row["issue"] = "지반 미산정 - 단면 폭, 지형 범위와 허용 간격을 확인하세요"
        elif not row["stripped"]:
            row["issue"] = "사면 미교차 - 지형 범위와 절성토 경사비, 탐색 폭을 확인하세요"


def _validate(data):
    _fields(data, "schema_version name revision alignment_id length_unit horizontal_crs vertical_datum "
            "alignment terrain profile templates template",
            "stations axis_stations_m additional_stations_m overrides changes standards quantity_policy geometry_checks "
            "change_note scenario_role base_revision ground_features pavement_boundary work_items reference "
            "geometry_reviews section_edits removal_by_station ground_levels section_lines cross_detail")
    if data["schema_version"] != "KPG-road/1" or data["length_unit"] != "m":
        raise ValueError("도로 입력에는 KPG-road/1 규격과 길이 단위 m를 사용하세요")
    _label(data["alignment_id"], "노선명")
    return _design(data)


def _read_sources(path, data, inputs):
    alignment_path, ah = _source(path.parent, data["alignment"], inputs)
    terrain_path, th = _source(path.parent, data["terrain"], inputs)
    line, interval = _alignment(alignment_path, data["alignment"])
    terrain = _terrain(terrain_path, data["terrain"], data)

    hashes = {"road": inputs[path], "alignment": ah, "terrain": th}
    boundary = reference = None
    if "pavement_boundary" in data:
        from .design_width import WidthBoundary

        spec = data["pavement_boundary"]
        _fields(spec, "path layer max_width_m", "sha256 purpose")
        if spec.get("purpose", "planned_target") not in ("planned_target", "existing_observed"):
            raise ValueError("포장 경계 용도는 planned_target 또는 existing_observed로 지정하세요")
        source, hashes["pavement_boundary"] = _source(path.parent, spec, inputs)
        boundary = WidthBoundary(source, _label(spec["layer"], "포장 경계"), spec["max_width_m"])
    if "reference" in data:
        _fields(data["reference"], "path", "sha256")
        reference, hashes["reference"] = _source(path.parent, data["reference"], inputs)
        if reference in (path, terrain_path, alignment_path):
            raise ValueError("대조 야장은 계산 자료와 별도 파일로 지정하세요")
    return line, interval, terrain, boundary, reference, hashes


def run(project_path, output):
    from . import design_checks
    from .design_road_drawing import draw

    path = _file(Path(project_path))
    raw = path.read_bytes()
    inputs = {path: _digest(raw)}
    data = parse_json(raw.decode("utf-8-sig"))
    if isinstance(data, dict) and data.get("schema_version") == "KPG-road-mass/1":
        from .road_mass import run as run_mass
        return run_mass(path, data, output, inputs)
    project = _validate(data)
    line, interval, terrain, boundary, reference, hashes = _read_sources(path, data, inputs)
    items = build_items(data.get("work_items", {}))

    def build(folder):
        sections, rows = _generate(data, line, interval, terrain, boundary, items)
        reviews = design_checks.review_rows(data, line, rows)
        # 야장만으로 검산할 때도 보류된 과거 수치가 유효 판정으로 재등장하지 않게 한다.
        if "geometry_checks" in project:
            project["geometry_checks"] = [r["manual"] for r in reviews
                                          if r["manual"] and not r["stale"] and not r["problem"]]
        if reviews or data.get("geometry_reviews"):
            design_checks.report(folder, reviews, data.get("geometry_reviews", []))
        from .terrain_link import describe, notice
        review = ground_quality.review(describe(terrain), rows)
        warning = notice(review)
        totals = _output(folder, sections, rows, project, warning)
        record = {
            "format": "KPG-road-result/1", "kpg_version": __version__,
            "input": data, "source_sha256": hashes,
            "sections": rows, "reviews": reviews, "summaries": totals, "quantity_complete": bool(totals),
        }
        record["terrain_review"] = review
        terrain_span.write(folder, record, rows)
        if not totals:
            from .partial_quantity import summary
            record["partial"] = summary(rows)
        if boundary and "purpose" not in data["pavement_boundary"]:
            record["boundary_migration"] = {"from": "KPG-road/1", "purpose": "planned_target",
                                             "original_sha256": hashes["road"]}
        if any(r["feature_ids"] for r in rows):
            write_csv(folder / "ground_changes.csv",
                      ("station_m", "face", "stage", "source_ids", "roles",
                       "point_seq", "offset_m", "elevation_m"), _ground_log(rows))
        if data.get("ground_levels"):
            record["review_notice"] = "직접 입력한 지반고가 있습니다. 원지형과 대조하고 독립 검증에서 제외하세요."
        elif any(f["role"] in ("drawing", "trial") for f in data.get("ground_features", [])):
            record["review_notice"] = "도면 또는 시험 표고를 반영한 조건부 계산입니다. 독립 검증에서 제외하세요."
        if "work_items" in data:
            from .design_item_table import write_items

            record["work_item_notes"] = list(items.review_notes)
            record["work_item_totals"] = write_items(folder, rows, tuple(filter(None, (warning, *items.review_notes, *ground_quality.lines(rows))))) if totals else None
        if reference is not None:
            from .design_overlay import draw_comparison

            draw_comparison(folder, reference, data["alignment_id"], rows)
        fields = [k for k, v in rows[0].items() if not isinstance(v, (list, dict))]
        write_csv(folder / "profile.csv", fields, rows)
        draw(folder, rows, warning)
        _save(folder / "road.json", record)
        _verify_inputs(inputs)
        return record

    return _publish(output, "design-road", build)


def _print_ground(rows):
    """보간하거나 거친 지면을 쓴 단면을 모두 알린다."""
    if text := ground_quality.summary(rows):
        print(text + ". 원본 점군과 대조하세요.")
        for line in ground_quality.lines(rows):
            print("  " + line)
    return bool(text)


def command(args):
    folder, record = run(args.project, args.output)
    print(f"도로 단면 {len(record['sections'])}개 / 종단표, DXF와 검토 그림  {folder}")
    if record["format"] == "KPG-road-mass-result/1":
        t, = record["summaries"]
        print(record["review_notice"])
        print(f"공종별 시산  절토 {t['cut_m3']:.6f} m3 / 성토 {t['fill_m3']:.6f} m3")
        print(f"순토량(환산계수 미적용) {t['net_m3']:.6f} m3 / 철거 별도 {t['waste_m3']:.6f} m3")
        print(f"공종별 토적표  {folder / 'earthwork.xlsx'}")
        if record["issues"]:
            print(f"검토 사항 {len(record['issues'])}건. 확정 보류")
            return 3
        return 0
    print(record["terrain_review"].get("status", "DXF 지형선"))
    if record.get("review_notice"):
        print(record["review_notice"])
    if not record["quantity_complete"]:
        print("지형 부족 또는 사면 미교차 단면이 있습니다. profile.csv를 확인하세요. 전체 토적표는 만들지 않았습니다.")
        part = record["partial"]
        print(f"부분 산정  {part['covered_m']:.3f} m / 전체 {part['length_m']:.3f} m. 전체 수량이 아닙니다.")
        for gap in part["gaps"]:
            print(f"  빠진 구간  {gap['start_label']} ~ {gap['end_label']}  {gap['length_m']:.3f} m  {gap['reason']}")
        if (folder / "earthwork_partial.xlsx").exists():
            print(f"부분 토적표  {folder / 'earthwork_partial.xlsx'}")
        _print_ground(record["sections"])
        return 3
    total, = record["summaries"]
    print(f"도로 절토 {total['cut_m3']:.3f} m3, 성토 {total['fill_m3']:.3f} m3")
    print(f"토적표(임시 양식)  {folder / 'earthwork.xlsx'}")
    if record.get("work_item_totals"):
        print(f"공종별 수량표(임시 양식)  {folder / 'work_items.xlsx'}")
    if "reference" in record["input"]:
        print(f"기준 횡단 대조  {folder / 'overlay.csv'}")
    print("입력한 토공선 범위의 수량입니다. 적용 기준과 공종 범위를 별도로 확인하세요.")
    return 3 if _print_ground(record["sections"]) else 0
