"""설계용 제약 삼각망. 편집기에서 파일 하나로 복사하며 저장한 면만 복원한다."""

import base64
import json
from pathlib import Path
from math import fsum
from copy import deepcopy

import numpy as np
from scipy.spatial import cKDTree, ConvexHull, QhullError
import shapely

from . import evidence, ground_quality, tin_mesh, tin_window
from .cloud_index import hash_file
from .config import InputError
from .report import sha256

FORMAT = "KPG-terrain-link/1"
FILE = "terrain.kpgtin"


def encode_mask(mask):
    return base64.b64encode(np.packbits(mask).tobytes()).decode("ascii")


def _mask(text, shape):
    n = shape[0] * shape[1]
    raw = base64.b64decode(text, validate=True)
    if len(raw) != (n + 7) // 8:
        raise InputError("격자 마스크의 크기가 다릅니다")
    return np.unpackbits(np.frombuffer(raw, dtype=np.uint8), count=n).reshape(shape).astype(bool)


def origin(source, plan, cancel):
    return dict(
        source_sha256=hash_file(Path(source), cancel),
        plan_sha256=hash_file(Path(plan), cancel) if plan else None,
    )


def _grid_record(grid):
    import rasterio

    with rasterio.open(grid.path) as src:
        tags = src.tags()
        band = (src.descriptions[0] or "").casefold()
        unit = (src.units[0] or "m").lower()
    valid = np.isfinite(grid.z)
    info = grid.identity()
    info.update(
        grid_reference_sha256=evidence.fingerprint(grid.identity()),
        valid=encode_mask(valid),
        band=band,
        unit=unit,
        observed=tags.get("kpg_observed"),
        cloud_sha256=tags.get("kpg_cloud_sha256"),
        rough=tags.get("kpg_rough"),
        sparse=tags.get("kpg_sparse"),
        rough_limit_m=tags.get("rough_limit_m"),
        ground_class=tags.get("ground_class"),
        gap_m=tags.get("gap_m"),
        observed_cells=tags.get("observed_cells"),
        interpolated_cells=tags.get("interpolated_cells"),
    )
    return info


def _area(data):
    if "work_area" not in data:
        return None
    coords = data["work_area"]
    if not isinstance(coords, list) or len(coords) != 4 or any(v is None for v in coords):
        raise InputError("설계 삼각망 작업 범위를 확인하세요.")
    return tin_window.bounds(dict(zip(tin_window.COORDS, coords)))


def _grid(data):
    g = data["grid"]
    if g is None:
        return None, {}
    from rasterio import Affine
    from .surface_model import Source, MAX_CELLS

    identity = {key: g[key] for key in ("width", "height", "crs", "transform", "sha256", "sidecars")}
    if g["grid_reference_sha256"] != evidence.fingerprint(identity):
        raise InputError("원본 격자 범위·원점·좌표계 지문 불일치")
    w, h = g["width"], g["height"]
    a = Affine(*g["transform"][:6])
    if (
        type(w) is not int
        or type(h) is not int
        or min(w, h) < 1
        or w * h > MAX_CELLS
        or max(w, h) > 65536
        or list(a) != g["transform"]
        or a.b
        or a.d
        or a.a <= 0
        or a.e >= 0
        or g["crs"] != data["crs"]
        or g["sha256"] != data["origin"]["source_sha256"]
    ):
        raise InputError("격자 원점·칸 크기·좌표계 또는 원본 지문이 맞지 않습니다")
    if g["unit"] not in ("m", "metre", "meter") or any(x in g["band"] for x in ("dsm", "slope", "hillshade")):
        raise InputError("DSM·파생 격자나 미터 단위가 아닌 격자는 설계 지면으로 쓸 수 없습니다")
    valid = _mask(g["valid"], (h, w))
    cell = -a.a * a.e
    # 결측 검사와 원본 지문은 전체 격자에 유지하고, 품질 요약은 선택 영역에서 집계한다.
    window = tin_window.select(w, h, a, _area(data))
    subset = valid[window.slices]
    observed = None if g["observed"] is None else _mask(g["observed"], (h, w))
    rough = ground_quality.check_masks(g, valid, observed, _mask)
    summary = dict(
        grid_area_m2=subset.size * cell,
        nodata_m2=int((~subset).sum()) * cell,
        observed_pct=None,
        observed_m2=None,
        interpolated_m2=None,
        origin_en=[a.c, a.f],
        cell_m=[a.a, -a.e],
        source="외부 격자 · 관측률 미확인",
    )
    if observed is not None:
        count = int(observed.sum())
        filled = int(valid.sum()) - count
        if (
            g["band"] != "dtm"
            or (observed & ~valid).any()
            or count != int(g["observed_cells"])
            or filled != int(g["interpolated_cells"])
            or not _digest(g["cloud_sha256"])
            or count == 0
        ):
            raise InputError("원관측 범위와 DTM 유효 범위·보간 이력이 일치하지 않습니다")
        count = int(observed[window.slices].sum())
        filled = int(subset.sum()) - count
        summary.update(
            observed_pct=100.0 * count / subset.size,
            observed_m2=count * cell,
            interpolated_m2=filled * cell,
            ground_class=int(g["ground_class"]),
            gap_m=float(g["gap_m"]),
            source="KPG DTM",
        )
        if rough is not None:
            summary.update(rough_m2=int(rough[window.slices].sum()) * cell, rough_limit_m=float(g["rough_limit_m"]))
    return Source(
        Path(FILE), w, h, g["crs"], a, np.where(valid, 0.0, np.nan), data["datum"], (), (), ()
    ), summary


def _digest(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _constraints(mesh):
    return [[*map(int, entry), int(mesh.incidence[pair])] for pair, entry in mesh.constraints.items()]


def _faces(mesh):
    # 세 절점은 순서를 고정한 nodes 표의 0번부터 시작하는 인덱스다.
    return np.column_stack((mesh.triangles, mesh.reasons)).astype(int).tolist()


def _save(path, data):
    record = {**data, "record_sha256": evidence.fingerprint(data)}
    path.write_text(
        json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )


def export(folder, mesh, labels, lines, stats, files, grid, stride, logs):
    data = dict(
        format=FORMAT,
        unit="m",
        crs=stats["crs"],
        datum=stats["datum"],
        stride=stride,
        max_edge_m=stats["edge_limit_m"],
        max_slope_deg=stats["slope_limit_deg"],
        origin=files,
        grid=_grid_record(grid) if grid else None,
        lines=lines,
        nodes=[[name, *xyz] for name, xyz in zip(labels, mesh.xyz.tolist())],
        faces=_faces(mesh),
        constraints=_constraints(mesh),
        edits=logs,
        revisions=[],
        tables={name: sha256(folder / name) for name in ("nodes.csv", "faces.csv", "constraints.csv")},
    )
    if "work_area" in stats:
        data["work_area"] = stats["work_area"]
    _save(folder / FILE, data)


def _restore(data):
    from . import tin

    if data["format"] != FORMAT or data["unit"] != "m" or not _digest(data["origin"]["source_sha256"]):
        raise InputError("설계 삼각망 형식·단위·원본 지문을 확인하세요")
    crs = tin._options(
        int(data["crs"].removeprefix("EPSG:")),
        data["datum"],
        data["max_edge_m"],
        data["max_slope_deg"],
        data["stride"],
    )
    if crs != data["crs"]:
        raise InputError("설계 삼각망 투영 좌표계를 확인하세요")
    if set(data["tables"]) != {"nodes.csv", "faces.csv", "constraints.csv"} or not all(
        _digest(v) for v in data["tables"].values()
    ):
        raise InputError("원본 삼각망 표의 지문이 없습니다")
    grid, summary = _grid(data)
    rows = data["nodes"]
    nodes = {tin._identifier(label): tin._xyz(xyz) for label, *xyz in rows}
    if len(nodes) != len(rows):
        raise InputError("삼각망 절점 ID 중복")
    xyz = np.asarray(list(nodes.values()), float)
    tin._validate_mesh_points(grid, xyz)
    tin_window.validate_points(grid, xyz, _area(data))
    xy = xyz[:, :2]
    tree = cKDTree(xy)
    tol = max(1e-9, 16 * float(np.spacing(np.abs(xy).max())))
    if np.min(tree.query(xy, k=2)[0][:, 1]) <= tol:
        raise InputError("삼각망 평면 절점 중복")
    lines = tin._index_lines(data["lines"], nodes)
    constraints = tin_mesh._constraints(xyz, lines, tree, tol, None)
    rows = data["faces"]
    if not 1 <= len(rows) < 2 * len(xyz) or any(
        len(r) != 4 or any(type(j) is not int for j in r) for r in rows
    ):
        raise InputError("삼각망 면 목록 또는 제외 사유가 잘못되었습니다")
    ids = np.asarray(rows, dtype=np.int64)[:, :3].copy()
    if ids.min() < 0 or ids.max() >= len(xyz) or len(np.unique(ids)) != len(xyz):
        raise InputError("삼각망 면의 절점 참조가 잘못되었습니다")
    hull = ConvexHull(xy - xy.min(axis=0)).volume
    mesh = tin_mesh.evaluate(
        xyz, ids, constraints, tol, hull, 0, data["max_edge_m"], data["max_slope_deg"], grid
    )
    if rows != _faces(mesh) or data["constraints"] != _constraints(mesh):
        raise InputError("삼각망 연결·면 상태·제외 사유 또는 제약 변이 원본과 다릅니다")
    triangles = shapely.polygons(xy[ids])
    if hasattr(shapely, "coverage_is_valid") and shapely.geos_version >= (3, 12, 0):
        valid = shapely.coverage_is_valid(triangles)
    else:
        union = shapely.union_all(triangles)
        valid = (
            union.geom_type == "Polygon" and not union.interiors and abs(union.area - hull) <= hull * 1e-10
        )
    if not valid:
        raise InputError("삼각망에 면 겹침 또는 비정상 접합이 있습니다")
    mesh.link = data
    return nodes, mesh, summary


UNVERIFIED = "원본 유효면 미확인"


def unverified(review):
    return bool(review) and review.get("status") == UNVERIFIED


def notice(review):
    """도면과 토적표 머리에 넣는 문구. 구판 지형, 부분 산정과 확인할 지반을 함께 알린다."""
    if not review:
        return ""
    return "  ·  ".join(filter(None, (review.get("partial_notice"), UNVERIFIED if unverified(review) else "",
                                     review.get("ground_notice"))))


def describe(terrain):
    mesh = getattr(terrain, "mesh", None)
    if mesh is None:
        return {"source": "DXF 지형선"}
    if not mesh.link:
        return {"source": "절점 CSV", "status": UNVERIFIED}
    data = mesh.link
    return dict(
        status="저장된 면 사용",
        area_m2=fsum(mesh.area[mesh.accepted]),
        used=int(mesh.accepted.sum()),
        excluded=int((~mesh.accepted).sum()),
        crs=data["crs"],
        datum=data["datum"],
        **(_grid(data)[1] or {"source": "제약 삼각망 · 원본 절점 CSV"}),
    )


def read(path, spec=None, project=None):
    from .design_road import _fields, _label

    path = Path(path)
    if spec is not None:
        _fields(spec, "kind path sha256 stage reviewer reason", "selected_at")
        if spec["kind"] != "tin_link" or spec["sha256"] != sha256(path):
            raise InputError("선택한 설계 지형의 SHA-256이 다릅니다")
        if spec["stage"] not in ("pre_demo", "post_demo"):
            raise InputError("측량 시점은 철거 전(pre_demo) 또는 후(post_demo)로 지정하세요")
        _label(spec["reviewer"], "지형 선택자")
        _label(spec["reason"], "지형 선택 근거")
    data = evidence.read_record(path, 64 * 1024**2)
    if data.pop("record_sha256", None) != evidence.fingerprint(data):
        raise InputError("설계 삼각망 내부 지문이 다릅니다")
    try:
        if project is not None and (
            project["horizontal_crs"],
            project["vertical_datum"],
            project["length_unit"],
        ) != (data["crs"], data["datum"], data["unit"]):
            raise InputError("설계와 지형의 좌표계·높이 기준·단위가 다릅니다")
        return _restore(data)
    except InputError:
        raise
    except (KeyError, IndexError, TypeError, ValueError, OverflowError, QhullError, AttributeError) as exc:
        raise InputError("설계 삼각망의 필수 정보·기하 또는 격자 마스크를 확인하세요") from exc


def original_only(mesh):
    """보간된 칸을 실측 영향 범위의 근거로 쓰지 않는다."""
    g = mesh.link and mesh.link.get("grid")
    if not g or not g.get("observed") or not int(g["interpolated_cells"]):
        return mesh.accepted
    grid, _ = _grid(mesh.link)
    grid.z[~_mask(g["observed"], grid.z.shape)] = np.nan
    return mesh.accepted & ~tin_mesh._holes(grid, mesh.xyz[mesh.triangles], None)


def revise(mesh, nodes, logs):
    if list(nodes) != [row[0] for row in mesh.link["nodes"]] or any(
        list(nodes[tag][:2]) != row[1:3] for tag, row in zip(nodes, mesh.link["nodes"])
    ):
        raise InputError("지형 보완에서는 원본 절점 ID와 평면 위치를 바꿀 수 없습니다")
    data = deepcopy(mesh.link)
    prev = evidence.fingerprint(data)
    data["nodes"] = [[label, *xyz] for label, xyz in nodes.items()]
    data["revisions"].append(dict(parent=prev, patches=logs))
    return _restore(data)[1]
