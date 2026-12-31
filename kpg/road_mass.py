"""도로 종횡단 및 토공량의 공종별 계산. GUI와 design-road가 같은 계산을 호출한다."""
from dataclasses import asdict
from itertools import pairwise
from math import ceil
from pathlib import Path
from types import SimpleNamespace
import shutil

import numpy as np
import shapely

from designcore.alignment import build_road_alignment
from designcore.geometry import number
from designcore.road import build_profile
from designcore.road_materials import calculate_section, planned_shape
from designcore.road_mass import ledger
from designcore.road_slopes import fields, height, positive
from . import __version__, design_road, ground_quality, terrain_link
from .design_task import _publish, _save, _verify_inputs
from .design_terrain import Terrain
from .ground_levels import apply_level, index_levels
from .section_lines import attach_lines
from .report import write_csv

SCHEMA = "KPG-road-mass/1"


def _mesh(path):
    """기존 삼각망 정점과 면의 연결을 보존한다. 점만 읽어 빈 곳을 메우지 않는다."""
    data = design_road.parse_json(path.read_text(encoding="utf-8-sig"))
    fields(data, "xyz triangles")
    xyz, triangles = np.asarray(data["xyz"]), np.asarray(data["triangles"])
    if (xyz.ndim != 2 or xyz.shape[1] != 3 or not 3 <= len(xyz) <= 50000
            or xyz.dtype.kind not in "iuf" or not np.isfinite(xyz).all()
            or triangles.ndim != 2 or triangles.shape[1] != 3 or not 1 <= len(triangles) <= 100000
            or triangles.dtype.kind not in "iu" or triangles.min() < 0 or triangles.max() >= len(xyz)):
        raise ValueError("삼각망 절점·면 형식 또는 정점 번호 확인")
    xy = xyz[:, :2].astype(float)
    faces = shapely.polygons(xy[triangles])
    if len(np.unique(xy, axis=0)) < len(xy) or not shapely.is_valid(faces).all():
        raise ValueError("중복 절점 또는 삼각망 퇴화면")
    if hasattr(shapely, "coverage_is_valid"):
        valid = shapely.coverage_is_valid(faces)
    else:
        valid = abs(shapely.union_all(faces).area-shapely.area(faces).sum()) < 1e-7
    if not valid:
        raise ValueError("삼각망의 면 중첩·경계 불일치 확인")
    mesh = SimpleNamespace(xyz=xyz.astype(float), triangles=triangles,
                           accepted=np.ones(len(triangles), dtype=bool), link=None)
    return Terrain(mesh)


def _schedule(data, line, interval):
    if "stations" in data:
        stations = data["stations"]
    else:
        marks = design_road._locations(data, line, interval)
        for c in line.curves:
            if hasattr(c, "ts_m"):
                marks.update({c.ts_m: "완화 시작", c.st_m: "완화 끝"})
        stations = [dict(station_m=s) for s in sorted(marks)]
    if not isinstance(stations, list) or not 2 <= len(stations) <= 10000:
        raise ValueError("측점은 2~10,000행으로 입력하세요")
    edits = data.get("edits", [])
    if not isinstance(edits, list):
        raise ValueError("측점 보정 목록 확인")
    mapping = {}
    for entry in edits:
        fields(entry, "station_m face", "manual_m2 template note")
        key = (float(number(entry["station_m"], "보정 측점")), entry["face"])
        if entry["face"] not in ("single", "before", "after"):
            raise ValueError("보정 대상 전후 구분 확인")
        if key in mapping:
            raise ValueError("같은 단면의 보정이 중복됩니다")
        mapping[key] = entry
    result = []
    for station in stations:
        fields(station, "station_m", "face template rock_lines step removal deduction earthwork_limit hold_soil")
        if type(station.get("hold_soil", False)) is not bool:
            raise ValueError("경계 변경 시 토사 파일값 유지 여부를 확인하세요.")
        x = float(number(station["station_m"], "측점"))
        face = station.get("face", "single")
        if face not in ("single", "before", "after"):
            raise ValueError("직전·직후 표시 확인")
        item = dict(station, station_m=x, face=face)
        # 40과 40.0을 같은 측점 ID로 보존한다. 보정 JSON의 표기 방식은 키를 바꾸지 않는다.
        item.update(mapping.pop((x, face), {}), station_m=x)
        item.setdefault("template", data["template"])
        if not isinstance(item["template"], str) or item["template"] not in data["templates"]:
            raise ValueError(f"{x:g} m 표준횡단이 없습니다")
        if "note" in item:
            design_road._label(item["note"], "변경 사유")
        result.append(item)
    if mapping:
        raise ValueError("보정 대상 측점의 위치와 전후 구분을 확인하세요")
    if result[0]["face"] != "single" or result[-1]["face"] != "single":
        raise ValueError("시종점은 단일 단면으로 지정하세요")
    for a, b in pairwise(result):
        same = a["station_m"] == b["station_m"]
        if (a["station_m"] > b["station_m"] or same != (a["face"] == "before")
                or same != (b["face"] == "after")):
            raise ValueError("측점 순서 또는 직전·직후 쌍이 잘못됐습니다")
    return result


def _sources(data, base, tracked):
    def source(spec):
        return design_road._source(base, spec, tracked)[0]
    spec = data["alignment"]
    if isinstance(spec, dict) and "ips" in spec:
        fields(spec, "ips start_sta_m station_interval_m")
        line = build_road_alignment(spec["ips"], spec["start_sta_m"])
        interval = positive(spec["station_interval_m"], "측점 간격")
    else:
        p = source(spec)
        if p.suffix.lower() == ".dxf":
            line, interval = design_road._alignment(p, spec)
        else:
            fields(spec, "path", "sha256")
            external = design_road.design_alignment._project(p.read_bytes())
            line = build_road_alignment(external["ips"], external["start_sta_m"])
            interval = external["station_interval_m"]
    spec = data["terrain"]
    path = source(spec)
    if spec.get("kind") == "mesh":
        fields(spec, "kind path", "sha256")
        terrain = _mesh(path)
    else:
        if spec.get("stage", data["ground_state"]) != data["ground_state"]:
            raise ValueError("지형 기록과 입력한 철거 전후 구분이 다릅니다")
        terrain = design_road._terrain(path, spec, data)
    return line, interval, terrain


def _span_check(terrain, line, rows):
    """인접 측선 사이의 결측을 확인한다. 완화곡선은 측점 사이를 추가로 잘라 본다."""
    mesh = getattr(terrain, "mesh", None)
    if mesh is None:
        return
    accepted = terrain_link.original_only(mesh)
    footprint = shapely.coverage_union_all(shapely.polygons(mesh.xyz[mesh.triangles[accepted], :2]))
    if not footprint.is_valid:
        raise ValueError("삼각망 유효 영역의 연결을 확인하세요")
    shapely.prepare(footprint)
    for a, b in pairwise(rows):
        start, stop = a["axis_station_m"], b["axis_station_m"]
        if start == stop:
            continue
        edges = [[], []]
        count = max(1, ceil((stop-start)/.5))
        if count > 200000:
            raise ValueError("단면 간격이 너무 큽니다")
        for j in range(count+1):
            t = j/count
            pos = line.at(start+(stop-start)*t if j < count else stop)
            for edge, index in zip(edges, (0, -1)):
                x = a["design"][index][0]*(1-t)+b["design"][index][0]*t
                edge.append((pos.e_m+x*pos.right_e, pos.n_m+x*pos.right_n))
        strip = shapely.Polygon(edges[0]+edges[1][::-1])
        if not strip.is_valid:
            raise ValueError(f"{stop:g} m 앞 구간의 토공선 경계가 교차합니다")
        if not footprint.covers(strip) and strip.difference(footprint).area > 1e-8:
            raise ValueError(f"{start:g}~{stop:g} m 측선 사이 지형 결측. 지형을 보완하세요")


def _compute(data, base, tracked):
    fields(data, "schema_version name alignment_id horizontal_crs vertical_datum length_unit "
           "alignment terrain ground_state profile templates template policy survey_half_m",
           "stations edits ground_levels section_lines")
    if data["schema_version"] != SCHEMA or data["length_unit"] != "m":
        raise ValueError("공종별 도로 입력 판본과 m 단위 확인")
    for k in ("alignment_id", "name", "horizontal_crs", "vertical_datum", "template"):
        design_road._label(data[k], k)
    if not isinstance(data["templates"], dict) or data["template"] not in data["templates"]:
        raise ValueError("기본 표준횡단을 선택하세요")
    for k in data["templates"]:
        design_road._label(k, "표준횡단")
    width = positive(data["survey_half_m"], "측선 조사 반폭")
    line, interval, terrain = _sources(data, base, tracked)
    vertical = build_profile(data["profile"])
    schedule = _schedule(data, line, interval)
    levels = index_levels(data)
    rows = []
    for i, item in enumerate(schedule):
        s = item["station_m"]
        try:
            axis = s
            # 소수 넷째 자리로 저장한 종점 너머로 지형을 연장하지 않는다.
            if i == len(schedule)-1 and 0 < s-line.end_sta_m <= .00005:
                axis = line.end_sta_m
            pos = line.at(axis)
            fh = vertical.at(s)
            spec = data["templates"][item["template"]]
            shape = planned_shape(spec, fh) if isinstance(spec, dict) and "plan_edges" in spec else None
            points = (design_road._observe(terrain, pos, shape[1], shape[0], survey_half=width)
                      if shape else terrain.section(pos, width, width))
            level = levels.pop((s, item["face"]), None)
            points = apply_level(points, pos, level)
            g = [(p.offset_m, p.elevation_m) for p in points]
            if not g:
                raise ValueError(f"지형 결측. 좌우 {width:g} m 지형선을 확인하세요")
            r = calculate_section(g, fh, spec, item, data["ground_state"])
        except (ValueError, ArithmeticError) as exc:
            raise ValueError(f"{s:g} m {item['face']} / {exc}") from exc
        r.update(asdict(pos))
        if item.get("hold_soil"):
            r["hold_soil"] = True
        if level:
            r.update(ground_level=level, ground_source="manual_" + level["scope"])
            r["warnings"].append("직접 입력 지반고 적용 · 원지형 대조 필요")
        r.update(station_id=f"S{s}", station_label=f"STA {s:g}", station_m=s, axis_station_m=axis,
                 face=item["face"], template=item["template"], issue="", ground_z_m=height(g, 0.),
                 design_z_m=fh, manual_m2=item.get("manual_m2", {}), note=item.get("note", ""),
                 deduction=item.get("deduction"))
        rows.append(r)
    if levels:
        raise ValueError("직접 입력 지반고와 일치하지 않는 공종판 측점이 있습니다")
    attach_lines(data, rows)
    _span_check(terrain, line, rows)
    ground_quality.annotate(terrain, rows)
    for r in rows:
        if r.get("ground_note"):
            r["warnings"].append(r["ground_note"])
    totals = ledger(rows, data["policy"], data["alignment_id"])
    review = ({"source": "입력 삼각망", "status": "사용자 제공 · 원본 검증 별도"} if data["terrain"]["kind"] == "mesh"
              else terrain_link.describe(terrain))
    warnings = [f"{r['station_label']} {r['face']} / {msg}" for r in rows for msg in r["warnings"]]
    used = [data["templates"][key] for key in {r["template"] for r in rows}]
    if any("total_m" in t["pavement"] for t in used):
        warnings.append("계획 포장 총두께 사용 · 층별 배분 미확인")
    if any("plan_edges" in t and t["subgrade_m"] == 0 for t in used):
        warnings.append("계획 사본 노상 0 m · 노상 두께 확인 필요")
    review = ground_quality.review(review, rows)
    if terrain_link.notice(review):
        warnings.append(terrain_link.notice(review))
    return line, dict(format="KPG-road-mass-result/1", kpg_version=__version__, sections=rows,
                summaries=[totals], terrain_review=review, curves=[asdict(c) for c in line.curves],
                quantity_complete=not warnings, issues=warnings, standards="미검토",
                review_notice="검토용. " + (warnings[0] if warnings else "설계기준과 공종 조건은 별도 확인"))


def compute(data, base, tracked):
    return _compute(data, base, tracked)[1]


def portable_input(data, base, tracked):
    project = data.copy()
    for key in ("terrain", "alignment"):
        spec = data[key]
        if "path" in spec:
            src, digest = design_road._source(base, spec, tracked)
            project[key] = dict(spec, path=key+src.suffix, sha256=digest)
    return project


def snapshot(data, base, destination, tracked):
    """재계산 가능한 독립 입력 사본. 절대경로나 원본의 상위 폴더를 복제하지 않는다."""
    project = portable_input(data, base, tracked)
    destination.mkdir()
    for key in ("terrain", "alignment"):
        spec = data[key]
        if "path" in spec:
            src, digest = design_road._source(base, spec, tracked)
            name = project[key]["path"]
            shutil.copyfile(src, destination/name)
            _verify_inputs({destination/name: digest})
    _save(destination/"project.json", project)
    return project


def from_history(folder, digest):
    """저장한 도로에서 단면 형상을 바꾸지 않고 새 공종판을 만든다."""
    from .design_history import open_folder
    from .design_document import rows_of
    from .design_task import _digest
    from .road_mass_example import from_road
    from designcore.project import parse_json
    folder = Path(folder).absolute()
    _, _, record, _, _ = open_folder(folder)
    path = folder/"input/road.json"
    raw = path.read_bytes()
    tracked = {folder/"history.json": digest, path: _digest(raw)}
    _verify_inputs(tracked)
    data = from_road(parse_json(raw.decode("utf-8-sig")), path, tracked, keep_edges=True)
    return run(path, data, folder.parent, tracked, original=rows_of(record))[0]


def reopen(folder):
    """독립 사본의 입력과 보관 수량이 일치할 때만 같은 판을 다시 연다."""
    from designcore.project import parse_json
    from designcore.revisions import fingerprint
    from .design_task import _file, _digest
    folder = Path(folder).resolve()
    path = _file(folder/"input/project.json")
    if path.parent != folder/"input":
        raise ValueError("계산판 내부의 입력 폴더를 확인하세요.")
    raw = path.read_bytes()
    tracked = {path: _digest(raw)}
    project = parse_json(raw.decode("utf-8-sig"))
    result = parse_json(_file(folder/"road.json").read_text(encoding="utf-8-sig"))
    if (not isinstance(result, dict) or result.get("format") != "KPG-road-mass-result/1"
            or not isinstance(project, dict) or result.get("input") != project):
        raise ValueError("계산판과 입력 사본을 확인하세요.")
    for key in ("terrain", "alignment"):
        spec = project.get(key)
        if not isinstance(spec, dict):
            raise ValueError("저장한 지형과 노선 정보를 확인하세요.")
        if "path" in spec:
            name = spec["path"]
            if (not isinstance(name, str) or not name or Path(name).name != name
                    or not spec.get("sha256")):
                raise ValueError("입력 폴더 내부의 지문이 있는 노선·지형 사본만 열 수 있습니다.")
    actual = compute(project, path.parent, tracked)
    for name in ("sections", "summaries", "curves", "quantity_complete", "issues"):
        if name not in result or fingerprint(result[name]) != fingerprint(actual[name]):
            raise ValueError("저장한 단면 또는 수량이 입력 사본과 다릅니다. 기존 판을 보존합니다.")
    _verify_inputs(tracked)
    return dict(result, project_sha256=tracked[path])


def verify_sections(original, sections):
    fields = ("station_m", "axis_station_m", "face", "e_m", "n_m", "right_e", "right_n",
              "ground_z_m", "design_z_m")
    shapes = ("ground", "stripped", "surface", "design")
    if len(original) != len(sections) or any(
            any(a[k] != b[k] for k in fields) or any(not np.array_equal(a[k], b[k]) for k in shapes)
            for a, b in zip(original, sections)):
        raise ValueError("원 설계의 측점·지형·계획 조건을 그대로 연결할 수 없습니다.")


def run(path, data, output, tracked, *, original=None):
    from .design_road_drawing import draw
    from .road_mass_book import write
    result = compute(data, path.parent, tracked)
    if original is not None:
        verify_sections(original, result["sections"])

    def build(folder):
        result["input"] = snapshot(data, path.parent, folder/"input", tracked)
        result["project_sha256"] = tracked[path]
        rows = result["sections"]
        names = ("station_id", "station_m", "face", "template", "e_m", "n_m", "ground_z_m",
                 "design_z_m", "cut_m2", "fill_m2", "length_m", "cut_m3", "fill_m3", "waste_m3")
        write_csv(folder/"profile.csv", names, [{k: r[k] for k in names} for r in rows])
        columns = ("station_m", "face", "soil_auto_m2", "soil_input_m2", "soil_adopted_m2", "soil_m3")
        write_csv(folder/"soil.csv", columns, (
            dict(station_m=r["station_m"], face=r["face"], soil_auto_m2=r["auto_m2"]["soil"],
                 soil_input_m2=r["manual_m2"].get("soil", ""),
                 soil_adopted_m2=f'{r["area_m2"]["soil"]:.6f}', soil_m3=r["volume_m3"]["soil"])
            for r in rows))

        def points():
            for r in rows:
                for role in ("ground", "design"):
                    for i, (x, z) in enumerate(r[role], 1):
                        yield dict(alignment_id=data["alignment_id"], station_id=r["station_id"],
                                   station_m=r["station_m"], face=r["face"], station_label=r["station_label"],
                                   line_role=role, point_seq=i, offset_m=x, elevation_m=z)
        write_csv(folder/"fieldbook.csv", design_road.COLUMNS, points())
        draw(folder, rows, result["review_notice"])
        write(folder/"earthwork.xlsx", result)
        _save(folder/"road.json", result)
        _verify_inputs(tracked)
        return result

    return _publish(output, "design-road", build)
