"""대조표 입출력과 지면 표본. 지형 생성의 셀 배정과 결측 판정을 재사용한다."""
from math import floor, isfinite
from pathlib import Path

import laspy
import numpy as np
import rasterio
from rasterio.windows import Window

from . import precision
from .cloud_index import hash_file
from .crs import projected
from .design_road import _label
from .design_task import _file, _publish
from .earthwork import _read, _validate
from .evidence import read_record
from .office_report import export
from .precision_grid import save_grid
from .surface_model import _files
from .terrain import CHUNK, _cell, _crs, _grids, grid_layout
from .tin_mesh import check


def _fields(row, required, allowed=""):
    if not isinstance(row, dict) or not set(required.split()) <= row.keys() <= set((required+" "+allowed).split()):
        raise ValueError(f"정밀도 대조 입력 항목을 확인하세요. 필수 [{required}] 선택 [{allowed}]")


def _density(path, crs, extent, ground, cancel):
    w, s, e, n = extent
    total = classified = 0
    with laspy.open(path) as src:
        if not _crs(src.header).equals(crs):
            raise ValueError(f"점군의 좌표계가 다릅니다. {path.name}")
        for chunk in src.chunk_iterator(CHUNK):
            check(cancel)
            x, y = np.asarray(chunk.x), np.asarray(chunk.y)
            use = ((np.asarray(chunk.withheld) == 0) & (x >= w) & (x < e) & (y >= s) & (y < n))
            total += int(use.sum())
            classified += int((use & (np.asarray(chunk.classification) == ground)).sum())
    area = (e-w)*(n-s)
    return dict(area_m2=area, points=total, ground_points=classified, density_m2=total/area,
                ground_density_m2=classified/area)


def _sample_cloud(path, crs, ground, step, samples, cancel, folder, record, name):
    with laspy.open(path) as src:
        tol, west, north, width, height = grid_layout(src.header, step)
    actual, transform, _, dtm, _ = _grids(path, step, ground, cancel)
    if not actual.equals(crs):
        raise ValueError("지면 격자의 좌표계가 다릅니다")
    save_grid(folder, record, name, transform, width, height, cancel, data=dtm, tol=tol)
    values = []
    for p in samples:
        col = int(_cell(p["e_m"], tol[0], step))-west
        row = north-int(_cell(p["n_m"], tol[1], step))
        z = float(dtm[row, col]) if 0 <= row < height and 0 <= col < width else None
        values.append(z if z is not None and isfinite(z) else None)
    return values


def _sample_native(path, crs, datum, samples, cancel, folder, record, name, tracked, base):
    """원본 해상도에서 해당 셀을 읽되 외부 마스크와 NoData 표식을 함께 확인한다."""
    values = [None]*len(samples)
    with rasterio.open(path, driver="GTiff") as src:
        if not _validate(src, datum).equals(crs) or src.res[0] != src.res[1]:
            raise ValueError("대조 DTM은 같은 좌표계의 정사각형 셀이 필요합니다")
        for part in _files(src)[1:]:
            sidecar = _file(part)
            if not sidecar.is_relative_to(base):
                raise ValueError("DTM 보조 파일이 설정 폴더 밖에 있습니다")
            if sidecar not in tracked:
                tracked[sidecar] = hash_file(sidecar, cancel)
        save_grid(folder, record, name, src.transform, src.width, src.height, cancel, source=src)
        tiles = {}
        t = src.transform
        for i, p in enumerate(samples):
            x, y = (p["e_m"]-t.c)/t.a, (p["n_m"]-t.f)/t.e
            row, col = floor(y), floor(x)
            if 0 <= row < src.height and 0 <= col < src.width:
                tiles.setdefault((row//256, col//256), []).append((i, row, col))
        for (tr, tc), positions in tiles.items():
            check(cancel)
            r, c = tr*256, tc*256
            tile = Window(c, r, min(256, src.width-c), min(256, src.height-r))
            grid = _read(src, Window(0, 0, src.width, src.height), tile)
            for i, row, col in positions:
                z = float(grid[row-r, col-c])
                if isfinite(z):
                    values[i] = z
        return src.res[0], values


def _settings(cfg):
    _fields(cfg, "format epsg datum runs", "checkpoints sections bounds_m resolutions_m review_limit_m terrain_only")
    if cfg["format"] != "KPG-precision/1" or type(cfg["epsg"]) is not int:
        raise ValueError("KPG-precision/1 형식과 공통 EPSG 번호를 확인하세요")
    _label(cfg["datum"], "공통 표고 기준")
    runs = cfg["runs"]
    if not isinstance(runs, list) or not 1 <= len(runs) <= 8:
        raise ValueError("처리판 1~8개를 지정하세요")
    terrain_only = cfg.get("terrain_only", False)
    if type(terrain_only) is not bool or (terrain_only and ("sections" in cfg or len(runs) < 2)):
        raise ValueError("실측 횡단 없는 지형 대조에는 두 개 이상의 처리판이 필요합니다")
    if "review_limit_m" in cfg:
        limit = cfg["review_limit_m"]
        if "sections" not in cfg or type(limit) not in (float, int) or not isfinite(limit) or limit <= 0:
            raise ValueError("실측 횡단과 양수인 보완 후보 높이차 기준이 필요합니다")
    labels = {"실측"}
    for run in runs:
        _fields(run, "name epsg datum", "points cloud ground_class dtm")
        label = _label(run["name"], "처리판 이름").casefold()
        if label in labels:
            raise ValueError("처리판 이름 중복 또는 예약어 실측")
        labels.add(label)
        if type(run["epsg"]) is not int or run["epsg"] != cfg["epsg"] or run["datum"] != cfg["datum"]:
            raise ValueError("처리판과 공통 좌표계 또는 표고 기준이 다릅니다")
        if (("points" in run) != ("checkpoints" in cfg) or ("sections" in cfg or terrain_only) != bool({"cloud", "dtm"} & run.keys())
                or not {"points", "cloud", "dtm"} & run.keys()):
            raise ValueError("모든 처리판에 기준표에 대응하는 점 표와 지형을 지정하세요")
        if "cloud" in run or "ground_class" in run:
            if ("cloud" not in run or type(run.get("ground_class")) is not int
                    or not 0 <= run["ground_class"] <= 255):
                raise ValueError("점군과 지면 분류 번호를 확인하세요")
    def numeric(x):
        return type(x) in (int, float) and isfinite(x)

    if any("cloud" in run for run in runs):
        bounds, steps = cfg.get("bounds_m"), cfg.get("resolutions_m")
        if (not isinstance(bounds, list) or len(bounds) != 4 or not all(map(numeric, bounds))
                or not bounds[0] < bounds[2] or not bounds[1] < bounds[3]):
            raise ValueError("밀도 대조 범위는 서·남·동·북 순으로 입력하세요")
        if (not isinstance(steps, list) or not 1 <= len(steps) <= 8
                or not all(numeric(v) and .01 <= v <= 100 for v in steps) or len(set(steps)) != len(steps)):
            raise ValueError("서로 다른 지면 격자 간격을 1~8개 지정하세요")
    elif "resolutions_m" in cfg or "bounds_m" in cfg:
        raise ValueError("점군을 쓸 때만 밀도 범위와 지면 격자 간격을 지정하세요")
    return projected(cfg["epsg"])[0]


def evaluate(path, folder, cancel=None, progress=None):
    from .precision_report import render

    path = _file(Path(path))
    tracked = {path: hash_file(path, cancel)}
    cfg = read_record(path)
    crs = _settings(cfg)
    record = dict(format="KPG-precision-result/1", epsg=cfg["epsg"], datum=cfg["datum"],
                  bounds_m=cfg.get("bounds_m"), statistics=[], checkpoints=[], densities=[],
                  terrain=[], surfaces=[], profiles=[], sections=[], holds=[], inputs=[],
                  review_limit_m=cfg.get("review_limit_m"), ranking=[], candidates=[], layers=[])

    def source(name, types):
        if (not isinstance(name, str) or not name.strip() or Path(name).suffix.lower() not in types.split()
                or Path(name).is_absolute() or ".." in Path(name).parts):
            raise ValueError(f"설정 폴더 아래의 상대 파일명을 사용하세요. {types}")
        file = _file(path.parent / name)
        if not file.is_relative_to(path.parent):
            raise ValueError("설정 폴더 밖 입력입니다")
        if file not in tracked:
            tracked[file] = hash_file(file, cancel)
        return file

    if "checkpoints" in cfg:
        master = source(cfg["checkpoints"], ".csv")
        survey = precision.points(master)
        trials = {}
        for run in cfg["runs"]:
            table = source(run["points"], ".csv")
            if master.samefile(table):
                raise ValueError("원측량표를 처리판 성과로 사용할 수 없습니다")
            trials[run["name"]] = precision.points(table)
        stats, detail = precision.checkpoints(survey, trials)
        if stats[0]["independent"] != stats[0]["common"]:
            record["holds"].append("공통 검사점 부족 · 누락과 점 용도 확인")
        record.update(statistics=stats, checkpoints=detail)
    samples = []
    if "sections" in cfg:
        samples = precision.survey_sections(source(cfg["sections"], ".csv"))
        models = sum(("dtm" in r) + ("cloud" in r)*len(cfg.get("resolutions_m", [])) for r in cfg["runs"])
        if len(samples)*(1+models) > 100000:
            raise ValueError("횡단 높이표가 10만 행을 넘습니다. 시험할 처리판이나 격자 간격을 나눠 주세요")
        z = [p["z_m"] for p in samples]
        reference = precision.quantity(samples, z)
        precision.terrain_result(record, samples, reference, "실측", "실측 횡단", None, z)
    if samples or cfg.get("terrain_only"):
        for item in cfg["runs"]:
            name = item["name"]
            if "cloud" in item:
                cloud = source(item["cloud"], ".las .laz")
                ground = item["ground_class"]
                if progress:
                    progress(f"{name} 지면점과 밀도 대조 중")
                density = _density(cloud, crs, cfg["bounds_m"], ground, cancel)
                if not density["ground_points"]:
                    record["holds"].append(name+" · 공통 밀도 범위 내 지면점 없음")
                record["densities"].append(dict(run=name, ground_class=ground, **density))
                for step in cfg["resolutions_m"]:
                    check(cancel)
                    values = _sample_cloud(cloud, crs, ground, step, samples, cancel, folder, record, name)
                    if samples:
                        precision.terrain_result(record, samples, reference, name, "지면점 평균", step, values)
            if "dtm" in item:
                step, values = _sample_native(source(item["dtm"], ".tif .tiff"), crs, cfg["datum"], samples,
                                              cancel, folder, record, name, tracked, path.parent)
                if samples:
                    precision.terrain_result(record, samples, reference, name, "원본 DTM", step, values)
        if any(r["cut_m3"] is None for r in record["terrain"]):
            record["holds"].append("지형 결측 · 해당 판의 총량 보류, 유효점이 다른 오차의 순위 비교 금지")
    for file, digest in tracked.items():
        if file.is_symlink() or hash_file(file, cancel) != digest:
            raise ValueError(f"계산 중 입력이 바뀌었습니다. {file.name}")
        record["inputs"].append(dict(path=file.relative_to(path.parent).as_posix(), sha256=digest))
    if record["candidates"]:
        from .design_audit_io import _csv_report
        _csv_report(folder/"recheck.csv", list(record["candidates"][0]), record["candidates"])
    return export(folder, "precision", record, lambda book: render(book, record, cancel), cancel)


def compare(output, config, cancel=None, progress=None):
    return _publish(output, "precision", lambda folder: evaluate(config, folder, cancel, progress))
