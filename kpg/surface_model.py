"""지형 표고 격자 편집. 위치는 원본 투영 E,N(m), 원본과 이력은 읽기 전용이다."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import json
from math import ceil, floor, hypot, ulp
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np
from pyproj.exceptions import CRSError
import rasterio
from rasterio.errors import RasterioError
from rasterio.windows import Window
import shapely
from shapely.geometry import LineString, Polygon

from . import __version__, evidence
from .cloud_index import hash_file
from .config import InputError
from .earthwork import _read, _stamp, _validate
from .earthwork_sections import check

MAX_CELLS = 16_000_000
MAX_VERTICES = 2_000
MAX_EDITS = 500
MAX_SAMPLES = 100_000


def _files(src):
    # GDAL 외부 마스크와 보조 메타데이터도 원본의 일부다.
    return (Path(src.name), *sorted(Path(f) for f in src.files if f != src.name))


def _datum(src):
    values = [value.strip() for tags in (src.tags(), src.tags(1)) for k, value in tags.items()
              if k.lower() in ("vertical_datum", "vert_datum", "height_datum")]
    return values[0] if values else ""


@dataclass(frozen=True, eq=False)
class Source:
    path: Path
    width: int
    height: int
    crs: str
    transform: rasterio.Affine
    z: np.ndarray
    datum: str
    _files: tuple
    _stamps: tuple
    _hashes: tuple

    @property
    def dx(self):
        return self.transform.a

    @property
    def dy(self):
        return -self.transform.e

    def xy(self, pixel):
        col, row = pixel
        return self.transform.c + col*self.dx, self.transform.f - row*self.dy

    def pixel(self, en):
        e, n = en
        return (e-self.transform.c)/self.dx, (self.transform.f-n)/self.dy

    def identity(self):
        return dict(sha256=self._hashes[0], sidecars=list(self._hashes[1:]), crs=self.crs,
                    transform=list(self.transform), width=self.width, height=self.height)

    def check(self):
        try:
            with rasterio.open(self.path) as src:
                files = _files(src)
            if files == self._files and tuple(map(_stamp, files)) == self._stamps:
                return
        except (OSError, RasterioError):
            pass
        raise InputError("지형 원본이나 보조 파일이 변경되었습니다. 다시 열어 주세요")

    @classmethod
    def open(cls, path: Path, cancel=None):
        check(cancel)
        path = Path(path).absolute()
        try:
            initial = _stamp(path)
            with rasterio.open(path) as src:
                datum = _datum(src)
                crs = _validate(src, datum).to_string()
                if src.tags().get("sign") in ("edited - source", "source - reference"):
                    raise InputError("높이차 격자 대신 DTM 또는 DSM 표고 격자를 지정하세요")
                if src.gcps[0] or src.rpcs:
                    raise InputError("지형은 아핀 변환으로 위치가 지정된 격자여야 합니다")
                if src.width*src.height > MAX_CELLS or max(src.width, src.height) > 65_536:
                    raise InputError("격자는 1,600만 칸 이하, 한 변은 최대 65,536칸까지 지원합니다")
                files = _files(src)
                stamps = tuple(map(_stamp, files))
                if stamps[0] != initial:
                    raise InputError("읽는 중 지형 원본이 변경되었습니다")
                z = np.empty((src.height, src.width), dtype=np.float64)
                window = Window(0, 0, src.width, src.height)
                for _, tile in src.block_windows(1):
                    check(cancel)
                    z[tile.toslices()] = _read(src, window, tile)
                if not np.isfinite(z).any() or np.nanmax(z) > 1e6 or np.nanmin(z) < -1e6:
                    raise InputError("표고가 모두 결측이거나 허용 범위(-100만~100만 m)를 벗어났습니다")
                z.flags.writeable = False
                result = cls(path, src.width, src.height, crs, src.transform, z, datum,
                             files, stamps, tuple(hash_file(f, cancel) for f in files))
            result.check()
            return result
        except (OSError, CRSError, RasterioError) as exc:
            raise InputError(f"표고 GeoTIFF를 열 수 없습니다. {path.name}") from exc


def _number(v, name, lo=-1e6, hi=1e6):
    if not isinstance(v, (int, float, np.floating)) or isinstance(v, bool) or not lo <= v <= hi:
        raise InputError(f"{name} 값은 {lo:g}~{hi:g} 범위의 숫자여야 합니다")
    return float(v)


def _points(vertices, dimensions, minimum, maximum):
    if not isinstance(vertices, (tuple, list)) or not minimum <= len(vertices) <= maximum:
        raise InputError(f"꼭짓점 수를 확인하세요. {minimum}~{maximum}개")
    out = []
    for p in vertices:
        if not isinstance(p, (tuple, list)) or len(p) != dimensions:
            raise InputError("꼭짓점은 E,N 순서이며 브레이크라인에는 Z까지 필요합니다")
        out.append(tuple(_number(v, "좌표", -1e10, 1e10) if i < 2 else _number(v, "표고")
                         for i, v in enumerate(p)))
    return tuple(out)


@dataclass(frozen=True)
class Edit:
    kind: str
    vertices: tuple
    value: float = 0.
    width: float = 1.

    def __post_init__(self):
        if self.kind not in ("offset", "flat", "mask", "breakline"):
            raise InputError("지원하는 명령은 offset, flat, mask, breakline입니다")
        line = self.kind == "breakline"
        pts = _points(self.vertices, 3 if line else 2, 2 if line else 3, MAX_VERTICES)
        if not line and pts[0] == pts[-1]:
            pts = pts[:-1]
        xy = [p[:2] for p in pts]
        if len(set(xy)) != len(xy) or len(xy) < (2 if line else 3):
            raise InputError("서로 다른 평면 위치에 꼭짓점을 지정하세요")
        if (line and not LineString(xy).is_simple) or (not line and not Polygon(xy).is_valid):
            raise InputError("교차하거나 면적이 없는 도형입니다")
        object.__setattr__(self, "vertices", pts)
        object.__setattr__(self, "value", _number(self.value, "높이"))
        object.__setattr__(self, "width", _number(self.width, "브레이크라인 반폭", .001, 10000))
        if (self.kind in ("mask", "breakline") and self.value != 0) or (not line and self.width != 1):
            raise InputError("높이는 변위와 평탄화, 반폭은 브레이크라인에만 지정합니다")


@dataclass(frozen=True)
class State:
    edits: tuple[Edit, ...] = ()
    section: tuple | None = None
    step: float = .5
    datum: str = ""
    _origin: str = field(default="", compare=False, repr=False)

    def __post_init__(self):
        if (not isinstance(self.edits, (list, tuple)) or len(self.edits) > MAX_EDITS
                or not all(isinstance(e, Edit) for e in self.edits)
                or sum(len(e.vertices) for e in self.edits) > 100_000):
            raise InputError("편집은 500건, 전체 꼭짓점은 10만 개까지 가능합니다")
        object.__setattr__(self, "edits", tuple(self.edits))
        object.__setattr__(self, "step", _number(self.step, "단면 간격", .001, 10000))
        if not isinstance(self.datum, str) or not self.datum.isprintable() or len(self.datum) > 128:
            raise InputError("표고 기준명은 128자 이내의 한 줄로 지정하세요")
        object.__setattr__(self, "datum", self.datum.strip())
        if self.section is not None:
            pts = _points(self.section, 2, 2, 2)
            if pts[0] == pts[1]:
                raise InputError("단면의 두 점이 같습니다")
            object.__setattr__(self, "section", pts)


def validate_reference(source, reference, datum):
    datum = State(datum=datum).datum
    if reference is not None:
        if datum.casefold() in ("", "미지정", "미확인", "없음", "unknown", "none", "n/a", "-"):
            raise InputError("계획고와 원본에서 공통으로 확인한 표고 기준명을 입력하세요")
        if (reference.crs != source.crs or reference.transform != source.transform
                or reference.z.shape != source.z.shape):
            raise InputError("계획고와 원본의 좌표계, 크기, 격자 위치와 간격이 같아야 합니다")
    for item in (source, reference):
        if item and item.datum and datum and item.datum.casefold() != datum.casefold():
            raise InputError("입력한 표고 기준과 GeoTIFF의 표고 기준이 다릅니다")


def _inside(source, pts):
    west, north = source.xy((0, 0))
    east, south = source.xy((source.width, source.height))
    if not all(west <= e <= east and south <= n <= north for e, n, *_ in pts):
        raise InputError("꼭짓점이 지형 영역 밖입니다")


def _bounds(source, vertices, width):
    xs, ys = zip(*(source.pixel(p[:2]) for p in vertices))
    left, right = max(0, floor(min(xs)-width/source.dx)), min(source.width, ceil(max(xs)+width/source.dx))
    top, bottom = max(0, floor(min(ys)-width/source.dy)), min(source.height, ceil(max(ys)+width/source.dy))
    return left, right, top, bottom


def _tiles(source, vertices, width=0):
    """편집 도형의 외접 직사각형과 해당 격자 중심 좌표를 작은 묶음으로 생성한다."""
    left, right, top, bottom = _bounds(source, vertices, width)
    for r in range(top, bottom, 512):
        for c in range(left, right, 512):
            col = slice(c, min(c+512, right))
            row = slice(r, min(r+512, bottom))
            x, y = source.xy((np.arange(col.start, col.stop)+.5, np.arange(row.start, row.stop)+.5))
            yield (row, col), x[None, :], y[:, None]


def _polygon(source, z, edit, cancel):
    polygon = Polygon(edit.vertices)
    shapely.prepare(polygon)
    hit = False
    for key, x, y in _tiles(source, edit.vertices):
        check(cancel)
        cells = z[key]
        mask = shapely.intersects_xy(polygon, x, y) & np.isfinite(cells)
        if mask.any():
            hit = True
            if edit.kind == "offset":
                cells[mask] += edit.value
                if np.any(np.abs(cells[mask]) > 1e6):
                    raise InputError("변위 적용 후 허용 표고 범위를 벗어났습니다")
            else:
                cells[mask] = edit.value if edit.kind == "flat" else np.nan
    return hit


def _breakline(source, z, edit, cancel):
    # 선분별 수선의 발을 끝점에서 제한한다. 동거리면 먼저 그린 선분을 사용한다.
    left, right, top, bottom = _bounds(source, edit.vertices, edit.width)
    best = np.full((bottom-top, right-left), np.inf)
    hit = False
    for a, b in zip(edit.vertices, edit.vertices[1:]):
        u, v = b[0]-a[0], b[1]-a[1]
        tolerance = 8 * max(ulp(coord) for coord in (*a[:2], *b[:2]))
        if hypot(u, v) <= tolerance:
            raise InputError("브레이크라인의 인접 꼭짓점이 너무 가깝습니다")
        for key, x, y in _tiles(source, (a, b), edit.width):
            check(cancel)
            row, col = key
            local = best[row.start-top:row.stop-top, col.start-left:col.stop-left]
            dx, dy = x-a[0], y-a[1]
            t = np.clip((dx*u + dy*v)/(u*u + v*v), 0, 1)
            d = np.hypot(dx-t*u, dy-t*v)
            mask = (d <= edit.width+tolerance) & (d+tolerance < local) & np.isfinite(z[key])
            if mask.any():
                local[mask] = d[mask]
                z[key][mask] = a[2] + t[mask]*(b[2]-a[2])
                hit = True
    return hit


def apply(source: Source, state: State, cancel=None):
    check(cancel)
    if state._origin and state._origin != evidence.fingerprint(source.identity()):
        raise InputError("편집 기록을 불러온 원본과 일치하지 않습니다")
    validate_reference(source, None, state.datum)
    z = source.z.copy()
    for i, edit in enumerate(state.edits, 1):
        check(cancel)
        _inside(source, edit.vertices)
        process = _breakline if edit.kind == "breakline" else _polygon
        if not process(source, z, edit, cancel):
            raise InputError(f"{i}번째 편집에 포함되는 유효 셀 중심이 없습니다")
    if not np.isfinite(z).any():
        raise InputError("편집 후 유효한 표고가 하나도 남지 않았습니다")
    return z


@dataclass(frozen=True, eq=False)
class Profile:
    distance: np.ndarray
    before: np.ndarray
    after: np.ndarray
    design: np.ndarray
    before_grade: np.ndarray
    after_grade: np.ndarray
    design_grade: np.ndarray
    east: np.ndarray
    north: np.ndarray


def runs(z, grade):
    """표본 사이 결측도 끊은 연속 표본 범위. 각 끝 인덱스는 포함하지 않는다."""
    valid = np.isfinite(z)
    linked = np.isfinite(grade[1:]) & valid[:-1] & valid[1:]
    start = np.flatnonzero(valid & ~np.r_[False, linked])
    stop = np.flatnonzero(valid & ~np.r_[linked, False]) + 1
    return np.column_stack((start, stop))


def _axis(start, end, count, tol, fractions):
    centers = np.clip(start + (end-start)*fractions - .5, 0, count-1)
    nearest = np.rint(centers)
    centers = np.where(abs(centers-nearest) < tol, nearest, centers)
    low = centers.astype(np.int64)
    return low, np.minimum(low+1, count-1), centers-low


def _crossings(start, end, count):
    if start == end:
        return []
    t = (np.arange(count)+.5-start)/(end-start)
    return t[(t > 0) & (t < 1)]


def _sample(z, columns, rows):
    c0, c1, fx = columns
    r0, r1, fy = rows
    values = np.zeros_like(fx)
    for col, wx in ((c0, 1-fx), (c1, fx)):
        for row, wy in ((r0, 1-fy), (r1, fy)):
            # 가중치가 0인 결측 이웃은 셀 중심이나 축상의 표본에 영향을 주지 않는다.
            w = wx * wy
            values += np.where(w > 0, z[row, col]*w, 0.)
    return values


def profile(source: Source, state: State, edited, reference=None, cancel=None):
    """거리별 중심고 이중선형 보간. 구간 전체가 유효해야 두 표본 사이 경사를 표시한다."""
    check(cancel)
    validate_reference(source, reference, state.datum)
    if not state.section:
        raise InputError("단면 시점과 종점을 지정하세요")
    if not isinstance(edited, np.ndarray) or edited.shape != source.z.shape:
        raise InputError("편집 격자와 원본 크기가 다릅니다")
    _inside(source, state.section)
    a, b = state.section
    de, dn = b[0]-a[0], b[1]-a[1]
    length = hypot(de, dn)
    tol = 8 * max(ulp(x) for x in (*a, *b))
    if length <= tol:
        raise InputError("단면의 두 점이 너무 가깝습니다")
    intervals = max(1, ceil((length - max(tol, 8*ulp(length))) / state.step))
    if intervals >= MAX_SAMPLES:
        raise InputError("단면 표본이 10만 개를 넘습니다. 간격을 늘리세요")
    distance = np.r_[np.arange(intervals)*state.step, length]
    fraction = distance/length
    (c0, r0), (c1, r1) = map(source.pixel, state.section)
    # 보간 이웃이 바뀌는 모든 위치로 구간을 나눠 큰 표본 간격 안의 결측도 찾는다.
    split = np.unique(np.r_[fraction, _crossings(c0, c1, source.width),
                            _crossings(r0, r1, source.height)])
    middle = (split[:-1]+split[1:])/2
    owner = np.searchsorted(fraction, split[:-1], side="right")-1
    t = np.r_[fraction, middle]
    columns = _axis(c0, c1, source.width, max(1e-10, tol/source.dx), t)
    rows = _axis(r0, r1, source.height, max(1e-10, tol/source.dy), t)

    def values(z):
        check(cancel)
        if z is None:
            return np.full_like(distance, np.nan), np.full_like(distance, np.nan)
        sampled = _sample(z, columns, rows)
        measured, internal = sampled[:distance.size], sampled[distance.size:]
        grade = np.r_[np.nan, np.diff(measured)/np.diff(distance)*100.]
        grade[1 + owner[~np.isfinite(internal)]] = np.nan
        return measured, grade

    before, bg = values(source.z)
    after, ag = values(edited)
    design, dg = values(reference.z if reference else None)
    if not np.isfinite(after).any():
        raise InputError("단면 위에 편집 후 유효한 표고가 없습니다")
    if reference and not np.any(np.isfinite(after) & np.isfinite(design)):
        raise InputError("계획고와 편집 표고가 함께 유효한 단면 표본이 없습니다")
    return Profile(distance, before, after, design, bg, ag, dg, a[0]+fraction*de, a[1]+fraction*dn)


def _decode(data, origin=""):
    if not isinstance(data, dict) or set(data) - {"edits", "section", "step", "datum"}:
        raise InputError("편집 지시서의 항목을 확인하세요")
    edits = data.get("edits", [])
    if not isinstance(edits, list) or len(edits) > MAX_EDITS:
        raise InputError("edits 항목은 500건 이하의 목록이어야 합니다")
    result = []
    for entry in edits:
        if (not isinstance(entry, dict) or not {"kind", "vertices"} <= entry.keys()
                or set(entry) - {"kind", "vertices", "value", "width"}):
            raise InputError("편집 명령의 kind, vertices 및 옵션을 확인하세요")
        if entry["kind"] in ("offset", "flat") and "value" not in entry:
            raise InputError("높이 증감과 평탄화에는 value 값을 지정하세요")
        result.append(Edit(**entry))
    return State(**{**data, "edits": tuple(result)}, _origin=origin)


def read_plan(path: Path) -> State:
    return _decode(evidence.read_record(Path(path)))


def _inputs(source, reference):
    return {k: item.identity() for k, item in (("source", source), ("reference", reference)) if item}


def load(source: Source, path: Path, reference=None) -> State:
    source.check()
    if reference:
        reference.check()
    data = evidence.read_record(Path(path))
    if data.pop("record_sha256", "") != evidence.fingerprint(data) or data.get("format") != "KPG-surface-1":
        raise InputError("편집 기록이 손상되었거나 형식이 다릅니다")
    if data.get("inputs") != _inputs(source, reference):
        raise InputError("저장한 원본 또는 계획고와 일치하지 않습니다")
    state = _decode(data.get("state"), evidence.fingerprint(source.identity()))
    validate_reference(source, reference, state.datum)
    for edit in state.edits:
        _inside(source, edit.vertices)
    if state.section:
        _inside(source, state.section)
    return state


def _save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def write_result(folder, source: Source, state: State, reference=None, cancel=None) -> dict:
    """실행기가 만든 빈 임시 폴더에만 쓴다. 공개와 오류 시 정리는 실행기가 담당한다."""
    from .surface_output import write_outputs

    check(cancel)
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("빈 결과 폴더가 필요합니다")
    source.check()
    if reference:
        reference.check()
    validate_reference(source, reference, state.datum)
    if not state.edits and not state.section:
        raise InputError("영역 편집, 브레이크라인 또는 단면을 하나 이상 지정하세요")
    z = apply(source, state, cancel=cancel)
    section = profile(source, state, z, reference, cancel) if state.section else None
    summary = write_outputs(folder, source, state, z, section, cancel)
    contents = asdict(state)
    contents.pop("_origin")
    data = dict(format="KPG-surface-1", inputs=_inputs(source, reference), state=contents)
    data["record_sha256"] = evidence.fingerprint(data)
    _save(folder / "surface.json", data)
    source.check()
    if reference:
        reference.check()
    check(cancel)
    return summary


def export(source: Source, state: State, parent_folder: Path, *, reference=None, cancel=None) -> Path:
    """원본 확인과 산출물 해시가 끝나면 새 결과 폴더를 공개한다."""
    check(cancel)
    now = datetime.now(timezone.utc)
    parent = Path(parent_folder).resolve()
    parent.mkdir(parents=True, exist_ok=True)
    output = parent / f"surface-edit-{now:%Y%m%d-%H%M%S}-{uuid4().hex[:10]}"
    inputs = _inputs(source, reference)
    with TemporaryDirectory(dir=parent, prefix=".kpg-") as work:
        folder = Path(work) / "result"
        folder.mkdir()
        summary = write_result(folder, source, state, reference, cancel)
        _save(folder / "settings.json", dict(format="KPG-settings-1", command="surface-edit",
                                             options=dict(step=state.step)))
        options = dict(step=state.step, datum=state.datum)
        evidence.seal(folder, dict(format="KPG-result-1", command="surface-edit", version=__version__,
                                   utc=now.isoformat(), inputs=inputs, options=options, summary=summary), cancel)
        source.check()
        if reference:
            reference.check()
        check(cancel)
        if output.exists():
            raise InputError("결과 폴더가 이미 있습니다")
        folder.rename(output)
    return output
