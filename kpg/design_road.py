"""명시한 지형과 평면선형으로 계산용 야장과 종횡단 도면을 함께 만든다."""
from dataclasses import asdict
import json
from pathlib import Path

from designcore.alignment import build_alignment
from designcore.fieldbook import COLUMNS
from designcore.geometry import number
from designcore.model import Section
from designcore.project import parse_json, parse_project
from designcore.quantity import calculate
from designcore.revisions import resolve
from designcore.road import build_profile, make_template

from . import __version__, design_alignment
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
    return build_alignment(data["ips"], data["start_sta_m"]), data["station_interval_m"]


def _terrain(path, spec):
    if spec.get("kind") == "lines":
        from .design_lines import LineTerrain

        _fields(spec, "kind path layer max_gap_m", "sha256")
        return LineTerrain(path, _label(spec["layer"], "지형선 레이어"), spec["max_gap_m"])
    if spec.get("kind") != "tin":
        raise ValueError("terrain.kind에 tin 또는 lines를 지정하세요")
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
    return marks


def _schedule(data, line, interval, templates):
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


def _generate(data, line, interval, terrain):
    profile = build_profile(data["profile"])
    if not isinstance(data["templates"], dict):
        raise ValueError("templates에 이름별 표준횡단을 입력하세요")
    templates = {_label(k, "표준횡단 이름"): make_template(v) for k, v in data["templates"].items()}
    sections, rows = [], []
    for s, axis_m, kind, face, key in _schedule(data, line, interval, templates):
        template = templates[key]
        position = line.at(axis_m)
        fh = profile.at(s)
        design = template.design(fh)
        ground = terrain.section(position, -design[0].offset_m, design[-1].offset_m)
        stripped = template.strip(ground)
        station = str(s).removesuffix(".0")
        section = Section(data["alignment_id"], "S"+station, s, face, "STA "+station, stripped, design)
        sections.append(section)
        rows.append({
            **asdict(position), "axis_station_m": position.station_m, "station_m": s,
            "station_id": section.station_id, "station_label": section.station_label,
            "kind": kind, "template": key, "face": face, "design_z_m": fh,
            "ground_z_m": next((p.elevation_m for p in ground if p.offset_m == 0), None),
            "ground": _pairs(ground), "stripped": _pairs(stripped),
            "surface": _pairs(template.surface(fh)), "design": _pairs(design),
        })
    return sections, rows


def _fieldbook(sections):
    for s in sections:
        for role, points in (("ground", s.ground), ("design", s.design)):
            for i, p in enumerate(points, 1):
                yield dict(alignment_id=s.alignment_id, station_id=s.station_id, station_m=s.station_m,
                           face=s.face, station_label=s.station_label, line_role=role, point_seq=i,
                           offset_m=p.offset_m, elevation_m=p.elevation_m)


def _design(data):
    source = dict(source_id="ROAD", role="fieldbook", path="fieldbook.csv", encoding="utf-8-sig",
                  length_unit="m", positive_offset="right", vertical_datum=data["vertical_datum"],
                  horizontal_crs=data["horizontal_crs"])
    spec = {k: data[k] for k in ("name", "revision", "standards", "quantity_policy",
                                 "geometry_checks", "change_note", "scenario_role", "base_revision") if k in data}
    spec.update(schema_version="designcore/2", mode="road", sources=[source])
    return parse_project(json.dumps(spec, ensure_ascii=False))


def _output(folder, sections, rows, project):
    if all(s.ground for s in sections):
        # 이후 design-run에서 같은 계산을 재현할 수 있도록 저장한 야장을 다시 읽어 계산한다.
        write_csv(folder / "fieldbook.csv", COLUMNS, _fieldbook(sections))
        project["sources"][0]["sha256"] = sha256(folder / "fieldbook.csv")
        path = folder / "design.json"
        _save(path, project)
        original, parsed, tracked = _inputs(path)
        result = _render(folder, resolve(original), parsed, original, tracked[path])
        calculated = result["rows"]
        totals = result["summaries"]
    else:
        # 빠진 측점을 생략하면 결측 양쪽이 한 구간으로 연결된다. 재계산용 야장도 발행하지 않는다.
        calculated = [asdict(row) for row in calculate(sections, "existing_only").rows]
        totals = []
    for row, item in zip(rows, calculated, strict=True):
        row.update({k: item[k] for k in ("length_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3", "issue")})
        if not row["ground"]:
            row["issue"] = "지반 미산정 - 단면 폭, 지형 범위와 허용 간격을 확인하세요"
    return totals


def run(project_path, output):
    from .design_road_drawing import draw

    path = _file(Path(project_path))
    raw = path.read_bytes()
    inputs = {path: _digest(raw)}
    data = parse_json(raw.decode("utf-8-sig"))
    _fields(data, "schema_version name revision alignment_id length_unit horizontal_crs vertical_datum "
            "alignment terrain profile templates template",
            "stations axis_stations_m overrides changes standards quantity_policy geometry_checks change_note scenario_role base_revision")
    if data["schema_version"] != "KPG-road/1" or data["length_unit"] != "m":
        raise ValueError("도로 입력에는 KPG-road/1 규격과 길이 단위 m를 사용하세요")
    _label(data["alignment_id"], "노선명")
    project = _design(data)
    alignment_path, ah = _source(path.parent, data["alignment"], inputs)
    terrain_path, th = _source(path.parent, data["terrain"], inputs)
    line, interval = _alignment(alignment_path, data["alignment"])
    terrain = _terrain(terrain_path, data["terrain"])

    def build(folder):
        sections, rows = _generate(data, line, interval, terrain)
        totals = _output(folder, sections, rows, project)
        record = {
            "format": "KPG-road-result/1", "kpg_version": __version__,
            "input": data, "source_sha256": {"road": inputs[path], "alignment": ah, "terrain": th},
            "sections": rows, "summaries": totals, "quantity_complete": bool(totals),
        }
        fields = [k for k in rows[0] if k not in ("ground", "stripped", "surface", "design")]
        write_csv(folder / "profile.csv", fields, rows)
        draw(folder, rows)
        _save(folder / "road.json", record)
        _verify_inputs(inputs)
        return record

    return _publish(output, "design-road", build)


def command(args):
    folder, record = run(args.project, args.output)
    print(f"도로 단면 {len(record['sections'])}개 / 종단표, DXF와 검토 그림  {folder}")
    if not record["quantity_complete"]:
        print("지형이 부족한 단면이 있습니다. profile.csv를 확인하세요. 전체 토적표는 만들지 않았습니다.")
        return 3
    total, = record["summaries"]
    print(f"도로 본체 절토 {total['cut_m3']:.3f} m3, 성토 {total['fill_m3']:.3f} m3")
    print(f"토적표(임시 양식)  {folder / 'earthwork.xlsx'}")
    print("사면과 별도 구조물은 포함하지 않습니다. 적용 기준과 공종 범위를 별도로 확인하세요.")
    return 0
