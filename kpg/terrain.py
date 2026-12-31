"""미터 단위 투영 LAS/LAZ에서 표면·지형 격자, 지형 삼각망과 등고선을 만든다."""
from concurrent.futures import CancelledError
from datetime import datetime, timezone
from math import ceil, floor
from numbers import Integral, Real
from pathlib import Path
import shutil
from xml.sax.saxutils import quoteattr

import contourpy
from ezdxf.addons import r12writer
import laspy
import numpy as np
from PIL import Image
import rasterio
from rasterio.transform import from_origin
from scipy import ndimage

from .config import InputError
from .ground_quality import ROUGH_LIMIT, Roughness


MAX_CELLS = 4_194_304
MAX_SIDE = 32_768
MAX_LEVELS = 5_000
MAX_VERTICES = 5_000_000
CHUNK = 300_000


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("지형 생성을 중단했습니다")


def _setting(value, minimum, label):
    if not isinstance(value, Real) or isinstance(value, bool) or not minimum <= value <= 100:
        raise InputError(f"{label}은 {minimum}~100 m 범위로 지정하세요")
    return float(value)


def _crs(header):
    crs = header.parse_crs()
    if (not crs or not crs.is_projected or len(crs.axis_info) not in (2, 3)
            or {a.direction for a in crs.axis_info[:2]} != {"east", "north"}
            or any(a.unit_conversion_factor != 1 for a in crs.axis_info)
            or any(a.direction != "up" for a in crs.axis_info[2:])):
        raise InputError("동·북 좌표가 미터 단위인 투영 좌표계의 LAS/LAZ를 선택하세요")
    return crs


def _cell(coord, tolerance, resolution):
    return np.floor((coord + tolerance) / resolution).astype(np.int64)


def grid_layout(h, resolution):
    """미리보기와 지형 계산이 같은 원점, 격자 경계, 반올림 오차를 쓴다."""
    resolution = _setting(resolution, 0.01, "격자 한 변")
    bounds = np.array([h.mins, h.maxs])
    if (not h.point_count or not np.isfinite([h.scales, h.offsets, *bounds]).all()
            or (h.scales <= 0).any() or (h.mins > h.maxs).any()):
        raise InputError("점군의 점 수, 좌표 범위와 저장 단위를 확인하세요")
    # 원본 정수 좌표를 실수로 변환한 오차 때문에 같은 경계점이 옆 칸으로 가지 않도록 한다.
    tol = 8 * np.spacing(np.maximum(1., np.maximum(np.abs(h.offsets), np.abs(bounds).max(axis=0))))
    if tol.max() >= resolution * .001:
        raise InputError("좌표의 크기에 비해 지형 격자가 너무 작습니다")

    west, east = map(int, _cell(bounds[:, 0], tol[0], resolution))
    south, north = map(int, _cell(bounds[:, 1], tol[1], resolution))
    width, height = east - west + 1, north - south + 1
    return tol, west, north, width, height


def _grids(source, resolution, ground_class, cancel):
    return _scan(source, resolution, ground_class, cancel, None)[:-1]


def _scan(source, resolution, ground_class, cancel, quality):
    """원점을 기준으로 동·북 양의 방향에 경계점을 배정하고 저장할 때만 행을 뒤집는다."""
    with laspy.open(source) as reader:
        h = reader.header
        crs = _crs(h)
        tol, west, north, width, height = grid_layout(h, resolution)
        if width * height > MAX_CELLS or max(width, height) > MAX_SIDE:
            raise InputError(f"격자 {width:,} x {height:,}칸이 처리 한도를 넘습니다. 해상도 값을 늘리거나 범위를 줄이세요")
        if min(width, height) < 2:
            raise InputError("격자의 가로와 세로가 각각 두 칸 이상이어야 합니다")
        transform = from_origin(west * resolution, (north + 1) * resolution, resolution, resolution)
        dsm = np.full((height, width), -np.inf)
        dtm = np.zeros_like(dsm)
        counts = np.zeros(dtm.shape, dtype=np.int64)
        roughness = quality(dtm.shape) if quality else None
        total = withheld = 0
        for points in reader.chunk_iterator(CHUNK):
            _check(cancel)
            xyz = np.array([points.x, points.y, points.z])
            if (not np.isfinite(xyz).all() or (xyz.min(axis=1) < h.mins - tol).any()
                    or (xyz.max(axis=1) > h.maxs + tol).any()):
                raise InputError("점군에 유효하지 않거나 머리글 범위를 벗어난 좌표가 있습니다")
            total += len(points)
            use = np.asarray(points.withheld) == 0
            withheld += len(points) - int(use.sum())
            x, y, z = xyz[:, use]
            col = _cell(x, tol[0], resolution) - west
            row = north - _cell(y, tol[1], resolution)
            if (col < 0).any() or (row < 0).any() or (col >= width).any() or (row >= height).any():
                raise InputError("점군 좌표와 격자 범위가 맞지 않습니다")
            np.maximum.at(dsm, (row, col), z)
            ground = np.asarray(points.classification)[use] == ground_class
            key = row[ground], col[ground]
            np.add.at(dtm, key, z[ground])
            np.add.at(counts, key, 1)
            if roughness:
                roughness.add(key, x[ground]/resolution - (key[1]+west) - .5,
                              y[ground]/resolution - (north-key[0]) - .5, z[ground]-h.mins[2])
        if total != h.point_count:
            raise InputError(f"원본 점 수가 다릅니다. 머리글 {h.point_count:,}점, 실제 {total:,}점")
    ground_points = int(counts.sum())
    if not ground_points:
        raise InputError(f"사용할 수 있는 지면 분류 {ground_class} 점이 없습니다")
    dsm[dsm == -np.inf] = np.nan
    dtm[counts == 0] = np.nan
    np.divide(dtm, counts, out=dtm, where=counts > 0)
    stats = dict(crs=crs.to_string(), points=total, withheld_points=withheld,
                 ground_points=ground_points, width=width, height=height)
    return crs, transform, dsm, dtm, stats, roughness.result(counts) if roughness else None


def _fill(grid, distance, cancel):
    """관측값 두 개가 허용 거리 안에서 마주 보는 경우에만 내부 구멍 전체를 선형 보간한다."""
    if distance < 1 - 1e-10:
        return 0
    valid = np.isfinite(grid)
    labels, n = ndimage.label(~valid, structure=np.ones((3, 3)))
    blocked = np.zeros(n + 1, dtype=bool)
    blocked[0] = True
    blocked[labels[[0, -1], :]] = True
    blocked[labels[:, [0, -1]]] = True
    rows, cols = np.nonzero(~blocked[labels])
    if not len(rows):
        return 0
    estimates = np.zeros(len(rows))
    weights = np.zeros(len(rows), dtype=np.uint8)
    for data, mask, r, c in ((grid, valid, rows, cols), (grid.T, valid.T, cols, rows)):
        _check(cancel)
        x = np.arange(data.shape[1], dtype=np.int32)
        left = np.maximum.accumulate(np.where(mask, x, -1), axis=1)[r, c]
        right = np.minimum.accumulate(np.where(mask, x, len(x))[:, ::-1], axis=1)[:, ::-1][r, c]
        ok = (left >= 0) & (right < len(x)) & (c - left <= distance + 1e-10) & (right - c <= distance + 1e-10)
        a, b, y = left[ok], right[ok], r[ok]
        fraction = (c[ok] - a) / (b - a)
        estimates[ok] += data[y, a] * (1 - fraction) + data[y, b] * fraction
        weights[ok] += 1
    # 한 칸이라도 근거가 없으면 같은 구멍의 가장자리만 부분적으로 메우지 않는다.
    groups = labels[rows, cols]
    blocked[groups[weights == 0]] = True
    keep = ~blocked[groups]
    grid[rows[keep], cols[keep]] = estimates[keep] / weights[keep]
    return int(keep.sum())


def _ground_check(path, shade, observed, rough, valid):
    """음영 위에 확인할 칸을 덧칠한다. 색만으로 구분하지 않게 범례를 함께 넣는다."""
    from PIL import ImageDraw, ImageFont
    from .cad_preview import _korean_font

    stride = max(1, ceil(max(valid.shape) / 2048))
    # 축소할 때 작은 의심 칸이 사라지지 않도록 묶음 안에 하나라도 있으면 표시한다.
    h, w = (ceil(n/stride) for n in valid.shape)
    def shrink(mask):
        padded = np.zeros((h*stride, w*stride), dtype=bool)
        padded[:mask.shape[0], :mask.shape[1]] = mask
        return padded.reshape(h, stride, w, stride).any(axis=(1, 3))
    gray = np.nan_to_num(shade[::stride, ::stride], nan=235.)
    rgb = np.repeat((110+gray*.5).clip(0, 255).astype(np.uint8)[:, :, None], 3, axis=2)
    for mask, color in ((~valid, (40, 54, 66)), (valid & ~observed, (233, 132, 28)), (rough, (205, 38, 62))):
        rgb[shrink(mask)] = color
    zoom = max(1, 1100 // max(h, w))
    picture = Image.fromarray(rgb).resize((w*zoom, h*zoom), Image.Resampling.NEAREST)
    canvas = Image.new("RGB", (max(picture.width, 1000), picture.height+90), "white")
    canvas.paste(picture, (0, 90))
    draw = ImageDraw.Draw(canvas)
    face = _korean_font()
    font = ImageFont.truetype(face[0], 26, index=face[1]) if face else None
    for x, color, text in ((20, (205, 38, 62), "의심 지면 (높이가 들쭉날쭉)"),
                           (450, (233, 132, 28), "보간한 지면"), (720, (40, 54, 66), "지면점 없음")):
        draw.rectangle((x, 30, x+28, 58), fill=color)
        if font:
            draw.text((x+40, 44), text, fill="#12334A", font=font, anchor="lm")
    canvas.save(path)


def _derivatives(dtm, resolution):
    """격자 행은 남쪽으로 증가한다. 조명은 북서쪽(방위각 315도, 고도 45도)이다."""
    south, east = np.gradient(dtm, resolution)
    magnitude = np.hypot(south, east)
    magnitude[~np.isfinite(dtm)] = np.nan
    slope = np.degrees(np.arctan(magnitude))
    light = (0.5 * (east + south) + np.sqrt(0.5)) / np.hypot(1, magnitude)
    return slope, 255 * np.clip(light, 0, 1)


def _preview(path, grid, name):
    stride = max(1, ceil(max(grid.shape) / 2048))
    a = grid[::stride, ::stride]
    valid = np.isfinite(a)
    rgba = np.zeros((*a.shape, 4), dtype=np.uint8)
    if valid.any():
        if name == "hillshade":
            rgba[valid, :3] = np.rint(a[valid])[:, None]
        else:
            if name == "slope":
                low, high = 0, 90
                colors = [(22, 87, 102), (87, 180, 136), (244, 220, 133), (227, 117, 73), (147, 43, 65)]
            else:
                low, high = a[valid].min(), a[valid].max()
                colors = [(18, 68, 103), (39, 143, 149), (151, 193, 145), (233, 201, 139), (255, 250, 234)]
            span = np.linspace(low, high if high > low else low + 1, len(colors))
            for channel, stops in enumerate(zip(*colors)):
                rgba[valid, channel] = np.interp(a[valid], span, stops)
        rgba[valid, 3] = 255
    Image.fromarray(rgba).save(path)


def _raster(folder, name, data, crs, transform, unit, metadata):
    with rasterio.open(folder / (name + ".tif"), "w", driver="GTiff", width=data.shape[1],
                       height=data.shape[0], count=1, dtype="float64", nodata=np.nan, crs=crs,
                       transform=transform, compress="deflate", predictor=3, tiled=True) as dst:
        dst.write(data, 1)
        dst.set_band_description(1, name)
        dst.set_band_unit(1, unit)
        dst.update_tags(**metadata)
    _preview(folder / (name + ".png"), data, name)


def _contours(path, x, y, grid, interval, cancel):
    low, high = float(np.nanmin(grid)), float(np.nanmax(grid))
    tol = 8 * np.spacing(max(abs(low), abs(high), 1.))
    first, last = floor((low + tol) / interval) + 1, ceil((high - tol) / interval) - 1
    if last - first + 1 > MAX_LEVELS:
        raise InputError(f"등고선 표고 단계가 {MAX_LEVELS:,}개를 넘습니다. 등고선 간격을 늘리세요")
    lines = contourpy.contour_generator(x, y, np.ma.masked_invalid(grid),
                                        corner_mask=False, line_type="Separate")
    count = vertices = 0
    with r12writer(path) as dxf:
        for k in range(first, last + 1):
            _check(cancel)
            z = k * interval
            for line in lines.lines(z):
                _check(cancel)
                # R12 출력 정밀도에서 겹치는 꼭짓점과 길이 0인 선은 쓰지 않는다.
                line = np.round(line, 6)
                line = line[np.r_[True, (np.diff(line, axis=0) != 0).any(axis=1)]]
                closed = np.array_equal(line[0], line[-1])
                if closed:
                    line = line[:-1]
                if len(line) < (3 if closed else 2):
                    continue
                vertices += len(line)
                if vertices > MAX_VERTICES:
                    raise InputError(f"등고선 꼭짓점이 {MAX_VERTICES:,}개를 넘습니다. 등고선 간격을 늘리세요")
                dxf.add_polyline(((a, b, z) for a, b in line.tolist()), closed=closed, layer="KPG_CONTOUR")
                count += 1
    return count


def _tin(folder, x, y, grid, quads, crs, cancel):
    """네 칸이 모두 유효한 사각형만 둘로 나눈다. 삼각망 정점은 셀의 중심이다."""
    used = np.zeros(grid.shape, dtype=bool)
    for row in (0, 1):
        for col in (0, 1):
            used[row:row + len(y) - 1, col:col + len(x) - 1] |= quads
    ids = np.cumsum(used, dtype=np.int32).reshape(grid.shape)
    now = datetime.now(timezone.utc)
    with (folder / "terrain.xml").open("x", encoding="utf-8") as xml, r12writer(folder / "tin.dxf") as dxf:
        xml.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                  '<LandXML xmlns="http://www.landxml.org/schema/LandXML-1.2" version="1.2" '
                  f'date="{now:%Y-%m-%d}" time="{now:%H:%M:%S}Z">\n'
                  '<Units><Metric linearUnit="meter" areaUnit="squareMeter" volumeUnit="cubicMeter" '
                  'temperatureUnit="celsius" pressureUnit="milliBars" angularUnit="decimal degrees" '
                  'directionUnit="decimal degrees"/></Units>\n')
        epsg = crs.to_epsg()
        code = f' epsgCode="{epsg}"' if epsg else ""
        xml.write(f'<CoordinateSystem name={quoteattr(crs.name)}{code} ogcWktCode={quoteattr(crs.to_wkt())}/>\n'
                  '<Surfaces><Surface name="KPG_DTM"><Definition surfType="TIN"><Pnts>\n')
        for i, north in enumerate(y):
            _check(cancel)
            for j in np.flatnonzero(used[i]):
                # LandXML의 수평 좌표 순서는 DXF와 반대인 북, 동이다.
                xml.write(f'<P id="{ids[i,j]}">{north:.9f} {x[j]:.9f} {grid[i,j]:.9f}</P>\n')
        xml.write('</Pnts><Faces>\n')
        for i, row in enumerate(quads):
            _check(cancel)
            for j in np.flatnonzero(row).tolist():
                a, b = ids[i, j], ids[i + 1, j]
                c, d = ids[i + 1, j + 1], ids[i, j + 1]
                xml.write(f"<F>{a} {b} {c}</F>\n<F>{a} {c} {d}</F>\n")
                nw, sw = (x[j], y[i], float(grid[i, j])), (x[j], y[i + 1], float(grid[i + 1, j]))
                se, ne = (x[j + 1], y[i + 1], float(grid[i + 1, j + 1])), (x[j + 1], y[i], float(grid[i, j + 1]))
                dxf.add_3dface([nw, sw, se], layer="KPG_TIN")
                dxf.add_3dface([nw, se, ne], layer="KPG_TIN")
        xml.write("</Faces></Definition></Surface></Surfaces></LandXML>\n")
    return int(used.sum())


def build(source: Path, folder: Path, *, resolution=0.5, interval=1.0, gap=0., ground_class=2,
          rough_limit=ROUGH_LIMIT, cancel=None) -> dict:
    """새 빈 폴더에 지형 결과를 기록한다. 실행 폴더와 실패 시 정리는 호출자가 맡는다."""
    _check(cancel)
    resolution = _setting(resolution, 0.01, "격자 한 변")
    interval = _setting(interval, 0.01, "등고선 간격")
    gap = _setting(gap, 0, "보간 거리")
    rough_limit = _setting(rough_limit, 0, "의심 지면 기준")
    if isinstance(ground_class, bool) or not isinstance(ground_class, Integral) or not 0 <= ground_class <= 255:
        raise InputError("지면 분류는 0~255 사이의 정수여야 합니다")
    source, folder = Path(source), Path(folder)
    if source.suffix.lower() not in (".las", ".laz") or source.is_symlink() or not source.is_file():
        raise InputError("링크가 아닌 원본 LAS 또는 LAZ 파일을 선택하세요")
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("지형 결과를 저장할 새 빈 폴더가 필요합니다")
    stamp = source.stat()
    try:
        crs, transform, dsm, dtm, stats, roughness = _scan(source, resolution, int(ground_class), cancel, Roughness)
    except (CancelledError, InputError):
        raise
    except Exception as exc:
        raise InputError(f"점군을 읽지 못했습니다. {source.name} ({exc})") from exc
    stats.update(resolution=resolution, interval=interval, gap=gap, ground_class=int(ground_class),
                 rough_limit=rough_limit)
    observed_ground = np.isfinite(dtm)
    sparse = observed_ground & np.isnan(roughness)
    rough = roughness > rough_limit if rough_limit else np.zeros(dtm.shape, dtype=bool)
    stats.update(dtm_rough_cells=int(rough.sum()), dtm_rough_area_m2=int(rough.sum())*resolution**2,
                 dtm_unjudged_cells=int(sparse.sum()),
                 dtm_roughness_median_m=float(np.nanmedian(roughness)) if (~np.isnan(roughness)).any() else None)
    for name, data in (("dsm", dsm), ("dtm", dtm)):
        _check(cancel)
        observed = int(np.isfinite(data).sum())
        if name == "dtm":
            from .terrain_link import encode_mask
            original_mask = encode_mask(np.isfinite(data))
        filled = _fill(data, gap / resolution, cancel)
        stats[name + "_observed_cells"] = observed
        stats[name + "_filled_cells"] = filled
        stats[name + "_cells"] = observed + filled
        stats[name + "_nodata_cells"] = data.size - observed - filled
        stats[name + "_observed_area_m2"] = observed * resolution**2
        stats[name + "_filled_area_m2"] = filled * resolution**2
        stats[name + "_area_m2"] = (observed + filled) * resolution**2
    valid = np.isfinite(dtm)
    quads = valid[:-1, :-1] & valid[1:, :-1] & valid[1:, 1:] & valid[:-1, 1:]
    faces = 2 * int(quads.sum())
    if not faces:
        raise InputError("연속한 2 x 2 지면 격자가 없습니다. 지면 분류와 격자 간격을 확인하세요")
    needed = faces * 400 + int(valid.sum()) * 110 + dtm.size * 40 + 32 * 1024**2
    if shutil.disk_usage(folder).free < needed:
        raise InputError(f"지형 결과의 디스크 여유 공간이 부족합니다. 최소 예상 {needed / 1024**3:.2f} GiB")
    stats.update(tin_faces=faces, tin_area_m2=faces * resolution**2 / 2,
                 grid_area_m2=dtm.size * resolution**2)
    slope, shade = _derivatives(dtm, resolution)
    stats["slope_cells"] = int(np.isfinite(slope).sum())
    for name, data, unit in (("dsm", dsm, "m"), ("dtm", dtm, "m"), ("slope", slope, "degree"),
                             ("hillshade", shade, "1")):
        _check(cancel)
        basis = name if name in ("dsm", "dtm") else "dtm"
        tags = dict(ground_class=int(ground_class), gap_m=gap, observed_cells=stats[basis + "_observed_cells"],
                    interpolated_cells=stats[basis + "_filled_cells"])
        if name == "dtm":
            from .report import sha256
            tags.update(kpg_observed=original_mask, kpg_cloud_sha256=sha256(source))
            if rough_limit:
                tags.update(kpg_rough=encode_mask(rough), kpg_sparse=encode_mask(sparse),
                            rough_limit_m=rough_limit)
        _raster(folder, name, data, crs, transform, unit, tags)
    _ground_check(folder / "ground_check.png", shade, observed_ground, rough, valid)
    x = transform.c + (np.arange(dtm.shape[1]) + .5) * resolution
    y = transform.f - (np.arange(dtm.shape[0]) + .5) * resolution
    stats["contours"] = _contours(folder / "contours.dxf", x, y, dtm, interval, cancel)
    stats["tin_points"] = _tin(folder, x.tolist(), y.tolist(), dtm, quads, crs, cancel)
    _check(cancel)
    current = source.lstat()
    if (current.st_ino != stamp.st_ino or current.st_dev != stamp.st_dev or current.st_size != stamp.st_size
            or current.st_mtime_ns != stamp.st_mtime_ns or current.st_ctime_ns != stamp.st_ctime_ns):
        raise InputError("실행 중 점군 원본이 변경되었습니다. 다시 확인하세요")
    return stats
