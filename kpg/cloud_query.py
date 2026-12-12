"""점군의 화면 표본과 측량용 원본 점 검색. Qt나 렌더러에 의존하지 않는다."""
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass
from math import isfinite
from numbers import Integral, Real

import numpy as np

from .cloud_index import Batch
from .config import InputError


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def _number(value):
    if isinstance(value, Real) and not isinstance(value, bool):
        try:
            if isfinite(value):
                return float(value)
        except OverflowError:
            pass
    raise InputError("점군 조회에는 유한한 숫자가 필요합니다")


def _size(value):
    if isinstance(value, bool) or not isinstance(value, Integral) or value < 1:
        raise InputError("화면 크기와 표시 점 수는 양의 정수여야 합니다")
    return int(value)


@dataclass
class Camera:
    origin: np.ndarray
    axes: np.ndarray
    center: tuple[float, float]
    scale: float
    width: int
    height: int

    def __post_init__(self):
        try:
            self.origin = np.array(self.origin, dtype=np.float64)
            self.axes = np.array(self.axes, dtype=np.float64)
            self.center = tuple(map(_number, self.center))
        except (TypeError, ValueError, OverflowError) as exc:
            raise InputError("점군 화면의 원점, 투영축과 중심 위치를 확인하세요") from exc
        self.scale = _number(self.scale)
        self.width, self.height = _size(self.width), _size(self.height)
        if (self.origin.shape != (3,) or self.axes.shape != (3, 3) or len(self.center) != 2
                or not np.isfinite(self.origin).all() or not np.isfinite(self.axes).all() or self.scale <= 0):
            raise InputError("점군 화면의 원점, 투영축과 배율을 확인하세요")

    def project(self, xyz) -> np.ndarray:
        """화면 x, y(픽셀)와 깊이(클수록 앞). 큰 측량 좌표에서 원점을 먼저 뺀다."""
        xyz = np.asarray(xyz, dtype=np.float64)
        if xyz.ndim != 2 or xyz.shape[1] != 3:
            raise InputError("점마다 동쪽, 북쪽, 높이 좌표가 필요합니다")
        with np.errstate(over="ignore", invalid="ignore"):
            result = np.einsum("ij,kj->ik", xyz - self.origin, self.axes)
            for k in (0, 1):
                result[:, k] *= self.scale
                result[:, k] += self.center[k]
        if not np.isfinite(result).all():
            raise InputError("점군의 투영 좌표가 유한하지 않습니다")
        return result


@dataclass
class ViewResult:
    points: Batch
    candidates: int  # 화면과 겹칠 수 있는 페이지에 있는 원본 점 수
    pages: int
    scanned: int  # 표본 확장 때 앞부분을 재투영하지 않고 실제 검사한 점 수


@dataclass
class Hit:
    xyz: tuple[float, float, float]
    id: int
    classification: int
    distance: float


def _boxes(index, camera):
    """각 축의 부호로 최솟값·최댓값을 주는 모서리를 골라 회전 시에도 점을 누락하지 않는다."""
    low, high = index.bounds[:, 0], index.bounds[:, 1]
    if not np.isfinite(index.bounds).all() or np.any(low > high):
        raise InputError("점군 페이지의 좌표 범위가 올바르지 않습니다")
    if camera is None:
        return low[:, :2], high[:, :2]
    left = np.empty((len(low), 2))
    right = np.empty_like(left)
    for k in range(2):
        negative = camera.axes[k] < 0
        left[:, k] = camera.project(np.where(negative, high, low))[:, k]
        right[:, k] = camera.project(np.where(negative, low, high))[:, k]
    return left, right


def projected_bounds(index, origin, axes):
    """전체 보기에 쓸 모든 페이지의 투영 범위. 원점만 빼고 화면 배율이나 이동은 적용하지 않는다."""
    low, high = _boxes(index, Camera(origin, axes, (0, 0), 1, 1, 1))
    if not len(low):
        raise InputError("전체 범위를 구할 점군 페이지가 없습니다")
    return low.min(axis=0), high.max(axis=0)


def _prefixes(sizes, total, limit):
    if limit >= total:
        return sizes
    # 페이지별 버림 오차를 다음 페이지에 넘겨 합계를 맞춘다.
    if total * limit <= np.iinfo(np.int64).max:
        return np.diff(np.r_[0, sizes.cumsum() * limit // total])
    lengths = np.empty(len(sizes), dtype=np.int64)
    carry = 0
    for i, size in enumerate(sizes):
        lengths[i], carry = divmod(int(size) * limit + carry, total)
    return lengths


def _buffer(n, color):
    return Batch(xyz=np.empty((n, 3)), rgb=np.empty((n, 3), np.uint8) if color else None,
                 ids=np.empty(n, np.uint64), classification=np.empty(n, np.uint8))


def _append(out, offset, source, indices):
    end = offset + (len(source) if indices is None else len(indices))
    if indices is None:
        indices = slice(None)
    out.xyz[offset:end] = source.xyz[indices]
    out.ids[offset:end] = source.ids[indices]
    out.classification[offset:end] = source.classification[indices]
    if (out.rgb is None) != (source.rgb is None):
        raise InputError("점군 페이지마다 색상 유무가 다릅니다")
    if out.rgb is not None:
        out.rgb[offset:end] = source.rgb[indices]
    return end


@contextmanager
def _reader(index):
    """기존 read(page, limit) 방식의 색인도 지원한다."""
    if hasattr(index, "query_reader"):
        with index.query_reader() as read:
            yield read
        return

    def read(page, start, end):
        batch = index.read(page, limit=None if end == index.sizes[page] else end)
        if not start:
            return batch
        return Batch(batch.xyz[start:], batch.rgb[start:] if batch.rgb is not None else None,
                     batch.ids[start:], batch.classification[start:])
    yield read


def _sample(read, camera, pages, inside, starts, ends, cancel):
    capacity = int((ends - starts).sum())
    out, used = None, 0
    for page, full, start, end in zip(pages, inside, starts, ends):
        if start == end:
            continue
        _check(cancel)
        batch = read(int(page), int(start), int(end))
        _check(cancel)
        if len(batch.xyz) != end - start:
            raise InputError("점군 페이지의 실제 점 수가 색인과 다릅니다")
        if out is None:
            out = _buffer(capacity, batch.rgb is not None)
        if full:
            if not np.isfinite(batch.xyz).all():
                raise InputError("점군의 투영 좌표가 유한하지 않습니다")
            rows = None
        else:
            x, y, _ = camera.project(batch.xyz).T
            rows = np.flatnonzero((x >= 0) & (x < camera.width) & (y >= 0) & (y < camera.height))
        used = _append(out, used, batch, rows)
    return out, used


def visible(index, camera, budget, cancel=None) -> ViewResult:
    """표시할 원본 점을 뽑는다. 두 번의 페이지 읽기 요청량 합계는 표시 한도의 4배 이하다."""
    _check(cancel)
    budget = _size(budget)
    low, high = _boxes(index, camera)
    pages = np.flatnonzero(((high >= 0) & (low < (camera.width, camera.height))).all(axis=1))
    sizes = index.sizes[pages].astype(np.int64, copy=False)
    candidates = int(sizes.sum())
    if not candidates:
        _check(cancel)
        overview = getattr(index, "overview", index)
        return ViewResult(_buffer(0, getattr(overview, "rgb", None) is not None), 0, 0, 0)
    scanned = min(budget, candidates)
    limits = _prefixes(sizes, candidates, scanned)
    # 페이지를 둘러싼 상자가 통째로 화면에 들어오면 점별 재투영이 필요 없다.
    inside = ((low[pages] >= 0) & (high[pages] < (camera.width, camera.height))).all(axis=1)
    with _reader(index) as read:
        out, used = _sample(read, camera, pages, inside, np.zeros_like(limits), limits, cancel)
        if used < budget and candidates > budget:
            # 추가 표본도 모든 페이지에서 고르게 뽑는다.
            scanned = min(3 * budget, candidates)
            ends = _prefixes(sizes, candidates, scanned)
            if np.any(ends < limits):
                # 작은 표시 한도에서는 반올림으로 앞서 본 페이지의 할당량이 줄 수도 있다.
                ends = limits + _prefixes(sizes - limits, candidates - budget, scanned - budget)
            extra, count = _sample(read, camera, pages, inside, limits, ends, cancel)
            take = min(budget - used, count)
            if take:
                rows = ((np.arange(take) + 0.5) * (count / take)).astype(np.intp)
                used = _append(out, used, extra, rows)
    _check(cancel)
    # 화면 구석만 걸친 경우 작은 배열 뷰 때문에 큰 작업 버퍼가 남지 않게 한다.
    def trim(array):
        return array[:used].copy() if used * 2 < len(array) else array[:used]

    points = Batch(trim(out.xyz), trim(out.rgb) if out.rgb is not None else None,
                   trim(out.ids), trim(out.classification))
    return ViewResult(points, candidates, len(pages), scanned)


def _search(index, camera, x, y, radius, cancel):
    _check(cancel)
    x, y, radius = _number(x), _number(y), _number(radius)
    if radius < 0:
        raise InputError("점군 검색 반경은 0 이상이어야 합니다")
    low, high = _boxes(index, camera)
    # 원의 중심에서 페이지 사각형까지의 최단거리. 접하는 경우도 검사한다.
    dx, dy = np.maximum(np.maximum(low - (x, y), (x, y) - high), 0).T
    bounds = np.hypot(dx, dy)
    pages = np.flatnonzero(bounds <= radius)
    if not len(pages):
        return None
    with _reader(index) as read:
        return _closest(read, index, camera, x, y, radius, pages, bounds, cancel)


def _closest(read, index, camera, x, y, radius, pages, bounds, cancel):
    best = hit = None
    for page in pages[np.argsort(bounds[pages], kind="stable")]:
        _check(cancel)
        # 같은 거리라면 높이와 원본 번호까지 대조하므로 큰 경우에만 중단한다.
        if best is not None and bounds[page] > best[0]:
            break
        batch = read(int(page), 0, int(index.sizes[page]))
        _check(cancel)
        if not len(batch.xyz) or len(batch.xyz) != index.sizes[page] or not np.isfinite(batch.xyz).all():
            raise InputError("점군 페이지의 점 수와 좌표를 확인하세요")
        points = batch.xyz if camera is None else camera.project(batch.xyz)
        distances = np.hypot(points[:, 0] - x, points[:, 1] - y)
        distance = float(distances.min())
        if distance > radius:
            continue
        tied = np.flatnonzero(distances == distance)
        depth = float(points[tied, 2].max())
        front = tied[points[tied, 2] == depth]
        row = front[batch.ids[front].argmin()]
        key = distance, -depth, int(batch.ids[row])
        if best is None or key < best:
            best = key
            hit = Hit(tuple(map(float, batch.xyz[row])), key[2], int(batch.classification[row]), distance)
    _check(cancel)
    return hit


def pick(index, camera, x, y, radius=5, cancel=None) -> Hit | None:
    """표본에 없는 점도 포함해 커서에서 가장 가까운 원본 점을 찾는다. 단위는 픽셀이다."""
    return _search(index, camera, x, y, radius, cancel)


def nearest(index, east, north, radius, cancel=None) -> Hit | None:
    """원본 평면 좌표와 같은 거리 단위로 검색한다. 동률이면 높은 점, 작은 원본 행 번호 순이다."""
    return _search(index, None, east, north, radius, cancel)
