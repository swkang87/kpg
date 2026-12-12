"""ODX 프로젝트의 촬영 중복 추정과 원본 점군·정사사진의 빈 곳을 함께 검토한다."""
from math import floor
from pathlib import Path

import laspy
import numpy as np
from pyproj import CRS
from pyproj.exceptions import ProjError
import rasterio
from rasterio.errors import RasterioError
from rasterio.transform import from_origin
from rasterio.windows import Window
from scipy import ndimage

from .cloud_index import hash_file
from .config import InputError
from .coverage_camera import check, inspect
from .coverage_maps import render
from .engine import CLOUD, ORTHO
from .report import write_csv
from .terrain import _crs


NODATA = -9999.
PHOTO_FIELDS = ("image", "status", "easting_m", "northing_m", "height_m", "heading_deg", "tilt_deg",
                "evidence", "file_status", "projection")
CELL_FIELDS = ("row", "col", "easting_m", "northing_m", "views", "points", "density", "flags", "area_id")
AREA_FIELDS = ("area_id", "cells", "area_m2", "easting_m", "northing_m", "min_views", "min_density",
               "empty_cells", "ortho_holes", "reason")
REASONS = ((1, "추정 중복 부족"), (2, "점군 저밀도"), (4, "점군 공백"), (8, "정사사진 내부 공백"))


def _inputs(source):
    files = {}
    for name in (CLOUD, ORTHO, str(ORTHO)+".msk", str(ORTHO)+".ovr", "log.json",
                 "opensfm/reconstruction.topocentric.json", "opensfm/reconstruction.json",
                 "opensfm/stats/stats.json", "opensfm/image_list.txt", "images"):
        path = source / name
        if path.resolve() != path or path.is_symlink():
            raise InputError(f"링크가 아닌 프로젝트 원본을 선택하세요. {name}")
        if not path.exists():
            if name in (CLOUD, ORTHO):
                raise InputError(f"밀집 점군과 정사사진이 필요합니다. 파일 없음 {name}")
            continue
        if not (path.is_dir() if name == "images" else path.is_file()):
            raise InputError(f"처리 폴더의 입력 형식이 다릅니다. {name}")
        st = path.stat()
        files[path] = st.st_size, st.st_mtime_ns, st.st_ino
    return files


def _mask(path, cell, warnings):
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="TRUE", GDAL_PAM_ENABLED="NO"), \
            rasterio.open(path, driver="GTiff") as src:
        crs = CRS(src.crs) if src.crs else None
        t = src.transform
        if (not crs or not crs.is_projected or len(crs.axis_info) != 2
                or {a.direction for a in crs.axis_info} != {"east", "north"}
                or any(a.unit_conversion_factor != 1 for a in crs.axis_info)
                or not np.isfinite(t).all() or t.b or t.d or t.a <= 0 or t.e >= 0):
            raise InputError("정사사진은 북쪽이 위인 미터 단위 투영 좌표계여야 합니다")
        cols, rows = floor(src.width * t.a / cell + 1e-9), floor(-src.height * t.e / cell + 1e-9)
        if min(cols, rows) < 1:
            raise InputError("정사사진보다 격자가 큽니다. 격자 간격을 줄이세요")
        if cols*rows > 1_000_000 or max(cols, rows) > 65536:
            raise InputError("격자는 전체 100만 칸, 한 변 65,536칸 이내여야 합니다. 격자 간격을 늘리세요")
        w, h = cols*cell/t.a, rows*cell/(-t.e)
        x, y = (src.width-w)/2, (src.height-h)/2
        transform = from_origin(t.c+x*t.a, t.f+y*t.e, cell, cell)
        if all(rasterio.enums.MaskFlags.all_valid in item for item in src.mask_flag_enums):
            warnings.append("정사사진의 유효 마스크가 없어 직사각형 전체를 검사했습니다")
        # 완전한 격자만 중앙 정렬해 잘라 낸 뒤 각 중심에서 최근접 유효 마스크를 읽는다.
        mask = src.dataset_mask(window=Window(x, y, w, h), out_shape=(rows, cols)) > 0
    if not mask.any():
        raise InputError("정사사진 유효 범위에 격자 중심이 없습니다. 마스크와 격자 간격을 확인하세요")
    domain = ndimage.binary_fill_holes(mask, structure=np.ones((3, 3)))
    return crs, transform, domain, domain & ~mask


def _points(path, crs, t, domain, summary, cancel):
    counts = np.zeros(domain.shape, np.int64)
    zsum = np.zeros_like(counts, dtype=float)
    total = withheld = 0
    with laspy.open(path) as cloud:
        h = cloud.header
        if not _crs(h).to_2d().equals(crs, ignore_axis_order=True):
            raise InputError("점군과 정사사진의 투영 좌표계가 다릅니다")
        if (not np.isfinite([h.scales, h.offsets, h.mins, h.maxs]).all() or (h.mins > h.maxs).any()
                or (h.scales <= 0).any()):
            raise InputError("점군의 좌표 범위와 저장 단위를 확인하세요")
        eps = np.spacing(np.maximum(1., np.maximum(np.abs(h.mins), np.abs(h.maxs)))) * 8
        for points in cloud.chunk_iterator(300_000):
            check(cancel)
            xyz = np.array([points.x, points.y, points.z])
            if (not np.isfinite(xyz).all() or (xyz.min(axis=1) < h.mins - eps).any()
                    or (xyz.max(axis=1) > h.maxs + eps).any()):
                raise InputError("점군의 실제 좌표가 머리글 범위를 벗어납니다")
            total += len(points)
            usable = np.asarray(points.withheld) == 0
            withheld += len(points) - int(usable.sum())
            x, y, z = xyz
            col = np.floor((x - t.c + eps[0])/t.a)
            row = np.floor((t.f - y + eps[1])/t.a)
            use = usable & (col >= 0) & (row >= 0) & (col < domain.shape[1]) & (row < domain.shape[0])
            idx = row[use].astype(int), col[use].astype(int)
            np.add.at(counts, idx, 1)
            np.add.at(zsum, idx, z[use])
        if total != h.point_count:
            raise InputError("점군이 잘렸거나 실제 점 수와 머리글 점 수가 다릅니다")
    known = (counts > 0) & domain
    if not known.any():
        raise InputError("점군과 정사사진의 검사 범위가 겹치지 않습니다")
    zsum[known] /= counts[known]
    fallback = float(np.median(zsum[known]))
    zsum[~known] = fallback
    summary.update(points=total, withheld_points=withheld, in_grid_points=int(counts[domain].sum()),
                   fallback_height_m=fallback)
    return counts, zsum


def _areas(labels, n, flags, density, views, t):
    """취약 영역 안에서 무게중심과 가장 가까운 칸을 대표점으로 선택한다."""
    r, c = np.nonzero(labels)
    k = labels[r, c]
    count = np.bincount(k, minlength=n+1)
    distance = sum((v - np.bincount(k, weights=v)[k]/count[k])**2 for v in (r, c))
    order = np.lexsort((distance, k))
    first = order[np.cumsum(count[:-1])]
    problems = np.zeros(n+1, dtype=np.uint8)
    np.bitwise_or.at(problems, k, flags[r, c])
    mins = np.full((2, n+1), np.inf)
    np.minimum.at(mins[0], k, density[r, c])
    np.minimum.at(mins[1], k, views[r, c])
    empty, holes = (np.bincount(k[(flags[r, c] & bit) != 0], minlength=n+1) for bit in (4, 8))
    for label in np.argsort(-count[1:], kind="stable") + 1:
        i = first[label-1]
        east, north = t.c+(c[i]+.5)*t.a, t.f+(r[i]+.5)*t.e
        reason = " / ".join(text for bit, text in REASONS if problems[label] & bit)
        yield dict(area_id=label, cells=count[label], area_m2=count[label]*t.a**2, easting_m=east,
                   northing_m=north, min_views=int(mins[1, label]) if mins[1, label] >= 0 else None,
                   min_density=mins[0, label], empty_cells=empty[label], ortho_holes=holes[label], reason=reason)


def _table(path, fields, rows, cancel):
    def safe():
        for i, row in enumerate(rows):
            if i % 1000 == 0:
                check(cancel)
            if i >= 1_000_000:
                raise InputError(f"{path.name} 표의 100만 행 한도를 넘습니다")
            yield {k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                   for k, v in row.items()}
    write_csv(path, fields, safe())


def _build(source, folder, cell, min_views, min_density, cancel):
    before = _inputs(source)
    summary = dict(cell=cell, min_views=min_views, min_density=min_density, warnings=[], preview="review.png")
    crs, t, domain, holes = _mask(source / ORTHO, cell, summary["warnings"])
    counts, heights = _points(source / CLOUD, crs, t, domain, summary, cancel)
    r, c = np.nonzero(domain)
    x, y = t.c + (c+.5)*cell, t.f - (r+.5)*cell
    photos, evidence, overlap = inspect(source, crs, (x, y, heights[domain]), summary, cancel)
    check(cancel)
    views = np.full(domain.shape, int(NODATA), dtype=np.int32)
    if overlap is not None:
        views[domain] = overlap
    density = counts / cell**2
    flags = ((views >= 0) & (views < min_views)).astype(np.uint8)
    flags[(counts > 0) & (density < min_density)] |= 2
    flags[counts == 0] |= 4
    flags[holes] |= 8
    flags[~domain] = 0
    labels, n = ndimage.label(flags > 0)
    weak = int(np.count_nonzero(flags))
    epsg = crs.to_epsg()
    summary.update(crs=f"EPSG:{epsg}" if epsg else crs.name, width=domain.shape[1], height=domain.shape[0], cells=len(r),
                   empty_cells=int(np.count_nonzero(flags & 4)), weak_cells=weak, areas=n,
                   low_views=int(np.count_nonzero(flags & 1)) if overlap is not None else None,
                   low_density=int(np.count_nonzero(flags & 2)), ortho_holes=int(holes.sum()),
                   median_density=float(np.median(density[domain])), estimated=overlap is not None,
                   assessment=f"재촬영 검토 {n}구역" if n else "격자 취약 신호 없음")
    if not summary["estimated"]:
        summary["assessment"] += " (중복도 미산정)"
    with rasterio.open(folder / "coverage.tif", "w", driver="GTiff", dtype="float32", nodata=NODATA,
                       width=domain.shape[1], height=domain.shape[0], transform=t, crs=crs, count=4,
                       compress="deflate") as ds:
        for i, (name, values) in enumerate((("estimated_views", views), ("density_per_m2", density),
                                             ("review_flags", flags), ("area_id", labels)), 1):
            ds.write(np.where(domain, values, NODATA).astype("float32"), i)
            ds.set_band_description(i, name)
    _table(folder / "photos.csv", PHOTO_FIELDS, photos, cancel)
    _table(folder / "evidence.csv", ("source", "image", "message"), evidence, cancel)
    _table(folder / "areas.csv", AREA_FIELDS, _areas(labels, n, flags, density, views, t), cancel)
    cells = (dict(row=j, col=i, easting_m=e, northing_m=north, views=views[j, i] if overlap is not None else None,
                  points=counts[j, i], density=density[j, i], flags=flags[j, i], area_id=labels[j, i])
             for j, i, e, north in zip(r, c, x, y))
    _table(folder / "cells.csv", CELL_FIELDS, cells, cancel)
    render(folder, t, domain, views, density, flags, photos, summary, cancel)
    summary["input_files"] = {p.relative_to(source).as_posix(): hash_file(p, cancel) for p in before if p.is_file()}
    if before != _inputs(source):
        raise InputError("검수 도중 ODX 프로젝트가 변경됐습니다")
    return summary


def build(source: Path, folder: Path, *, cell=2., min_views=3, min_density=20., cancel=None) -> dict:
    """공통 현장 작업 실행기가 제공한 새 빈 폴더에 검수 결과를 저장한다."""
    check(cancel)
    if (type(cell) not in (int, float) or not .1 <= cell <= 100 or type(min_views) is not int
            or not 1 <= min_views <= 100 or type(min_density) not in (int, float)
            or not 0 <= min_density <= 1_000_000):
        raise InputError("격자 0.1~100 m, 중복 1~100장, 밀도 0~1,000,000점/m² 범위를 확인하세요")
    if (source.is_symlink() or not source.is_dir() or not folder.is_dir() or folder.is_symlink()
            or any(folder.iterdir()) or folder.resolve().is_relative_to(source.resolve())):
        raise InputError("ODX 프로젝트와 프로젝트 밖의 새 빈 검수 폴더를 선택하세요")
    try:
        return _build(source.resolve(), folder, float(cell), min_views, float(min_density), cancel)
    except InputError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, OSError, ProjError,
            RasterioError, laspy.errors.LaspyException) as exc:
        raise InputError(f"ODX 정렬 기록, 정사사진과 점군을 확인하세요. {exc}") from exc
