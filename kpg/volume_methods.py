"""같은 두 TIN의 공통 면에서 삼각망법, 격자법, 평균단면법을 비교한다."""
import csv
from math import isclose, ulp
from pathlib import Path

import numpy as np
from shapely.errors import GEOSException

from .config import InputError
from .tin_mesh import check
from . import volume_methods_geometry as geom
from . import volume_methods_integral as integral


def _options(axis, spacing, cell):
    if axis not in ("x", "y"):
        raise InputError("측점 진행 축은 x(동쪽) 또는 y(북쪽)입니다")
    if (type(spacing) not in (int, float) or not .001 <= spacing <= 100000
            or type(cell) not in (int, float) or not .001 <= cell <= 10000):
        raise InputError("단면 간격(0.001~100000 m)과 격자 한 변(0.001~10000 m)을 확인하세요")


def _summary(a, b, axis, spacing, cell, intervals, origin, domain, grid):
    lo, bottom, hi, top = domain.bounds
    lo, hi = float(lo+origin[0]), float(hi+origin[0])
    bottom, top = float(bottom+origin[1]), float(top+origin[1])
    west, south, east, north = (lo, bottom, hi, top) if axis == "x" else (bottom, lo, top, hi)
    stats = integral.totals(intervals)
    area = domain.area
    if not stats["tin_area"] or not isclose(stats["tin_area"], area, rel_tol=1e-8):
        raise InputError("삼각형 교차 적분과 별도로 구한 공통 영역의 면적이 다릅니다")
    stats.update(common_area=area, source_area=a.area, reference_area=b.area, axis=axis,
                 spacing=float(spacing), cell=float(cell), width=grid.shape[1], height=grid.shape[0],
                 intervals=len(intervals), crs=a.crs, datum=a.datum, source_faces=len(a.vertices),
                 reference_faces=len(b.vertices), source_excluded=a.excluded, reference_excluded=b.excluded,
                 source_options=a.options, reference_options=b.options,
                 west=west, east=east, south=south, north=north, source_sha256=a.digest, reference_sha256=b.digest,
                 preview="methods.png", sign="source - reference")
    warnings = []
    for key, label, mesh in (("source", "기존", a), ("reference", "계획", b)):
        loss = mesh.area-area
        if not isclose(mesh.area, area, rel_tol=1e-9):
            if loss < 0:
                raise InputError("공통 영역이 원본 유효 면적보다 큽니다")
            warnings.append(f"{label} TIN에서 공통 영역 밖 {loss:,.4f} ㎡를 제외했습니다.")
        stats[key+"_missing"] = max(0., loss)
        if mesh.excluded:
            warnings.append(f"{label} TIN 작성 때 제외된 {mesh.excluded:,}개 면은 사용하지 않습니다.")
    for setting, label in (("max_edge", "최대 변 길이"), ("max_slope", "최대 경사각"), ("stride", "격자 표본 간격")):
        if a.options[setting] != b.options[setting]:
            warnings.append(f"기존과 계획의 TIN {label} 설정이 다릅니다. "
                            f"{a.options[setting]:g}, {b.options[setting]:g}")
    for method, label in (("grid", "격자법"), ("section", "평균단면법")):
        used = stats[method+"_area"]
        missing = area-used
        if isclose(used, area, rel_tol=1e-9):
            missing = 0.
        if missing < 0:
            raise InputError(f"{label}의 적용 면적이 공통 영역을 초과합니다")
        stats[method+"_missing"] = missing
        if not used:
            warnings.append(f"{label} 적용 면적이 없어 수량을 비웠습니다. 간격과 진행 방향을 확인하세요.")
        elif missing:
            warnings.append(f"{label} 미적용 {missing:,.4f} ㎡. 같은 범위의 TIN 적분량과 비교하세요.")
    empty = sum(not row["tin_area"] for row in intervals)
    if empty:
        warnings.append(f"공통 면적이 없는 {empty:,}개 구간은 수량을 산출하지 않았습니다.")
    stats["warnings"] = warnings
    stats["assessment"] = (f"공통 면적 {area:,.2f} ㎡, TIN 절토 {stats['tin_cut']:,.2f} ㎥, "
                           f"성토 {stats['tin_fill']:,.2f} ㎥. 확인 사항 {len(warnings)}건")
    return stats


def _calculate(a, b, axis, spacing, cell, cancel):
    first, second, domain, origin = geom.common_domain(a, b, axis, cancel)
    lo, bottom, hi, top = domain.bounds
    along = 8*max(ulp(origin[0]+lo), ulp(origin[0]+hi))
    across = 8*max(ulp(origin[1]+bottom), ulp(origin[1]+top))
    stations = geom.divisions(lo, hi, spacing, geom.MAX_INTERVALS, "단면 구간 수", along)
    cols = geom.divisions(lo, hi, cell, geom.MAX_SIDE, "격자 진행 방향 칸 수", along)
    rows = geom.divisions(bottom, top, cell, geom.MAX_SIDE, "격자 횡방향 칸 수", across)
    values = geom.grid_samples(first, second, domain, cols, rows, cancel)
    bands = geom.grid_bands(values, rows)
    sections = geom.section_bands(domain, stations, cancel)
    intervals, locations = integral.calculate(
        geom.overlays(first, second, cancel), origin[0], stations, sections, values, cols, rows, bands, cancel)
    # 보고용 지도는 진행 축과 관계없이 첫 행이 북쪽, 첫 열이 서쪽이다.
    grid = np.ascontiguousarray((values.T if axis == "x" else values)[::-1])
    stats = _summary(a, b, axis, spacing, cell, intervals, origin, domain, grid)
    return stats, intervals, locations, grid, domain


def build(source: Path, folder: Path, *, reference: Path, axis="x", spacing=5., cell=.5, cancel=None):
    """원래 측점 파일을 다시 해석하지 않고 검증된 결과의 유효한 삼각형만 읽는다."""
    from .volume_report import publish

    check(cancel)
    _options(axis, spacing, cell)
    folder, source, reference = Path(folder), Path(source), Path(reference)
    if source.resolve() == reference.resolve():
        raise InputError("기존과 계획의 서로 다른 TIN 결과 폴더를 선택하세요")
    if folder.is_symlink() or not folder.is_dir() or any(folder.iterdir()):
        raise InputError("토공량을 저장할 빈 결과 폴더가 필요합니다")
    try:
        a = geom.Surface.read(source, cancel)
        b = geom.Surface.read(reference, cancel)
        stats, intervals, stations, grid, domain = _calculate(a, b, axis, spacing, cell, cancel)
    except (csv.Error, GEOSException) as exc:
        raise InputError("TIN의 삼각형 표 또는 유효 영역의 기하를 확인하세요") from exc
    check(cancel)
    publish(folder, stats, intervals, stations, grid, cancel=cancel, domain=domain)
    a.verify(cancel)
    b.verify(cancel)
    check(cancel)
    return stats
