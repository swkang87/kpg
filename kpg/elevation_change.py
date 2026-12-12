"""공통 유효 격자의 시기별 표고 변화량. 부호는 항상 나중 시기에서 앞 시기를 뺀 값이다."""
from contextlib import ExitStack
from datetime import date
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window
from scipy import ndimage

from .config import InputError
from .earthwork import _overlap, _read, _stamp, _validate
from .earthwork_sections import check
from .elevation_report import publish


def _dates(text, n):
    try:
        values = [s.strip() for s in text.split(",")]
        days = [date.fromisoformat(s) for s in values]
        if (len(days) != n or days != sorted(set(days))
                or values != [d.isoformat() for d in days]):
            raise ValueError
    except (ValueError, AttributeError) as exc:
        raise InputError(f"서로 다른 촬영일 {n}개를 과거부터 YYYY-MM-DD 형식으로 쉼표로 구분하세요") from exc
    return days


def _inputs(paths, datum, cancel):
    """같은 기준 격자 기준으로 정수 칸만큼 잘라 낸다. 임의 재표본화 금지."""
    with ExitStack() as stack:
        stack.enter_context(rasterio.Env(GTIFF_REPORT_COMPD_CS=True))
        sources = [stack.enter_context(rasterio.open(p, driver="GTiff")) for p in paths]
        files = {Path(f): _stamp(Path(f)) for src in sources for f in src.files}
        base = sources[0]
        crs = _validate(base, datum)
        offsets = [(0, 0)]
        for src in sources[1:]:
            if not crs.equals(_validate(src, datum), ignore_axis_order=True):
                raise InputError("좌표계 또는 표고 기준이 다릅니다")
            a, b = _overlap(base, src)
            offsets.append((int(a.col_off - b.col_off), int(a.row_off - b.row_off)))
        left, top = max(x for x, _ in offsets), max(y for _, y in offsets)
        w = min(x + s.width for s, (x, _) in zip(sources, offsets)) - left
        h = min(y + s.height for s, (_, y) in zip(sources, offsets)) - top
        if w <= 0 or h <= 0:
            raise InputError("모든 시기에 겹치는 영역이 없습니다")
        if w * h > 4_000_000:
            raise InputError("공통 범위가 400만 칸을 넘습니다. 같은 구역으로 잘라서 비교하세요")
        grids = []
        for src, (x, y) in zip(sources, offsets):
            check(cancel)
            grids.append(_read(src, Window(left - x, top - y, w, h), Window(0, 0, w, h)))
        transform = base.window_transform(Window(left, top, w, h))
        clipped = any(w != s.width or h != s.height for s in sources)
        bias = [abs(s.offsets[0]) for s in sources]
    return grids, crs, transform, clipped, files, bias


def _write(path, grid, crs, trans, tags, categorical=False):
    with rasterio.open(path, "w", driver="GTiff", count=1, width=grid.shape[1], height=grid.shape[0],
                       crs=crs, transform=trans, dtype=grid.dtype, nodata=-1 if categorical else np.nan,
                       compress="deflate", tiled=True) as out:
        out.update_tags(**tags)
        out.set_band_description(1, "zone number (0=outside review)" if categorical else "later - earlier")
        if not categorical:
            out.set_band_unit(1, "m")
        out.write(grid, 1)


def _review(diff, before, after, limit, bias):
    # 큰 표고 두 개의 뺄셈과 밴드 배율 적용에서 생긴 반올림만 경계 판단에서 제외한다.
    tolerance = (np.maximum(np.abs(before), np.abs(after)) + bias) * (4 * np.finfo(float).eps)
    exceeds = np.abs(diff) - limit > tolerance
    return np.where(exceeds, np.sign(diff), 0).astype(np.int8)


def _period(day0, day1, diff, area, review):
    good = diff[np.isfinite(diff)]
    low = diff[review < 0]
    high = diff[review > 0]
    days = (day1 - day0).days
    return dict(start=day0.isoformat(), end=day1.isoformat(), days=days, area_m2=good.size * area,
                down_m2=low.size * area, up_m2=high.size * area,
                within_m2=(good.size - low.size - high.size) * area,
                min_m=float(good.min()), max_m=float(good.max()), mean_m=float(good.mean()),
                mean_mm_day=float(good.mean() * 1000 / days),
                cut_m3=float(-good[good < 0].sum() * area), fill_m3=float(good[good > 0].sum() * area),
                net_m3=float(good.sum() * area), down_m3=float(-low.sum() * area), up_m3=float(high.sum() * area))


def _zones(diff, review, area, min_area, trans, cancel):
    """부호가 같은 8방향 연결 구역. 표시 제한은 전체 부피에 영향을 주지 않는다."""
    result = np.zeros(diff.shape, dtype=np.int32)
    result[~np.isfinite(diff)] = -1
    zones = []
    for sign, label in ((-1, "하강"), (1, "상승")):
        check(cancel)
        groups, n = ndimage.label(review == sign, structure=np.ones((3, 3)))
        if not n:
            continue
        counts = np.bincount(groups.ravel())
        areas = counts[1:] * area
        keep = np.flatnonzero((areas >= min_area) | np.isclose(areas, min_area, rtol=1e-12, atol=0)) + 1
        if keep.size + len(zones) > 50000:
            raise InputError("표시 구역이 5만 개를 넘습니다. 최소 구역 면적 또는 변화 기준을 높이세요")
        if not keep.size:
            continue
        values = np.nan_to_num(diff, nan=0.)
        volume = np.bincount(groups.ravel(), weights=values.ravel())
        # 각 구역의 가장 큰 변화 위치를 한 번의 순회로 찾는다. 동률은 북서쪽부터 선택한다.
        peak = np.zeros(n + 1)
        np.maximum.at(peak, groups.ravel(), np.abs(values).ravel())
        loc = np.full(n + 1, diff.size, dtype=np.int64)
        at_peak = np.flatnonzero((groups > 0) & (peak[groups] == np.abs(values)))
        np.minimum.at(loc, groups.ravel()[at_peak], at_peak)
        codes = np.zeros(n + 1, dtype=np.int32)
        for i in keep:
            if len(zones) % 1000 == 0:
                check(cancel)
            num = len(zones) + 1
            codes[i] = num
            r, c = divmod(int(loc[i]), diff.shape[1])
            zones.append(dict(zone=num, direction=label, cells=int(counts[i]), area_m2=int(counts[i]) * area,
                              mean_m=float(volume[i] / counts[i]), peak_m=float(sign * peak[i]),
                              volume_m3=float(volume[i] * area),
                              peak_e=trans.c + (c + .5) * trans.a, peak_n=trans.f + (r + .5) * trans.e))
        np.maximum(result, codes[groups], out=result, where=groups > 0)
    return result, zones


def build(source, folder, *, reference, dates, datum, middle=None, threshold=.1, min_area=1., cancel=None):
    check(cancel)
    folder = Path(folder)
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("결과를 저장할 빈 폴더가 필요합니다")
    paths = [Path(source)] + ([Path(middle)] if middle is not None else []) + [Path(reference)]
    days = _dates(dates, len(paths))
    if len({(p.stat().st_dev, p.stat().st_ino) for p in paths}) != len(paths):
        raise InputError("같은 표고 파일을 다른 시기로 중복 지정할 수 없습니다")
    datum = datum.strip()
    if not datum or datum.casefold() in ("미지정", "미확인", "없음", "unknown", "none", "n/a", "-"):
        raise InputError("공통 표고 기준을 확인하세요")
    if not (0 <= threshold <= 10000 and 0 <= min_area <= 1e12):
        raise InputError("변화 기준과 구역 면적을 확인하세요")
    try:
        with np.errstate(invalid="raise", over="raise"):
            grids, crs, transform, clipped, files, bias = _inputs(paths, datum, cancel)
            missing = [int((~np.isfinite(z)).sum()) for z in grids]
            valid = np.logical_and.reduce([np.isfinite(z) for z in grids])
            if not valid.any():
                raise InputError("모든 시기에 공통으로 유효한 칸이 없습니다")
            area = transform.a * -transform.e
            periods = []
            pairs = [(0, 1, "first_middle"), (1, 2, "middle_last")] if middle else []
            pairs.append((0, len(grids) - 1, "change"))
            for a, b, name in pairs:
                check(cancel)
                diff = np.where(valid, grids[b] - grids[a], np.nan)
                tags = dict(earlier=days[a].isoformat(), later=days[b].isoformat(),
                            vertical_datum=datum, threshold_m=threshold, sign="later - earlier")
                _write(folder / (name + ".tif"), diff, crs, transform, tags)
                review = _review(diff, grids[a], grids[b], threshold, bias[a] + bias[b])
                periods.append(_period(days[a], days[b], diff, area, review))
            del grids
            result, zones = _zones(diff, review, area, min_area, transform, cancel)
            _write(folder / "zones.tif", result, crs, transform, dict(**tags, min_area_m2=min_area), True)
            total = periods[-1]
            stats = dict(crs=crs.to_string(), datum=datum, periods=periods, threshold_m=threshold,
                         min_area_m2=min_area, zones=len(zones), partial_overlap=clipped, cells=valid.size,
                         missing_by_date=missing, valid_cells=int(valid.sum()), preview="change.png",
                         assessment=(f"전체 기간 하강 {total['down_m2']:,.2f} ㎡ · 상승 {total['up_m2']:,.2f} ㎡"
                                     f" · 검토 {len(zones):,}구역 · 공통 유효 {int(valid.sum()):,}/{valid.size:,}칸"
                                     + (" · 일부 겹침" if clipped else "")))
            publish(folder, diff, review, transform, stats, zones, cancel)
    except (rasterio.errors.RasterioError, FloatingPointError, OverflowError) as exc:
        raise InputError(f"표고 격자의 파일 형식과 수치 범위를 확인하세요. {exc}") from exc
    check(cancel)
    if any(_stamp(p) != stamp for p, stamp in files.items()):
        raise InputError("계산 중 원본 표고 또는 마스크가 변경되었습니다")
    return stats
