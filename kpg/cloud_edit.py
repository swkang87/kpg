"""점군 원본의 행 번호로 편집한다. 후보 추출과 적용은 별도 작업이다."""
from concurrent.futures import CancelledError
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from math import ceil, isfinite, ulp
from numbers import Real
from pathlib import Path
import shutil
import tempfile

import laspy
import numpy as np
import scipy
from scipy import ndimage
from scipy.spatial import cKDTree
import shapely

from . import __version__
from .cloud_index import hash_file
from .config import InputError
from .measure_source import check_index


CODES = {"noise": 7, "ground": 2, "building": 6, "tree": 5, "vehicle": 64}
MAX_POINTS = 2_000_000
MAX_CELLS = 2_000_000
MAX_HISTORY = 8_000_000
MAX_SOURCE = 500_000_000
CHUNK = 100_000
# 0은 원래 분류 유지, 1~256은 새 분류 + 1, 삭제 여부는 별도 비트다.
DELETED = 512


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("점군 편집을 중단했습니다")


def _valid_number(x):
    return isinstance(x, Real) and not isinstance(x, bool) and 0 < x <= 1e6 and isfinite(x)


@dataclass(frozen=True)
class Rules:
    noise_radius: float = 0.4
    min_neighbors: int = 3
    cell: float = 0.5
    terrain_radius: float = 6.0
    ground_tol: float = 0.2
    building_height: float = 2.5
    building_area: float = 12.0
    roughness: float = 0.45
    tree_height: float = 2.0
    vehicle_low: float = 0.8
    vehicle_high: float = 2.4
    vehicle_area_min: float = 3.0
    vehicle_area_max: float = 16.0

    def __post_init__(self):
        if not all(map(_valid_number, asdict(self).values())):
            raise InputError("분류 조건에는 1,000,000 이하인 양수를 지정하세요")
        if type(self.min_neighbors) is not int or self.min_neighbors > 64:
            raise InputError("최소 이웃 수는 1~64 사이의 정수입니다")
        if self.vehicle_low >= self.vehicle_high or self.vehicle_area_min >= self.vehicle_area_max:
            raise InputError("차량의 최소 높이·면적은 각 최댓값보다 작아야 합니다")


@dataclass
class _Change:
    ids: np.ndarray
    previous: np.ndarray
    operation: str
    code: int | None
    condition: dict

    def apply(self, state):
        if self.operation == "delete":
            state[self.ids] = self.previous | DELETED
        elif self.operation == "restore":
            state[self.ids] = self.previous & (DELETED - 1)
        else:
            state[self.ids] = self.code + 1


def _contains(ids, candidates):
    if not len(ids):
        return np.zeros(len(candidates), dtype=bool)
    pos = np.minimum(np.searchsorted(ids, candidates), len(ids) - 1)
    return ids[pos] == candidates


def _geometry(kind, vertices, radius):
    try:
        xy = np.asarray(vertices, dtype=np.float64)
    except (TypeError, ValueError, OverflowError) as exc:
        raise InputError("선택 경계 좌표를 확인하세요") from exc
    if (xy.ndim != 2 or xy.shape[1] != 2 or not 1 <= len(xy) <= 10_000
            or not np.isfinite(xy).all()):
        raise InputError("평면 동·북 좌표로 선택 경계를 지정하세요 (최대 10,000점)")
    low, high = xy.min(axis=0), xy.max(axis=0)
    local = xy - low
    margin = 4 * ulp(float(np.abs(xy).max()))
    geometry = None
    recipe = dict(kind=kind, vertices=xy.tolist())
    if kind == "rectangle" and len(xy) == 2 and (low < high).all():
        pass
    elif kind == "polygon" and len(xy) >= 3:
        polygon = shapely.Polygon(local)
        if not polygon.is_valid or polygon.area <= 0:
            raise InputError("다각형이 스스로 교차하거나 면적이 없습니다")
        geometry = polygon.buffer(margin)
        shapely.prepare(geometry)
    elif kind == "brush":
        if not _valid_number(radius):
            raise InputError("브러시 반경은 유한한 양수로 지정하세요")
        margin += radius
        recipe["radius"] = float(radius)
        geometry = shapely.Point(local[0]) if len(xy) == 1 else shapely.LineString(local)
    else:
        raise InputError("선택 도구와 경계점 수, 선택 범위를 확인하세요")

    def inside(xy):
        if geometry is None:
            return np.ones(len(xy), dtype=bool)
        x, y = (xy - low).T
        if kind == "brush":
            # 버퍼를 다각형으로 근사하지 않아 선분의 양 끝도 지정 반경 그대로다.
            return shapely.dwithin(geometry, shapely.points(x, y), margin)
        return shapely.intersects_xy(geometry, x, y)

    return low - margin, high + margin, recipe, inside


def _noise(xyz, rules, cancel):
    tree = cKDTree(xyz)
    radius = rules.noise_radius + 4 * ulp(float(np.abs(xyz).max()))
    mask = np.zeros(len(xyz), dtype=bool)
    for start in range(0, len(xyz), CHUNK):
        _check(cancel)
        part = xyz[start:start + CHUNK]
        # 자기 자신을 포함하므로 최소 이웃 수에 1을 더한다.
        d, _ = tree.query(part, k=[rules.min_neighbors + 1])
        mask[start:start + len(part)] = d[:, 0] > radius
    return mask


def _surface(xyz, rules, cancel):
    """빈 칸을 객체 면적에 더하지 않는다. 주변 바닥 추정에만 가장 가까운 저점을 쓴다."""
    xy, z = xyz[:, :2], xyz[:, 2]
    step = rules.cell
    tol = 4 * ulp(float(np.abs(xy).max()))
    if step <= 2 * tol or rules.terrain_radius / step > 512:
        raise InputError("격자 크기를 늘리거나 지면 반경을 줄이세요 (반경 최대 512칸)")
    grid = (xy - xy.min(axis=0) + tol) / step
    if grid.max() >= MAX_CELLS:
        raise InputError("후보 검색 범위를 줄이거나 격자 크기를 늘리세요")
    col, row = grid.astype(np.int64).T
    rows, cols = int(row.max()) + 1, int(col.max()) + 1
    if rows * cols > MAX_CELLS:
        raise InputError(f"후보 검색 범위가 {MAX_CELLS:,}칸을 넘습니다. 범위를 줄이거나 격자를 키우세요")
    ij = row, col
    low = np.full((rows, cols), np.inf)
    np.minimum.at(low, ij, z)
    present = np.isfinite(low)
    nearest = ndimage.distance_transform_edt(~present, return_distances=False, return_indices=True)
    floor = ndimage.median_filter(low[tuple(nearest)], size=3)
    _check(cancel)
    width = 2 * ceil(rules.terrain_radius / step) + 1
    terrain = ndimage.grey_opening(floor, size=(width, width))
    relative = z - terrain[ij]
    support = ndimage.convolve(present.astype(np.uint8), np.ones((3, 3)), mode="constant")
    top = np.full_like(low, -np.inf)
    np.maximum.at(top, ij, relative)
    return ij, relative, support, top, floor


def _objects(xyz, kind, rules, cancel):
    ij, relative, support, top, _ = _surface(xyz, rules, cancel)
    if kind == "ground":
        return (np.abs(relative) <= rules.ground_tol) & (support[ij] >= 5)

    threshold = {"building": rules.building_height, "tree": rules.tree_height,
                 "vehicle": rules.vehicle_low}[kind]
    raised = top >= threshold
    # 지면과의 단차로 수목으로 오인하지 않도록 높은 칸끼리만 비교한다.
    high = ndimage.maximum_filter(np.where(raised, top, -np.inf), size=3)
    bottom = ndimage.minimum_filter(np.where(raised, top, np.inf), size=3)
    rough = high - bottom > rules.roughness
    _check(cancel)
    eligible = raised & (support >= 5)
    if kind == "tree":
        eligible &= rough
    else:
        eligible &= ~rough
    if kind == "vehicle":
        eligible &= top <= rules.vehicle_high
    if kind != "tree":
        # 한 줄로 이어지는 울타리·난간은 면적이 커도 차량이나 지붕으로 삼지 않는다.
        eligible = ndimage.binary_opening(eligible, structure=np.ones((2, 2)))
    labels, count = ndimage.label(eligible)
    size = np.bincount(labels.ravel(), minlength=count + 1)
    area = size * rules.cell ** 2
    if kind == "vehicle":
        keep = (area >= rules.vehicle_area_min) & (area <= rules.vehicle_area_max)
    elif kind == "building":
        keep = area >= rules.building_area
    else:
        keep = size >= 3
    keep[0] = False
    return keep[labels[ij]] & (relative >= threshold)


class Editor:
    """편집 코어. 한 번에 한 작업만 실행하고 실패·취소한 선택은 이전 상태를 유지한다."""

    def __init__(self, index):
        check_index(index)
        if index.count > MAX_SOURCE:
            raise InputError(f"편집기는 {MAX_SOURCE:,}점까지 지원합니다. 파일을 나눠 주세요")
        self.index = index
        with laspy.open(index.path) as source:
            self.max_class = 31 if source.header.point_format.id < 6 else 255
        self.hidden = set()
        self.show_deleted = False
        self.deleted_count = 0
        self._state = np.zeros(index.count, dtype=np.uint16)
        self._undo = []
        self._redo = []
        self.clear()

    def clear(self):
        self.selected = np.empty(0, dtype=np.uint64)
        self._original = np.empty(0, dtype=np.uint8)
        self._bounds = None
        self._condition = {}

    def _flags(self, ids, original):
        status = self._state[ids]
        code = status & (DELETED - 1)
        classes = np.where(code, code - 1, original).astype(np.uint8)
        deleted = (status & DELETED) != 0
        visible = np.ones(len(ids), dtype=bool) if self.show_deleted else ~deleted
        if self.hidden:
            visible &= ~np.isin(classes, list(self.hidden))
        return classes, deleted, visible

    def view(self, batch):
        classes, deleted, visible = self._flags(batch.ids, batch.classification)
        return classes, deleted, _contains(self.selected, batch.ids), visible

    def _read(self, low, high, cancel, inside=None, *, colors=False):
        index = self.index
        check_index(index, cancel)
        overlap = (index.bounds[:, 0, :2] <= high) & (index.bounds[:, 1, :2] >= low)
        ids, codes, coords, rgb = [], [], [], []
        count = 0
        for page in np.flatnonzero(overlap.all(axis=1)):
            _check(cancel)
            points = index.read(int(page))
            xy = points.xyz[:, :2]
            _, deleted, keep = self._flags(points.ids, points.classification)
            keep &= ((xy >= low) & (xy <= high)).all(axis=1)
            if inside is None:
                keep &= ~deleted
            else:
                keep[keep] = inside(xy[keep])
            count += np.count_nonzero(keep)
            if count > MAX_POINTS:
                raise InputError(f"한 번에 {MAX_POINTS:,}점까지 검색합니다. 주변을 포함해 범위를 줄이세요")
            if keep.any():
                ids.append(points.ids[keep])
                codes.append(points.classification[keep])
                coords.append(points.xyz[keep])
                if colors and points.rgb is not None:
                    rgb.append(points.rgb[keep])
        check_index(index, cancel)
        result = ((np.concatenate(ids), np.concatenate(codes), np.concatenate(coords)) if count else
                  (np.empty(0, dtype=np.uint64), np.empty(0, dtype=np.uint8), np.empty((0, 3))))
        return (*result, np.concatenate(rgb) if rgb else None) if colors else result

    def _set(self, ids, original, xyz, condition, cancel):
        order = np.argsort(ids)
        selected, classes = ids[order], original[order]
        selected.flags.writeable = False
        xy = xyz[:, :2]
        bounds = (xy.min(axis=0), xy.max(axis=0)) if len(xy) else None
        check_index(self.index, cancel)
        self.selected, self._original = selected, classes
        self._bounds = bounds
        self._condition = condition
        return len(ids)

    def _filters(self):
        return dict(hidden=sorted(map(int, self.hidden)), show_deleted=self.show_deleted)

    def select(self, kind, vertices, *, radius=0.5, cancel=None):
        low, high, recipe, inside = _geometry(kind, vertices, radius)
        points = self._read(low, high, cancel, inside)
        return self._set(*points, dict(**recipe, **self._filters()), cancel)

    def propose(self, rules=Rules(), *, green=.08, predictions=None, cancel=None):
        """선택·상태·이력을 변경하지 않고 다섯 종류의 검토 후보를 구한다."""
        from .cloud_classify import propose
        return propose(self, rules, green, cancel, predictions=predictions)

    def detect(self, kind, rules=Rules(), *, cancel=None):
        if kind not in CODES or not isinstance(rules, Rules):
            raise InputError("후보 종류와 분류 조건을 확인하세요")
        margin = rules.noise_radius if kind == "noise" else rules.terrain_radius + 2 * rules.cell
        if self._bounds is not None:
            low, high = self._bounds
        else:
            low, high = self.index.bounds[:, 0, :2].min(axis=0), self.index.bounds[:, 1, :2].max(axis=0)
        margin += 4 * ulp(float(np.abs([low, high]).max()))
        ids, codes, xyz = self._read(low - margin, high + margin, cancel)
        if len(ids):
            mask = _noise(xyz, rules, cancel) if kind == "noise" else _objects(xyz, kind, rules, cancel)
            if len(self.selected):
                mask &= _contains(self.selected, ids)
            ids, codes, xyz = ids[mask], codes[mask], xyz[mask]
        settings = {k: float(v) if k != "min_neighbors" else v for k, v in asdict(rules).items()}
        condition = dict(kind=kind, rules=settings, within=self._condition if len(self.selected) else None,
                         **self._filters())
        return self._set(ids, codes, xyz, condition, cancel)

    @property
    def can_undo(self):
        return bool(self._undo)

    @property
    def can_redo(self):
        return bool(self._redo)

    def _change(self, operation, code=None):
        self.index.check_source()
        classes, deleted, visible = self._flags(self.selected, self._original)
        keep = deleted if operation == "restore" else visible & ~deleted
        if operation == "reclassify":
            keep &= classes != code
        ids = self.selected[keep]
        if not len(ids):
            return 0
        if sum(len(op.ids) for op in self._undo) + len(ids) > MAX_HISTORY:
            raise InputError("편집 이력 한도를 넘습니다. 새 점군을 내보내고 다시 열어 주세요")
        condition = dict(selection=self._condition, **self._filters())
        op = _Change(ids, self._state[ids], operation, code, condition)
        self._apply(op)
        self._redo.clear()
        return len(ids)

    def _apply(self, op):
        op.apply(self._state)
        self.deleted_count += {"delete": 1, "restore": -1, "reclassify": 0}[op.operation] * len(op.ids)
        self._undo.append(op)

    def delete(self):
        return self._change("delete")

    def restore(self):
        return self._change("restore")

    def reclassify(self, code):
        if type(code) is not int or not 0 <= code <= self.max_class:
            raise InputError(f"이 점군에는 0~{self.max_class} 분류만 지정할 수 있습니다")
        return self._change("reclassify", code)

    def undo(self):
        self.index.check_source()
        if not self._undo:
            return 0
        op = self._undo.pop()
        self._state[op.ids] = op.previous
        self.deleted_count += {"delete": -1, "restore": 1, "reclassify": 0}[op.operation] * len(op.ids)
        self._redo.append(op)
        return len(op.ids)

    def redo(self):
        self.index.check_source()
        if not self._redo:
            return 0
        op = self._redo.pop()
        self._apply(op)
        return len(op.ids)

    def _write_points(self, path, cancel):
        """원본 행 순서·포인트 형식·추가 차원을 유지한다. 내보낸 점 레코드를 다시 읽어 대조한다."""
        index = self.index
        expected = sha256()
        kept = start = 0
        with laspy.open(index.path) as reader:
            header = reader.header
            if header.point_format.id in (4, 5, 9, 10) or any(v.user_id == "copc" for v in header.vlrs):
                raise InputError("파형 자료와 COPC는 일반 LAS 또는 LAZ로 변환한 뒤 편집하세요")
            with laspy.open(path, mode="w", header=header) as writer:
                for rows in reader.chunk_iterator(CHUNK):
                    _check(cancel)
                    stop = start + len(rows)
                    state = self._state[start:stop]
                    start = stop
                    keep = (state & DELETED) == 0
                    if not keep.any():
                        continue
                    rows = rows[keep]
                    code = state[keep]
                    if code.any():
                        rows.classification = np.where(code, code - 1, rows.classification).astype(np.uint8)
                    expected.update(rows.array.tobytes())
                    writer.write_points(rows)
                    kept += len(rows)
                if header.evlrs:
                    writer.write_evlrs(header.evlrs)
        if start != index.count or kept != index.count - self.deleted_count:
            raise InputError("편집 전후의 점 수가 일치하지 않습니다")
        actual = sha256()
        with laspy.open(path) as reader:
            out = reader.header
            if (out.point_count != kept or out.point_format != header.point_format
                    or not np.array_equal(out.scales, header.scales)
                    or not np.array_equal(out.offsets, header.offsets)
                    or out.parse_crs() != header.parse_crs()):
                raise InputError("내보낸 점군의 머리글을 원본 및 편집 결과와 대조하지 못했습니다")
            for rows in reader.chunk_iterator(CHUNK):
                _check(cancel)
                actual.update(rows.array.tobytes())
        if actual.digest() != expected.digest():
            raise InputError("내보낸 파일의 점 레코드가 편집 결과와 다릅니다")
        return kept

    def _write_record(self, path, count, digest, cancel):
        numbers = path.parent / "point_numbers.bin"
        changes = []
        with numbers.open("xb") as stream:
            for op in self._undo:
                _check(cancel)
                changes.append(dict(operation=op.operation, code=op.code, offset_bytes=stream.tell(),
                                    count=len(op.ids), condition=op.condition))
                (op.ids + 1).astype("<u8", copy=False).tofile(stream)
        data = dict(version=1, kpg=__version__, created_utc=datetime.now(timezone.utc).isoformat(),
                    libraries=dict(laspy=laspy.__version__, scipy=scipy.__version__,
                                   numpy=np.__version__, shapely=shapely.__version__),
                    source=dict(name=self.index.path.name, count=self.index.count, sha256=digest,
                                crs=self.index.crs),
                    result=dict(name=path.name, count=count, sha256=hash_file(path, cancel)),
                    numbers=dict(name=numbers.name, dtype="<u8", first=1, sha256=hash_file(numbers, cancel)),
                    operations=changes)
        (path.parent / "edits.json").write_text(json.dumps(data, ensure_ascii=False, allow_nan=False,
                                                         indent=2) + "\n", encoding="utf-8")

    def export(self, folder, *, extension="laz", cancel=None) -> Path:
        """숨긴 분류까지 모두 출력하고 삭제한 점만 뺀다. 원본과 이전 실행 파일은 건드리지 않는다."""
        index = self.index
        check_index(index, cancel)
        if extension not in ("las", "laz"):
            raise InputError("내보내기 형식은 las 또는 laz입니다")
        if self.deleted_count >= index.count:
            raise InputError("삭제되지 않은 점이 없습니다. 일부를 복원한 뒤 내보내세요")
        source = index.source_hash.get(index.path, cancel)
        folder = Path(folder)
        folder.mkdir(exist_ok=True, parents=True)
        run = Path(tempfile.mkdtemp(prefix="KPG-edit-", dir=folder))
        path = run / f"edited.{extension}"
        try:
            count = self._write_points(path, cancel)
            self._write_record(path, count, source, cancel)
            check_index(index, cancel)
        except BaseException:
            shutil.rmtree(run)
            raise
        return path
