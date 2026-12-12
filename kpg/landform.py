"""원지형 경사·음영, D8 누적 기여면적과 최소 월류 표고 기준 함몰 깊이."""
from collections import deque
from contextlib import ExitStack, contextmanager
from heapq import heappop, heappush
from math import cos, hypot, radians, sin
from numbers import Real
from pathlib import Path
import shutil

import numpy as np
import rasterio
from scipy import ndimage

from .config import InputError
from .earthwork_sections import check
from .surface_model import Source


# 동쪽부터 시계 방향이다. 동률이면 먼저 나온 방향을 쓴다.
D8 = ((0, 1), (1, 1), (1, 0), (1, -1), (0, -1), (-1, -1), (-1, 0), (-1, 1))
CODES = "1 E, 2 SE, 4 S, 8 SW, 16 W, 32 NW, 64 N, 128 NE, 0 stop, 255 NoData"
BANDS = {
    "slope": ("degree", "Slope angle"),
    "aspect": ("degree", "Downhill aspect clockwise from grid north, flat undefined"),
    "hillshade": ("1", "Illumination 0-255"),
    "flow_direction": ("1", "D8 steepest positive descent, " + CODES),
    "flow_area": ("m2", "D8 contributing area including the cell itself"),
    "depression": ("m", "Minimum spill depth, open raster and NoData boundaries"),
}


@contextmanager
def _writer(folder, src, name, **tags):
    code = name == "flow_direction"
    with rasterio.open(folder / (name + ".tif"), "w", driver="GTiff", width=src.width, height=src.height,
                       crs=src.crs, transform=src.transform, count=1, tiled=True, compress="deflate",
                       blockxsize=256, blockysize=256, dtype="uint8" if code else "float64",
                       nodata=255 if code else np.nan, predictor=2 if code else 3) as ds:
        ds.set_band_unit(1, BANDS[name][0])
        ds.set_band_description(1, BANDS[name][1])
        ds.update_tags(kpg_landform=name, **tags)
        yield ds


def _gradient(before, center, after, step):
    """양옆이 모두 있으면 중앙차분, 한쪽만 있으면 그쪽 단측차분이다."""
    return np.where(np.isfinite(before) & np.isfinite(after), (after-before)/(2*step),
                    np.where(np.isfinite(before), (center-before)/step, (after-center)/step))


def _light(azimuth, altitude):
    a, b = radians(azimuth), radians(altitude)
    return sin(a)*cos(b), cos(a)*cos(b), sin(b)


def _relief(block, dx, dy, light):
    z = block[1:-1, 1:-1]
    east = _gradient(block[1:-1, :-2], z, block[1:-1, 2:], dx)
    south = _gradient(block[:-2, 1:-1], z, block[2:, 1:-1], dy)
    east[~np.isfinite(z)] = np.nan
    steep = np.hypot(east, south)
    slope = np.degrees(np.arctan(steep))
    aspect = np.degrees(np.arctan2(-east, south)) % 360.
    aspect[steep == 0] = np.nan
    aspect[aspect == 360] = 0.
    le, ln, lz = light
    shade = 255 * np.clip((-east*le + south*ln + lz) / np.hypot(1., steep), 0., 1.)
    return slope, aspect, shade


def _direction(block, dx, dy):
    """결측이나 외부로 임의 유출시키지 않는다. 정지점과 결측은 0과 255로 구분한다."""
    z = block[1:-1, 1:-1]
    h, w = z.shape
    direction = np.zeros(z.shape, dtype=np.uint8)
    steepest = np.zeros_like(z)
    for i, (dr, dc) in enumerate(D8):
        neighbor = block[1+dr:1+dr+h, 1+dc:1+dc+w]
        drop = (z-neighbor) / hypot(dc*dx, dr*dy)
        wins = drop > steepest
        direction[wins] = 1 << i
        steepest[wins] = drop[wins]
    direction[~np.isfinite(z)] = 255
    return direction


def _tiles(src, folder, azimuth, altitude, stats, cancel):
    light = _light(azimuth, altitude)
    direction = np.empty(src.z.shape, dtype=np.uint8)
    samples = flat = 0
    total = peak = 0.
    with ExitStack() as stack:
        outs = [stack.enter_context(_writer(folder, src, name, **tags)) for name, tags in (
            ("slope", {}), ("aspect", {}), ("hillshade", dict(azimuth=azimuth, altitude=altitude)),
            ("flow_direction", dict(d8_codes=CODES)))]
        for _, tile in outs[0].block_windows(1):
            check(cancel)
            r, c = tile.toslices()
            # 실제 파일 바깥만 NaN으로 막는다. 타일 경계에서는 이웃 타일을 한 칸 더 읽는다.
            block = src.z[max(0, r.start-1):r.stop+1, max(0, c.start-1):c.stop+1]
            pad = ((int(r.start == 0), int(r.stop == src.height)),
                   (int(c.start == 0), int(c.stop == src.width)))
            if any(a or b for a, b in pad):
                block = np.pad(block, pad, constant_values=np.nan)
            slope, aspect, shade = _relief(block, src.dx, src.dy, light)
            direction[r, c] = _direction(block, src.dx, src.dy)
            for out, data in zip(outs, (slope, aspect, shade, direction[r, c])):
                out.write(data, 1, window=tile)
            valid = slope[np.isfinite(slope)]
            samples += valid.size
            flat += int((valid == 0).sum())
            total += float(valid.sum())
            peak = max(peak, float(valid.max(initial=0.)))
    stats.update(slope_cells=samples, flat_cells=flat, aspect_cells=samples-flat,
                 slope_mean_deg=total/samples if samples else None, slope_max_deg=peak if samples else None)
    return direction


def _accumulate(direction, cancel=None):
    """상류 이웃을 모두 계산한 순간 바로 하류로 이동한다. 정렬이나 긴 파이썬 큐가 필요 없다."""
    h, w = direction.shape
    degree = np.zeros_like(direction)
    offsets = [0]*256
    for i, (dr, dc) in enumerate(D8):
        check(cancel)
        offsets[1 << i] = dr*w+dc
        r, c = max(0, -dr), max(0, -dc)
        rr, cc = h-max(0, dr), w-max(0, dc)
        degree[r+dr:rr+dr, c+dc:cc+dc] += direction[r:rr, c:cc] == 1 << i
    counts = (direction != 255).astype(np.uint32)
    start = ((degree == 0) & (direction != 255) & (direction != 0)).ravel()
    code, pending, amount = (memoryview(a.ravel()) for a in (direction, degree, counts))
    moves = 0
    for first in range(0, start.size, 262144):
        check(cancel)
        for local in np.flatnonzero(start[first:first+262144]).tolist():
            p = first + local
            while code[p]:
                if moves % 16384 == 0:
                    check(cancel)
                moves += 1
                q = p + offsets[code[p]]
                amount[q] += amount[p]
                pending[q] -= 1
                if pending[q]:
                    break
                p = q
    if degree.any() or counts[direction == 0].sum() != np.count_nonzero(direction != 255):
        raise InputError("누적 흐름의 유효 면적 검산에 실패했습니다")
    return counts


def _depression(z, direction, cancel=None):
    """8방향 Priority-Flood. 최저 월류 표고와 원지형의 차이만 남기며 유로는 수정하지 않는다."""
    check(cancel)
    valid = np.isfinite(z)
    depth = np.zeros_like(z)
    depth[~valid] = np.nan
    square = np.ones((3, 3), bool)
    inner = ndimage.binary_erosion(valid, structure=square)
    # 폐쇄 함몰이 있으면 반드시 그 안에 더 낮은 이웃이 없는 지점이 있다.
    if not np.any(inner & (direction == 0)) or np.nanmin(z) == np.nanmax(z):
        return depth
    # 결측에 닿은 칸과 외곽 칸은 열린 경계다. 경계가 복잡해도 전부 힙 객체로 만들지 않는다.
    boundary = valid & ~inner & ndimage.binary_dilation(inner, structure=square)
    seeds = np.flatnonzero(boundary).astype(np.int32)
    seeds = seeds[np.argsort(z.ravel()[seeds])]
    del boundary, valid
    open_cell = memoryview(inner.ravel())
    heights = memoryview(z.ravel())
    result = memoryview(depth.ravel())
    offsets = tuple(dr*z.shape[1]+dc for dr, dc in D8)
    heap, lake = [], deque()
    i = popped = 0
    while lake or heap or i < len(seeds):
        if popped % 16384 == 0:
            check(cancel)
        popped += 1
        # 같은 월류 표고 이하의 이웃은 먼저 같은 수위로 채운다.
        if lake:
            p = lake.popleft()
        elif heap and (i == len(seeds) or heap[0][0] <= heights[seeds[i]]):
            level, p = heappop(heap)
        else:
            p = int(seeds[i])
            i += 1
            level = heights[p]
        for step in offsets:
            q = p + step
            # 좌우 가장자리에서 행을 넘어간 인덱스도 외곽 열이므로 open_cell이 거짓이다.
            if not 0 <= q < z.size or not open_cell[q]:
                continue
            open_cell[q] = False
            h = heights[q]
            if h <= level:
                result[q] = level-h
                lake.append(q)
            else:
                heappush(heap, (h, q))
    if inner.any():
        raise InputError("함몰 계산에 처리하지 못한 격자가 남았습니다")
    return depth


def _drainage(src, folder, direction, stats, cancel):
    cell = src.dx*src.dy
    counts = _accumulate(direction, cancel)
    stats.update(stop_cells=int(np.count_nonzero(direction == 0)),
                 max_flow_area_m2=float(counts.max()) * cell)
    with _writer(folder, src, "flow_area", include_self="yes") as dst:
        for _, tile in dst.block_windows(1):
            check(cancel)
            part = counts[tile.toslices()]
            dst.write(np.where(part > 0, part*cell, np.nan), 1, window=tile)
    del counts
    depth = _depression(src.z, direction, cancel)
    count = int(np.count_nonzero(depth > 0))
    stats.update(depression_cells=count, depression_area_m2=count*cell,
                 max_depth_m=float(np.nanmax(depth)), depression_volume_m3=float(np.nansum(depth))*cell)
    with _writer(folder, src, "depression", boundary="open edges and NoData, 8 neighbors") as dst:
        for _, tile in dst.block_windows(1):
            check(cancel)
            dst.write(depth[tile.toslices()], 1, window=tile)


def build(source: Path, folder: Path, *, azimuth=315., altitude=45., cancel=None) -> dict:
    """실행기가 준비한 빈 폴더에 분석 격자와 검토표를 생성한다."""
    from .landform_maps import report

    check(cancel)
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("지형 분석 결과를 저장할 빈 폴더가 필요합니다")
    for value, limit, name in ((azimuth, 360, "방위각"), (altitude, 90, "고도각")):
        if isinstance(value, bool) or not isinstance(value, Real) or not 0 <= value <= limit:
            raise InputError(f"광원 {name}은 0~{limit}도 범위의 숫자로 지정하세요")
    src = Source.open(source, cancel)
    azimuth, altitude = float(azimuth), float(altitude)
    with rasterio.open(src.path) as ds:
        if ds.tags().get("kpg_landform"):
            raise InputError("지형 분석 지도가 아닌 원본 표고 격자를 선택하세요")
    if shutil.disk_usage(folder).free < src.z.size*42 + 32*1024**2:
        raise InputError("지형 분석 지도를 저장할 디스크 여유 공간이 부족합니다")
    valid = int(np.isfinite(src.z).sum())
    stats = dict(crs=src.crs, width=src.width, height=src.height, dx=src.dx, dy=src.dy,
                 cells=src.z.size, valid_cells=valid, missing_cells=src.z.size-valid,
                 valid_area_m2=valid*src.dx*src.dy, azimuth=azimuth, altitude=altitude,
                 preview="landform.png", source_identity=src.identity())
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            direction = _tiles(src, folder, azimuth, altitude, stats, cancel)
            _drainage(src, folder, direction, stats, cancel)
    except FloatingPointError as exc:
        raise InputError("격자 간격 또는 표고가 지형 분석 수치 범위를 벗어났습니다") from exc
    stats["assessment"] = (f"유효 {valid:,}칸, 함몰 {stats['depression_cells']:,}칸, "
                           f"최대 깊이 {stats['max_depth_m']:.3f} m. 결측과 경계를 확인하세요.")
    check(cancel)
    report(folder, stats, cancel)
    check(cancel)
    src.check()
    return stats
