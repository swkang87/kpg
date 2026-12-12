"""LAS/LAZ의 정수 좌표를 그대로 보관하는 화면 조회용 공간 색인."""
from collections import OrderedDict
from concurrent.futures import CancelledError
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
from threading import Lock
import zlib

import laspy
import numpy as np

from .config import InputError
from .report import sha256 as file_digest


OVERVIEW = 450_000
PAGE = 32_768
BLOCK = 256
QUERY_CACHE_BYTES = 32 * 1024**2
VERSION = 2
RECORD = np.dtype([("xyz", "<i4", 3), ("rgb", "<u2", 3),
                   ("classification", "u1"), ("id", "<u8")])
PAGE_INFO = np.dtype([("size", "<u4"), ("low", "<i4", 3), ("high", "<i4", 3)])


@dataclass
class Batch:
    xyz: np.ndarray
    rgb: np.ndarray | None
    ids: np.ndarray
    classification: np.ndarray

    def __len__(self):
        return len(self.ids)


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("점군 색인 작업을 중단했습니다")


def cache_root():
    custom = os.environ.get("KPG_CLOUD_CACHE")
    if custom:
        return Path(custom)
    base = os.environ.get("LOCALAPPDATA" if os.name == "nt" else "XDG_CACHE_HOME")
    return (Path(base) if base else Path.home() / ".cache") / "KPG" / "cloud"


def _stamp(path):
    try:
        info = path.lstat()
    except OSError as exc:
        raise InputError(f"점군 원본을 확인할 수 없습니다. {path} ({exc})") from exc
    if not stat.S_ISREG(info.st_mode):
        raise InputError(f"링크가 아닌 일반 점군 파일이 필요합니다. {path}")
    return info.st_size, info.st_mtime_ns, info.st_dev, info.st_ino, info.st_ctime_ns


def hash_file(path, cancel=None):
    _check(cancel)
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            _check(cancel)
            digest.update(block)
    _check(cancel)
    return digest.hexdigest()


class SourceHash:
    """한 번 열 때만 프로젝트 대조와 공간 색인이 공유한다. 저장된 해시값을 입력받지 않는다."""
    def __init__(self, path):
        self.path = path.absolute()
        self.stamp = _stamp(self.path)
        self._digest = None

    def check(self, path):
        if self.path != path.absolute() or self.stamp != _stamp(path):
            raise InputError("점군 파일이 변경됐습니다. 원본을 다시 여세요")

    def get(self, path, cancel=None):
        _check(cancel)
        self.check(path)
        if self._digest is None:
            digest = hash_file(path, cancel)
            self.check(path)
            self._digest = digest
        return self._digest


def _crs(header):
    crs = header.parse_crs()
    if crs is None:
        return "미지정"
    if crs.is_geographic or crs.is_geocentric or (crs.is_vertical and not crs.is_compound) or any(
            axis.unit_conversion_factor != 1 for axis in crs.axis_info):
        raise InputError("점군을 미터 단위의 투영 좌표계로 변환한 뒤 열어 주세요")
    epsg = crs.to_epsg()
    return f"EPSG:{epsg}" if epsg else crs.name


def _checksum(meta):
    return sha256(json.dumps(meta, sort_keys=True).encode("utf-8")).hexdigest()


def sample_indices(count, limit):
    edges = np.linspace(0, count, min(count, limit) + 1, dtype=np.int64)
    return np.random.default_rng(0).integers(edges[:-1], edges[1:])


def _records(reader, cancel):
    start = 0
    rgb = {"red", "green", "blue"}.issubset(reader.header.point_format.dimension_names)
    for points in reader.chunk_iterator(300_000):
        _check(cancel)
        records = np.zeros(len(points), dtype=RECORD)
        for i, coord in enumerate(("X", "Y", "Z")):
            records["xyz"][:, i] = points[coord]
        if rgb:
            for i, channel in enumerate(("red", "green", "blue")):
                records["rgb"][:, i] = points[channel]
        records["classification"] = points.classification
        records["id"] = np.arange(start, start + len(points), dtype=np.uint64)
        yield records
        start += len(records)
    if start != reader.header.point_count:
        raise InputError(f"점군 파일이 잘렸습니다. 머리글 {reader.header.point_count}점, 실제 {start}점")


def _split(records, scales):
    """가장 긴 실제 좌표축에서 중앙값으로 나눠 작은 3차원 페이지를 만든다."""
    xyz = records["xyz"]
    low, high = xyz.min(axis=0), xyz.max(axis=0)
    if len(records) <= PAGE:
        yield records, low, high
        return
    axis = np.argmax((high.astype(np.float64) - low) * scales)
    mid = len(records) // 2
    order = np.argpartition(xyz[:, axis], mid)
    yield from _split(records[order[:mid]], scales)
    yield from _split(records[order[mid:]], scales)


def _scatter(reader, stage, cancel, log):
    """첫 통과에서 최대 256개 구획으로 분배한다. LAS 저장 순서에 의존하지 않는다."""
    header = reader.header
    n = header.point_count
    side = max(1, min(16, int(np.ceil(np.sqrt(n / 500_000)))))
    origin = header.mins[:2]
    span = np.maximum(header.maxs[:2] - origin, header.scales[:2])
    selected = sample_indices(n, OVERVIEW)
    preview = np.empty(len(selected), dtype=RECORD)
    start = color_max = delivered = 0
    for rows in _records(reader, cancel):
        end = start + len(rows)
        a, b = selected.searchsorted((start, end))
        preview[a:b] = rows[selected[a:b] - start]
        color_max = max(color_max, int(rows["rgb"].max()))
        xy = rows["xyz"][:, :2] * header.scales[:2] + header.offsets[:2]
        ij = np.clip((xy - origin) / span * side, 0, side - 1).astype(int)
        groups = ij[:, 0] + ij[:, 1] * side
        order = np.argsort(groups, kind="stable")
        offsets = np.r_[0, np.bincount(groups, minlength=side * side).cumsum()]
        for i in np.flatnonzero(np.diff(offsets)):
            with (stage / f"{i}.part").open("ab") as handle:
                handle.write(rows[order[offsets[i]:offsets[i+1]]].tobytes())
        start = end
        if start * 10 // n > delivered:
            delivered = start * 10 // n
            log(f"원본 점군 읽기   {start:,} / {n:,}점")
    preview.tofile(stage / "overview")
    return color_max


def _build(reader, stage, cancel, log):
    color_max = _scatter(reader, stage, cancel, log)
    info = []
    rng = np.random.default_rng(721)
    delivered = total = 0
    n = reader.header.point_count
    with (stage / "points").open("wb") as out, (stage / "checks").open("wb") as hashes:
        for part in sorted(stage.glob("*.part")):
            with part.open("rb") as stream:
                while True:
                    _check(cancel)
                    rows = np.fromfile(stream, dtype=RECORD, count=16 * PAGE)
                    if not len(rows):
                        break
                    for group, low, high in _split(rows, reader.header.scales):
                        _check(cancel)
                        # 매 단계에서 앞부분을 더 읽어도 이미 본 점의 순서와 번호는 유지된다.
                        page = group[rng.permutation(len(group))]
                        data = memoryview(page).cast("B")
                        out.write(data)
                        step = BLOCK * RECORD.itemsize
                        checks = [zlib.crc32(data[i:i+step]) for i in range(0, len(data), step)]
                        hashes.write(np.asarray(checks, dtype="<u4").tobytes())
                        info.append((len(page), low, high))
                        total += len(page)
                    if total * 10 // n > delivered:
                        delivered = total * 10 // n
                        log(f"공간 색인 구성   {total:,} / {n:,}점")
            part.unlink()
    if total != n:
        raise InputError("공간 색인의 점 수와 원본이 다릅니다")
    np.array(info, dtype=PAGE_INFO).tofile(stage / "pages")
    return color_max


class PointIndex:
    """열린 파일을 공유하지 않는다. 화면 갱신과 원본 선택을 동시에 실행할 수 있다."""
    def __init__(self, source_hash, header):
        self.path = source_hash.path
        self.source_hash = source_hash
        self.count = int(header.point_count)
        self.crs = _crs(header)
        self._scales = np.array(header.scales, dtype=np.float64)
        self._offsets = np.array(header.offsets, dtype=np.float64)
        if (not np.isfinite([self._scales, self._offsets, header.mins, header.maxs]).all()
                or (self._scales <= 0).any()):
            raise InputError("점군의 좌표 범위와 저장 단위를 확인하세요")
        self.folder = None
        self.reused = False
        self._recent = OrderedDict()
        self._recent_bytes = 0
        self._lock = Lock()

    def _decode(self, rows):
        coords = rows["xyz"].astype(np.float64)
        coords *= self._scales
        coords += self._offsets
        rgb = None
        if self._color:
            rgb = (rows["rgb"] >> (8 if self._color > 255 else 0)).astype(np.uint8)
        return Batch(coords, rgb, rows["id"].copy(), rows["classification"].copy())

    def _in_memory(self, reader, cancel):
        rows = np.concatenate(list(_records(reader, cancel)))
        self._color = int(rows["rgb"].max())
        self.overview = self._decode(rows)
        xyz = self.overview.xyz
        self.bounds = np.array([[xyz.min(axis=0), xyz.max(axis=0)]])
        self.sizes = np.array([self.count], dtype=np.int64)

    def _open(self, folder, digest):
        self.folder = folder
        try:
            meta = json.loads((folder / "index.json").read_text(encoding="utf-8"))
            if not isinstance(meta, dict) or meta.pop("checksum") != _checksum(meta):
                raise ValueError
            if (meta["version"] != VERSION or meta["source"] != digest or meta["count"] != self.count
                    or (folder / "points").stat().st_size != self.count * RECORD.itemsize
                    or (folder / "overview").stat().st_size != min(self.count, OVERVIEW) * RECORD.itemsize):
                raise ValueError
            for key in ("pages", "checks", "overview"):
                if file_digest(folder / key) != meta[key]:
                    raise ValueError
            self._color = meta["color_max"]
            pages = np.fromfile(folder / "pages", dtype=PAGE_INFO)
            self.sizes = pages["size"].astype(np.int64)
            if (self.sizes.sum() != self.count or (self.sizes < 1).any() or (self.sizes > PAGE).any()
                    or (pages["low"] > pages["high"]).any() or type(self._color) is not int
                    or not 0 <= self._color <= 65535):
                raise ValueError
            self._start = np.r_[0, self.sizes.cumsum()]
            self._check_start = np.r_[0, ((self.sizes + BLOCK - 1) // BLOCK).cumsum()]
            self._crc = np.fromfile(folder / "checks", dtype="<u4")
            if len(self._crc) != self._check_start[-1]:
                raise ValueError
            self.bounds = np.stack([pages["low"], pages["high"]], axis=1) * self._scales + self._offsets
            self.overview = self._decode(np.fromfile(folder / "overview", dtype=RECORD))
        except (ValueError, KeyError, TypeError, OSError) as exc:
            raise self._corrupt() from exc

    def _corrupt(self):
        return InputError(f"점군 색인이 손상됐습니다. KPG 종료 후 이 캐시 폴더를 지우고 다시 여세요. {self.folder}")

    def check_source(self):
        self.source_hash.check(self.path)

    def read(self, i, limit=None):
        size = int(self.sizes[i])
        n = size if limit is None else min(size, int(limit))
        if n < 0 or i < 0:
            raise ValueError("페이지 또는 점 수가 올바르지 않습니다")
        if self.folder is None:
            b = self.overview
            return Batch(b.xyz[:n], b.rgb[:n] if b.rgb is not None else None, b.ids[:n], b.classification[:n])
        with (self.folder / "points").open("rb", buffering=0) as stream:
            data = self._blocks(stream, i, 0, (n + BLOCK - 1) // BLOCK)
        return self._decode(np.frombuffer(data, dtype=RECORD, count=n))

    def _blocks(self, stream, page, start, end):
        """요청 범위를 포함하는 블록 전체를 읽어 마지막 부분 블록까지 검증한다."""
        first = start * BLOCK
        length = (min(int(self.sizes[page]), end * BLOCK) - first) * RECORD.itemsize
        stream.seek((int(self._start[page]) + first) * RECORD.itemsize)
        raw = stream.read(length)
        data = memoryview(raw)
        if len(data) != length:
            raise self._corrupt()
        offset = int(self._check_start[page]) + start
        step = BLOCK * RECORD.itemsize
        for j in range(end - start):
            if zlib.crc32(data[j*step:(j+1)*step]) != self._crc[offset+j]:
                raise self._corrupt()
        return raw

    def _range(self, stream, stamp, page, start, end):
        """표본을 늘릴 때 앞의 점은 다시 읽거나 복원하지 않는다. 저장 단위는 불변 bytes다."""
        key = stamp, page
        left, right = start // BLOCK, (end + BLOCK - 1) // BLOCK
        with self._lock:
            cached = self._recent.get(key)
            if cached:
                self._recent.move_to_end(key)
        if cached and cached[0] <= left <= cached[1]:
            left, have, raw = cached
        else:
            have, raw = left, b""
        if have < right:
            raw += self._blocks(stream, page, have, right)
            with self._lock:
                old = self._recent.pop(key, None)
                if old:
                    self._recent_bytes -= len(old[2])
                self._recent[key] = left, right, raw
                self._recent_bytes += len(raw)
                while self._recent_bytes > QUERY_CACHE_BYTES:
                    _, (_, _, evicted) = self._recent.popitem(last=False)
                    self._recent_bytes -= len(evicted)
        offset = (start - left * BLOCK) * RECORD.itemsize
        return self._decode(np.frombuffer(raw, dtype=RECORD, offset=offset, count=end - start))

    @contextmanager
    def query_reader(self):
        """조회 하나에 전용 파일 하나를 쓴다. 다른 스레드와 파일 위치를 공유하지 않는다."""
        self.check_source()
        if self.folder is None:
            b = self.overview
            yield lambda i, a, z: Batch(b.xyz[a:z], b.rgb[a:z] if b.rgb is not None else None,
                                        b.ids[a:z], b.classification[a:z])
        else:
            path = self.folder / "points"
            stamp = _stamp(path)
            if stamp[0] != self.count * RECORD.itemsize:
                raise self._corrupt()
            with path.open("rb", buffering=0) as stream:
                yield lambda i, a, z: self._range(stream, stamp, i, a, z)
            if _stamp(path) != stamp:
                raise self._corrupt()
        self.check_source()


def open_index(path: Path, cache_dir=None, *, memory_limit=0, cancel=None, log=lambda line: None,
               source_hash: SourceHash | None = None):
    """작은 자료는 선택적으로 메모리에서 열고, 큰 자료는 원본 SHA-256별 캐시를 재사용한다."""
    path = Path(path).absolute()
    _check(cancel)
    if path.suffix.lower() not in (".las", ".laz") or not path.is_file() or path.is_symlink():
        raise InputError(f"LAS 또는 LAZ 원본을 선택하세요. {path}")
    if source_hash is None:
        source_hash = SourceHash(path)
    else:
        source_hash.check(path)
    try:
        with laspy.open(path) as reader:
            if not reader.header.point_count:
                raise InputError("점군이 비어 있습니다")
            index = PointIndex(source_hash, reader.header)
            if index.count <= min(memory_limit, OVERVIEW):
                index._in_memory(reader, cancel)
            else:
                root = Path(cache_dir or cache_root()).absolute()
                log("점군 원본 확인 중")
                digest = source_hash.get(path, cancel)
                folder = root / f"v{VERSION}-{digest}"
                index.reused = folder.is_dir()
                if not index.reused:
                    root.mkdir(parents=True, exist_ok=True)
                    required = index.count * RECORD.itemsize * 2 + 32 * 1024**2
                    if shutil.disk_usage(root).free < required:
                        raise InputError(f"점군 색인용 여유 공간이 부족합니다. 약 {required/1024**3:.2f} GiB 필요. {root}")
                    with tempfile.TemporaryDirectory(dir=root, prefix=".building-") as tmp:
                        stage = Path(tmp) / "data"
                        stage.mkdir()
                        color = _build(reader, stage, cancel, log)
                        _check(cancel)
                        index.check_source()
                        meta = {key: file_digest(stage / key) for key in ("pages", "checks", "overview")}
                        meta.update(version=VERSION, source=digest, count=index.count, color_max=color)
                        meta["checksum"] = _checksum(meta)
                        (stage / "index.json").write_text(json.dumps(meta), encoding="utf-8")
                        try:
                            stage.rename(folder)
                        except OSError:
                            if not folder.is_dir():  # 같은 원본을 다른 창에서 먼저 완성한 경우에만 허용
                                raise
                index._open(folder, digest)
            if not np.isfinite(index.bounds).all():
                raise InputError("점군 좌표에 유효하지 않은 값이 있습니다")
            index.check_source()
            _check(cancel)
            return index
    except (InputError, CancelledError):
        raise
    except Exception as exc:
        raise InputError(f"점군을 읽지 못했습니다. {path.name} ({exc})") from exc
