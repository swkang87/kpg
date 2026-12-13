"""불규칙 표고 측점과 브레이크라인에서 현장 검토용 제약 삼각망을 만든다."""
import csv
from io import StringIO
from math import fsum, sqrt
from pathlib import Path

import numpy as np
from pyproj import CRS
from pyproj.exceptions import CRSError
from scipy.spatial import cKDTree
import shapely

from . import evidence, tin_window
from .config import InputError, decoded, number
from .crs import projected
from .tin_mesh import MAX_SEGMENTS, check, triangulate


MAX_NODES = 50_000
MAX_CHECKS = 20_000
MAX_EDITS = 10_000


def _identifier(label):
    if (not isinstance(label, str) or not label or not label.isprintable() or label != label.strip()
            or len(label) > 80 or label.startswith(("=", "+", "-", "@"))):
        raise InputError("절점명은 공백으로 시작·끝나거나 수식으로 해석되지 않는 1~80자여야 합니다")
    return label


def _xyz(values):
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise InputError("위치를 동쪽·북쪽·표고 순으로 입력하세요")
    en = tuple(float(number(v, "좌표")) for v in values)
    if max(abs(en[0]), abs(en[1])) > 1e8 or abs(en[2]) > 1e6:
        raise InputError("절점의 수평 좌표 또는 표고가 허용 범위를 벗어났습니다")
    return en


def _csv(path, limit, cancel):
    if evidence.regular(path).stat().st_size > 16 * 1024**2:
        raise InputError("측점 CSV는 최대 16 MiB까지 지원합니다")
    stream = StringIO(decoded(path)[0], newline="")
    rows = csv.reader(stream, strict=True)
    nodes = {}
    try:
        header = [h.strip().lower() for h in next(rows, [])]
        if header not in (["id", "e_m", "n_m", "z_m"], ["id", "e", "n", "z"], ["id", "e", "n", "h"]):
            raise InputError(f"{path.name} 머리글은 id,e_m,n_m,z_m 순서여야 합니다")
        for row in rows:
            if not row:
                continue
            if len(nodes) % 1024 == 0:
                check(cancel)
            if len(nodes) >= limit:
                raise InputError(f"{path.name}은 최대 {limit:,}점까지 처리합니다")
            label = _identifier(row[0])
            if label in nodes:
                raise InputError(f"{path.name} {rows.line_num}행에 중복된 점명이 있습니다")
            nodes[label] = _xyz(row[1:])
    except csv.Error as exc:
        raise InputError(f"{path.name}의 CSV 내용을 확인하세요") from exc
    if not nodes:
        raise InputError(f"{path.name}에 측점이 없습니다")
    return nodes


def _sample(grid, stride, area=None):
    window = tin_window.select(grid.width, grid.height, grid.transform, area)

    def indices(start, size):
        last = start + size - 1
        return np.r_[np.arange(start, last, stride), last]

    row = indices(window.top, window.height)
    col = indices(window.left, window.width)
    sample = grid.z[window.slices] if stride == 1 else grid.z[np.ix_(row, col)]
    valid = np.isfinite(sample)
    if valid.sum() > MAX_NODES:
        raise InputError("표본이 5만 점을 넘습니다. 작업 범위를 줄이거나 격자 표본 간격을 확인하세요")
    i, j = np.nonzero(valid)
    r, c = row[i], col[j]
    e, n = grid.xy((c+.5, r+.5))
    return {f"R{y+1}C{x+1}": (float(a), float(b), float(z))
            for x, y, a, b, z in zip(c, r, e, n, sample[valid])}


def _surface_plan(grid, path, data, nodes, cancel):
    """16차의 검증된 편집본에만 같은 실행의 3차원 제약선을 적용한다."""
    if (grid is None or grid.path.name != "edited.tif" or path.name != "surface.json"
            or path.resolve().parent != grid.path.resolve().parent):
        raise InputError("같은 지형 편집 결과의 edited.tif와 surface.json을 함께 선택하세요")
    record = evidence.verify_result(path.parent, cancel)
    artifacts = record.get("artifacts", {})
    if (record.get("command") != "surface-edit" or not {"edited.tif", "surface.json"} <= artifacts.keys()
            or grid.identity()["sidecars"] or grid.identity()["sha256"] != artifacts["edited.tif"]
            or data.pop("record_sha256", None) != evidence.fingerprint(data)):
        raise InputError("지형 편집 기록과 표고 격자의 출처를 확인할 수 없습니다")
    from .surface_model import _decode
    state = _decode(data.get("state"))
    positions = {p[:2]: k for k, p in nodes.items()}
    lines = []
    for i, edit in enumerate(state.edits, 1):
        check(cancel)
        if edit.kind != "breakline":
            continue  # 구역 보정은 edited.tif에 이미 반영되어 있다.
        line = []
        for j, xyz in enumerate(edit.vertices, 1):
            key = positions.get(xyz[:2])
            if key is None:
                key = f"B{i}V{j}"
                positions[xyz[:2]] = key
                nodes[key] = xyz
            elif abs(nodes[key][2]-xyz[2]) > 1e-7:
                raise InputError("브레이크라인과 편집 격자의 같은 위치에 다른 표고가 있습니다")
            line.append(key)
        lines.append(line)
    return [], lines


def _plan(path, grid, nodes, cancel):
    if not path:
        return [], []
    path = Path(path)
    data = evidence.read_record(path)
    if data.get("format") == "KPG-surface-1":
        return _surface_plan(grid, path, data, nodes, cancel)
    if set(data) - {"edits", "breaklines"}:
        raise InputError("TIN 편집 지시에는 edits와 breaklines만 지정하세요")
    edits = data.get("edits", [])
    lines = data.get("breaklines", [])
    if not isinstance(edits, list) or len(edits) > MAX_EDITS:
        raise InputError("절점 편집은 1만 건 이내의 목록이어야 합니다")
    if not edits and not lines:
        raise InputError("비어 있는 편집 지시입니다")
    log = []
    for i, entry in enumerate(edits, 1):
        check(cancel)
        if not isinstance(entry, dict) or entry.get("kind") not in ("add", "move", "remove"):
            raise InputError("편집 kind를 add, move 또는 remove로 지정하세요")
        kind = entry["kind"]
        fields = {"id", "kind"} if kind == "remove" else {"id", "kind", "xyz"}
        if set(entry) != fields:
            raise InputError(f"절점 편집 {i}번의 입력 항목을 확인하세요")
        label = _identifier(entry["id"])
        if (label in nodes) == (kind == "add"):
            raise InputError(f"절점 편집 {i}번의 점명이 중복되거나 존재하지 않습니다")
        before = nodes.get(label)
        if kind == "remove":
            del nodes[label]
        else:
            xyz = entry["xyz"]
            if not isinstance(xyz, list) or any(type(v) not in (float, int) for v in xyz):
                raise InputError("편집 xyz에는 동·북·표고를 숫자로 입력하세요")
            nodes[label] = _xyz(xyz)
        log.append((kind, label, before, nodes.get(label)))
    return log, lines


def _index_lines(lines, nodes):
    if (not isinstance(lines, list) or any(not isinstance(line, list) or len(line) < 2 for line in lines)
            or sum(len(line)-1 for line in lines) > MAX_SEGMENTS):
        raise InputError("브레이크라인은 2점 이상의 점명 목록이며 총 1만 변까지 지정합니다")
    ids = {tag: i for i, tag in enumerate(nodes)}
    try:
        return [[ids[_identifier(name)] for name in line] for line in lines]
    except KeyError as exc:
        raise InputError("브레이크라인이 편집 후에 없는 절점을 참조합니다") from exc


def _validate_mesh_points(grid, xyz):
    if not 3 <= len(xyz) <= MAX_NODES:
        raise InputError("편집 후 절점은 3~50,000개여야 합니다")
    if grid:
        e, n = xyz[:, 0], xyz[:, 1]
        x0, y1 = grid.xy((0, 0))
        x1, y0 = grid.xy((grid.width, grid.height))
        if np.any((e < x0) | (n < y0) | (e > x1) | (n > y1)):
            raise InputError("편집한 절점이 원본 격자의 범위를 벗어났습니다")


def _residuals(mesh, checks, original, cancel):
    """최종 유효한 면에서만 무게중심 좌표로 보간한다. 공유 변은 낮은 면 번호를 선택한다."""
    if not checks:
        return []
    points = np.asarray(list(checks.values()))
    known = np.vstack([original, mesh.xyz])
    if (np.any(cKDTree(known[:, :2]).query(points[:, :2])[0] <= mesh.tolerance)
            or np.any(cKDTree(points[:, :2]).query(points[:, :2], k=2)[0][:, 1] <= mesh.tolerance)):
        raise InputError("검증점의 평면 위치가 원본·편집 절점 또는 다른 검증점과 중복됩니다")
    check(cancel)
    faces = np.flatnonzero(mesh.accepted)
    vertices = mesh.xyz[mesh.triangles[faces]]
    index = shapely.STRtree(shapely.polygons(vertices[:, :, :2]))
    rows = []
    for i, (label, p) in enumerate(checks.items()):
        if i % 256 == 0:
            check(cancel)
        row = dict(id=label, e_m=p[0], n_m=p[1], measured_m=p[2], status="outside")
        where = index.query(shapely.Point(*p[:2]), predicate="intersects")
        if where.size:
            j = where.min()
            a, b, c = vertices[j]
            try:
                weights = np.linalg.solve(np.column_stack((b[:2]-a[:2], c[:2]-a[:2])), p[:2]-a[:2])
            except np.linalg.LinAlgError as exc:
                raise InputError("검증점의 삼각형 높이를 안정적으로 보간할 수 없습니다") from exc
            if not np.isfinite(weights).all() or np.min(weights) < -1e-7 or weights.sum() > 1+1e-7:
                raise InputError("삼각망 내부 검증점의 보간 계수가 유효하지 않습니다")
            z = a[2]+weights[0]*(b[2]-a[2])+weights[1]*(c[2]-a[2])
            row.update(face=int(faces[j])+1, tin_m=float(z), residual_m=float(z-p[2]), status="used")
        rows.append(row)
    return rows


def _summary(mesh, residuals, lines, logs, crs, datum, max_edge, max_slope):
    used = mesh.accepted
    height = mesh.xyz[np.unique(mesh.triangles[used]), 2]
    errors = [r["residual_m"] for r in residuals if r["status"] == "used"]
    total = int(used.sum())
    excluded = len(used)-total
    label = f"유효 면 {total:,}개, 제외 {excluded:,}개, 제약 변 {len(mesh.constraints):,}개"
    if residuals:
        label += f". 검증점 {len(errors):,}/{len(residuals):,}개 비교"
    return dict(assessment=label, preview="tin.png", crs=crs, datum=datum, nodes=len(mesh.xyz),
                used_nodes=len(height), edits=len(logs), breaklines=len(lines), constraints=len(mesh.constraints),
                flips=mesh.flips, faces=total, rejected_faces=excluded, min_z_m=float(height.min()),
                max_z_m=float(height.max()), area_m2=fsum(mesh.area[used]),
                surface_m2=fsum(mesh.inclined[used]), hull_m2=fsum(mesh.area),
                longest_m=float(mesh.longest[used].max()), steepest_deg=float(mesh.slope[used].max()),
                edge_limit_m=max_edge, slope_limit_deg=max_slope,
                rejected_edge=int(np.count_nonzero(mesh.reasons & 1)),
                rejected_slope=int(np.count_nonzero(mesh.reasons & 2)),
                rejected_nodata=int(np.count_nonzero(mesh.reasons & 4)),
                checks=len(residuals), checked=len(errors),
                bias_m=fsum(errors)/len(errors) if errors else None,
                rmse_m=sqrt(fsum(e*e for e in errors)/len(errors)) if errors else None,
                max_abs_m=max(map(abs, errors)) if errors else None)


def _options(epsg, datum, max_edge, max_slope, stride):
    if type(epsg) is not int or not 1 <= epsg <= 999999:
        raise InputError("수평 좌표계의 EPSG 번호를 정수로 지정하세요")
    try:
        crs, name = projected(CRS.from_epsg(epsg))
    except CRSError as exc:
        raise InputError("등록되지 않은 EPSG 번호입니다") from exc
    if {axis.direction for axis in crs.axis_info} != {"east", "north"}:
        raise InputError("동·북 방향의 미터 투영 좌표계가 필요합니다")
    if (not isinstance(datum, str) or not datum.isprintable() or len(datum) > 128
            or datum.strip().casefold() in ("", "-", "미지정", "없음", "미확인", "none", "unknown", "n/a")):
        raise InputError("확인한 공통 표고 기준명을 지정하세요")
    if type(stride) is not int or not 1 <= stride <= 1000:
        raise InputError("격자 표본 간격은 1~1000칸입니다")
    if (type(max_edge) not in (int, float) or not .001 <= max_edge <= 100000
            or type(max_slope) not in (int, float) or not .001 <= max_slope <= 90):
        raise InputError("최대 변 길이(0.001~100000 m)와 경사각(0.001~90도)을 확인하세요")
    return name


def recorded_options(options):
    """기존 전역 표본 결과와 작업 범위를 지정한 결과를 모두 연다."""
    keys = {"epsg", "datum", "max_edge", "max_slope", "stride"}
    if not keys <= options.keys() <= keys.union(tin_window.FIELDS):
        raise InputError("삼각망 좌표계와 계산 조건을 확인할 수 없습니다")
    return _options(**{k: options[k] for k in keys}), tin_window.bounds(options)


def _initial(source, name, datum, stride, cancel, area=None):
    grid = None
    if source.suffix.lower() in (".tif", ".tiff"):
        from .surface_model import Source, validate_reference

        grid = Source.open(source, cancel)
        if grid.crs != name:
            raise InputError("원본 격자와 입력한 수평 좌표계가 다릅니다")
        validate_reference(grid, None, datum)
        nodes = _sample(grid, stride, area)
    elif source.suffix.lower() == ".csv":
        if area is not None:
            raise InputError("작업 범위는 표고 GeoTIFF에만 적용합니다.")
        if stride != 1:
            raise InputError("격자 표본 간격은 GeoTIFF에만 적용합니다")
        nodes = _csv(source, MAX_NODES, cancel)
    else:
        raise InputError("표고 측점 CSV 또는 표고 GeoTIFF가 필요합니다")
    return nodes, grid


def build(source, folder, *, datum, epsg=5187, plan=None, checks=None, max_edge=10., max_slope=85.,
          stride=1, min_e=None, min_n=None, max_e=None, max_n=None, margin=None, cancel=None):
    """공통 실행기에서 준비한 빈 폴더에 쓰고, 제약 복원에 실패하면 결과를 발행하지 않는다."""
    from .tin_output import write

    check(cancel)
    source, folder = Path(source), Path(folder)
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("비어 있는 결과 폴더가 필요합니다")
    name = _options(epsg, datum, max_edge, max_slope, stride)
    datum = datum.strip()
    from .terrain_link import export, origin
    original_files = origin(source, plan, cancel)
    area = tin_window.bounds(dict(min_e=min_e, min_n=min_n, max_e=max_e, max_n=max_n, margin=margin))
    nodes, grid = _initial(source, name, datum, stride, cancel, area)
    if area and len(nodes) < 3:
        raise InputError("작업 범위 안의 유효 표고점이 3개 미만입니다. 결측과 범위를 확인하세요.")
    original = np.asarray(list(nodes.values()), dtype=float).reshape(-1, 3)
    logs, names = _plan(plan, grid, nodes, cancel)
    xyz = np.asarray(list(nodes.values()), dtype=float)
    _validate_mesh_points(grid, xyz)
    tin_window.validate_points(grid, xyz, area)
    lines = _index_lines(names, nodes)
    mesh = triangulate(xyz, lines, max_edge, max_slope, grid, cancel)
    residuals = _residuals(mesh, _csv(Path(checks), MAX_CHECKS, cancel) if checks else {}, original, cancel)
    stats = _summary(mesh, residuals, lines, logs, name, datum, max_edge, max_slope)
    if grid:
        stats["grid"] = grid.identity()
        if area:
            window = tin_window.select(grid.width, grid.height, grid.transform, area)
            stats.update(work_area=list(area), sampled_nodes=len(original), clipped=window.clipped,
                         window_width=window.width, window_height=window.height)
    write(folder, list(nodes), logs, mesh, residuals, stats, cancel)
    if original_files != origin(source, plan, cancel):
        raise InputError("삼각망 생성 중 원본 또는 편집 지시가 변경됐습니다")
    export(folder, mesh, list(nodes), names, stats, original_files, grid, stride, logs)
    if grid:
        grid.check()
    check(cancel)
    return stats
