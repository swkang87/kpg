"""공통 격자의 기존 지형과 계획(또는 시공 후) 표고를 비교한다."""
from math import fsum, isclose, isfinite, ulp
from pathlib import Path

import numpy as np
from pyproj import CRS
from pyproj.exceptions import CRSError
import rasterio
from rasterio.errors import RasterioError
from rasterio.windows import Window

from .config import InputError, positive
from .earthwork_report import preview, report
from .earthwork_sections import calculate, check, stations


def _validate(src, datum):
    if src.driver != "GTiff" or src.count != 1 or np.dtype(src.dtypes[0]).kind not in "fiu":
        raise InputError("숫자형 단일 밴드 표고 GeoTIFF를 지정하세요")
    if not src.crs:
        raise InputError("표고 GeoTIFF에 좌표계가 없습니다")
    crs = CRS.from_wkt(src.crs.to_wkt())
    axes = crs.axis_info
    if (not crs.is_projected or len(axes) not in (2, 3) or any(a.unit_conversion_factor != 1 for a in axes)
            or {axis.direction for axis in axes[:2]} != {"east", "north"}):
        raise InputError("동·북 미터 단위 투영 좌표계와 미터 단위 표고가 필요합니다")
    if len(axes) == 3 and axes[2].direction != "up":
        raise InputError("높아질수록 값이 증가하는 표고가 필요합니다")
    if (src.units[0] or "").strip().lower() not in ("", "m", "metre", "meter", "metres", "meters"):
        raise InputError("표고 밴드의 단위는 미터여야 합니다")
    for tags in (src.tags(), src.tags(1)):
        for key, value in tags.items():
            if (key.lower() in ("vertical_datum", "vert_datum", "height_datum")
                    and value.strip().casefold() != datum.casefold()):
                raise InputError("GeoTIFF의 표고 기준과 입력한 공통 표고 기준이 다릅니다")
    if not all(map(isfinite, (src.scales[0], src.offsets[0]))) or not src.scales[0]:
        raise InputError("표고 밴드의 배율 또는 오프셋이 잘못되었습니다")
    t = src.transform
    if not all(map(isfinite, (*t, *src.bounds))) or t.a <= 0 or t.e >= 0 or t.b or t.d:
        raise InputError("북쪽이 위인 회전 없는 격자가 필요합니다")
    if (max(ulp(v) for v in src.bounds) >= min(src.res) * 0.001
            or not 0 < t.a * -t.e * src.width * src.height < float("inf")):
        raise InputError("좌표 크기에 비해 격자가 너무 작거나 면적이 수치 범위를 벗어났습니다")
    return crs


def _stamp(path):
    if path.is_symlink() or not path.is_file():
        raise InputError(f"링크가 아닌 원본 파일이 필요합니다. {path.name}")
    stamp = path.lstat()
    return stamp.st_dev, stamp.st_ino, stamp.st_size, stamp.st_mtime_ns, stamp.st_ctime_ns


def _overlap(a, b):
    if any(not isclose(x, y, rel_tol=1e-12) for x, y in zip(a.res, b.res)):
        raise InputError("두 표고 격자의 해상도가 다릅니다")
    # 좌표의 절댓값에 비례하는 허용차는 큰 투영 좌표에서 반 셀 어긋남을 놓칠 수 있다.
    x = (b.transform.c - a.transform.c) / a.transform.a
    y = (b.transform.f - a.transform.f) / a.transform.e
    if not all(isfinite(v) and abs(v - round(v)) <= 1e-7 for v in (x, y)):
        raise InputError("두 격자의 셀 경계가 정렬되지 않았습니다")
    x, y = round(x), round(y)
    left, top = max(0, x), max(0, y)
    w = min(a.width, x + b.width) - left
    h = min(a.height, y + b.height) - top
    if min(w, h) <= 0:
        raise InputError("두 표고 격자가 겹치지 않습니다")
    return Window(left, top, w, h), Window(left - x, top - y, w, h)


def _read(src, window, tile):
    box = Window(window.col_off + tile.col_off, window.row_off + tile.row_off, tile.width, tile.height)
    raw = src.read(1, window=box, masked=True, out_dtype="float64").filled(np.nan)
    # 외부 마스크가 있으면 GDAL이 NoData 표식을 무시할 수 있어 두 조건을 모두 확인한다.
    if src.nodata is not None:
        raw[raw == src.nodata] = np.nan
    raw[~np.isfinite(raw)] = np.nan
    return raw * src.scales[0] + src.offsets[0]


def _difference(path, a, b, first, second, datum, cancel):
    width, height = first.width, first.height
    dx, dy = a.res
    transform = a.window_transform(first)
    cells = width * height
    valid = missing_a = missing_b = 0
    maximum = 0.
    with rasterio.open(path, "w", driver="GTiff", count=1, dtype="float64", nodata=np.nan,
                       width=width, height=height, transform=transform, crs=a.crs, tiled=True,
                       blockxsize=512, blockysize=512, compress="deflate", BIGTIFF="IF_SAFER") as dst:
        dst.set_band_unit(1, "m")
        dst.set_band_description(1, "source - reference (positive cut, negative fill)")
        dst.update_tags(vertical_datum=datum, sign="source - reference")
        for _, tile in dst.block_windows(1):
            check(cancel)
            source, target = _read(a, first, tile), _read(b, second, tile)
            missing_a += int(np.isnan(source).sum())
            missing_b += int(np.isnan(target).sum())
            diff = source - target
            valid += int(np.isfinite(diff).sum())
            maximum = max(maximum, float(np.fmax.reduce(np.abs(diff).ravel(), initial=0)))
            dst.write(diff, 1, window=tile)
    if not valid:
        raise InputError("겹치는 범위에 양쪽 표고가 모두 유효한 칸이 없습니다")
    partial = cells != a.width * a.height or cells != b.width * b.height
    return dict(width=width, height=height, dx=dx, dy=dy, west=transform.c, north=transform.f,
                partial_overlap=partial,
                source_area=a.width * a.height * dx * dy, reference_area=b.width * b.height * dx * dy,
                cells=cells, valid_cells=valid, missing_cells=cells - valid, area=cells * dx * dy,
                source_missing=missing_a, reference_missing=missing_b, max_abs_m=maximum,
                covered_area=valid * dx * dy, coverage=valid / cells)


def _totals(intervals):
    area = fsum(intervals["comparable_m2"])
    totals = dict(comparable_area=area, intervals=len(intervals["length_m"]),
                  comparable_intervals=int(np.count_nonzero(intervals["comparable_m2"])))
    for method in ("", "comparable_", "section_"):
        for kind in ("cut", "fill"):
            values = intervals[method + kind + "_m3"]
            totals[method + kind] = fsum(values[np.isfinite(values)]) if area or not method else None
        totals[method + "net"] = totals[method + "cut"] - totals[method + "fill"] if area or not method else None
    for kind in ("cut", "fill", "net"):
        totals["delta_" + kind] = totals["section_" + kind] - totals["comparable_" + kind] if area else None
    return totals


def build(source: Path, folder: Path, *, reference: Path, datum: str, axis="x", spacing=5., cancel=None) -> dict:
    """실행기가 준비한 빈 폴더에 쓴다. 공통 표고 기준명과 미터 단위는 사용자가 확인한다."""
    check(cancel)
    if not isinstance(datum, str) or not datum.strip() or len(datum) > 255 or not datum.isprintable():
        raise InputError("두 자료에 공통인 표고 기준명을 확인해 입력하세요")
    datum = datum.strip()
    if datum.casefold() in ("미지정", "미확인", "없음", "unknown", "none", "n/a", "-"):
        raise InputError("미확인 표고 기준으로는 비교할 수 없습니다")
    if axis not in ("x", "y"):
        raise InputError("진행 축은 x(동쪽) 또는 y(북쪽)여야 합니다")
    spacing = positive(spacing, "단면 간격(m)")
    source, reference, folder = Path(source), Path(reference), Path(folder)
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("결과를 쓸 빈 폴더가 필요합니다")
    files = {file: _stamp(file) for file in (source, reference)}
    path = folder / "difference.tif"
    try:
        with rasterio.Env(GTIFF_REPORT_COMPD_CS=True), np.errstate(over="raise", invalid="raise"):
            with rasterio.open(source, driver="GTiff") as a, rasterio.open(reference, driver="GTiff") as b:
                for file in map(Path, a.files + b.files):
                    if file not in files:
                        files[file] = _stamp(file)
                crs, other = _validate(a, datum), _validate(b, datum)
                if not crs.equals(other, ignore_axis_order=True):
                    raise InputError("두 자료의 좌표계 또는 표고 기준이 다릅니다")
                first, second = _overlap(a, b)
                size, step = (first.width, a.res[0]) if axis == "x" else (first.height, a.res[1])
                positions = stations(size, step, spacing)
                inputs = [(src.name, src.tags()) for src in (a, b)]
                stats = _difference(path, a, b, first, second, datum, cancel)
                stats.update(crs=crs.to_string(), datum=datum, axis=axis, spacing=spacing)
            with rasterio.open(path) as src:
                sections, intervals = calculate(src, axis, positions, cancel)
                stats.update(_totals(intervals))
                check(cancel)
                preview(folder, src, stats["max_abs_m"])
    except (RasterioError, CRSError) as exc:
        raise InputError(f"표고 GeoTIFF 또는 좌표계를 확인하세요: {exc}") from exc
    except (FloatingPointError, OverflowError) as exc:
        raise InputError("표고 또는 토량이 수치 범위를 벗어났습니다") from exc
    check(cancel)
    report(folder, inputs, stats, sections, intervals, cancel)
    check(cancel)
    if any(_stamp(file) != old for file, old in files.items()):
        raise InputError("실행 중 표고 원본이나 마스크가 변경되었습니다. 다시 확인하세요")
    return stats
