"""직접 고른 파일만 새 실행 폴더에 모으고 재계산용 상대 경로 설정을 만든다."""
from dataclasses import dataclass
from pathlib import Path
import shutil
from math import isfinite

import laspy
import rasterio

from .config import decoded
from .design_road import _label
from .design_task import _file, _publish, _save
from .earthwork import _stamp, _validate
from .precision_inputs import _settings, evaluate
from .surface_model import _files
from .terrain import _crs, grid_layout
from .tin_mesh import check


@dataclass(frozen=True)
class Selection:
    first: Path
    second: Path
    datum: str
    sections: Path | None = None
    checkpoints: Path | None = None
    first_points: Path | None = None
    second_points: Path | None = None
    names: tuple[str, str] = ("KPG", "Matic")
    ground: tuple[int, int] = (2, 2)
    steps: tuple[float, ...] = (.25, .5, 1.)
    limit: float | None = None
    epsg: int | None = None


def _surface(path, datum, steps):
    ext = path.suffix.lower()
    if ext in (".las", ".laz"):
        if not steps or any(type(s) not in (int, float) or not isfinite(s) or not .01 <= s <= 100 for s in steps):
            raise ValueError("점군 격자 간격을 입력하세요")
        with laspy.open(path) as src:
            crs = _crs(src.header)
            step = min(steps)
            _, west, north, width, height = grid_layout(src.header, step)
            bounds = west*step, (north+1-height)*step, (west+width)*step, (north+1)*step
        return "cloud", crs, bounds, [path]
    if ext in (".tif", ".tiff"):
        with rasterio.open(path, driver="GTiff") as src:
            crs = _validate(src, datum)
            if src.res[0] != src.res[1]:
                raise ValueError("정사각형 셀의 DTM을 선택하세요")
            parts = [_file(p) for p in _files(src)]
            if any(p.parent != path.parent for p in parts):
                raise ValueError("DTM과 보조 파일을 같은 폴더에 두세요")
            return "dtm", crs, tuple(src.bounds), parts
    raise ValueError("LAS, LAZ 또는 지면 표고 GeoTIFF를 선택하세요")


def prepare(pick):
    """조사 단계에는 파일 사본과 결과를 만들지 않는다."""
    datum = _label(pick.datum, "두 지형과 실측의 공통 표고 기준")
    first, second = _file(pick.first), _file(pick.second)
    if first.samefile(second):
        raise ValueError("서로 다른 두 지형 파일을 선택하세요")
    info = [_surface(p, datum, pick.steps) for p in (first, second)]
    crs = info[0][1]
    if not crs.equals(info[1][1]) or crs.to_epsg() is None:
        raise ValueError("두 지형의 수평 좌표계가 다르거나 EPSG가 없습니다")
    code = crs.to_epsg()
    if pick.epsg is not None and code != pick.epsg:
        raise ValueError("확인한 EPSG와 지형의 좌표계가 다릅니다")
    left, bottom, right, top = zip(info[0][2], info[1][2])
    bounds = [max(left), max(bottom), min(right), min(top)]
    if bounds[0] >= bounds[2] or bounds[1] >= bounds[3]:
        raise ValueError("두 지형의 평면 범위가 겹치지 않습니다")

    sources = {}

    def add(path, key):
        p = _file(path)
        target = f"{key}/{p.name}"
        sources[target] = p
        return target

    def csv_file(path, key):
        if path.suffix.lower() != ".csv":
            raise ValueError("정리표는 CSV로 지정하세요")
        return add(path, key)

    cfg = dict(format="KPG-precision/1", epsg=code, datum=datum, runs=[])
    if pick.sections:
        cfg["sections"] = csv_file(pick.sections, "sections")
        if pick.limit is not None:
            cfg["review_limit_m"] = pick.limit
    else:
        if pick.limit is not None:
            raise ValueError("표고차 후보 기준은 실측 횡단이 있어야 적용됩니다")
        cfg["terrain_only"] = True
    point_files = (pick.checkpoints, pick.first_points, pick.second_points)
    if any(point_files):
        if not all(point_files):
            raise ValueError("검사점 비교에는 원측량표와 처리판별 성과표 두 개가 모두 필요합니다")
        master, a, b = map(_file, point_files)
        if master.samefile(a) or master.samefile(b) or a.samefile(b):
            raise ValueError("서로 다른 원측량표와 두 처리판의 성과표를 선택하세요")
        cfg["checkpoints"] = csv_file(master, "survey")
    for i, (kind, _, _, files) in enumerate(info):
        key = f"run{i+1}"
        row = dict(name=pick.names[i], epsg=code, datum=datum)
        row[kind] = add(files[0], key)
        for file in files[1:]:
            add(file, key)
        if kind == "cloud":
            cfg.update(resolutions_m=list(pick.steps), bounds_m=bounds)
            row["ground_class"] = pick.ground[i]
        if pick.checkpoints:
            row["points"] = csv_file(point_files[i+1], key+"-points")
        cfg["runs"].append(row)
    _settings(cfg)
    return cfg, sources, bounds


def compare_files(output, pick, cancel=None, progress=None):
    check(cancel)
    cfg, sources, _ = prepare(pick)
    stamps = {file: _stamp(file) for file in sources.values()}

    def build(folder):
        inputs = folder/"inputs"
        size = sum(stamp[2] for stamp in stamps.values())
        if size >= shutil.disk_usage(folder).free:
            raise ValueError(f"입력 사본에 {size/2**30:.2f} GiB 이상의 여유 공간이 필요합니다")
        for name, file in sources.items():
            check(cancel)
            if progress:
                progress("입력 사본 준비 중  "+file.name)
            target = inputs/name
            target.parent.mkdir(parents=True, exist_ok=True)
            if file.suffix.lower() == ".csv":
                text, _ = decoded(file)
                target.write_text(text, encoding="utf-8-sig", newline="")
            else:
                with file.open("rb") as src, target.open("xb") as dst:
                    while data := src.read(4*1024**2):
                        check(cancel)
                        dst.write(data)
        if any(_stamp(p) != stamp for p, stamp in stamps.items()):
            raise ValueError("사본을 만드는 동안 입력 파일이 바뀌었습니다")
        path = inputs/"compare.json"
        _save(path, cfg)
        return evaluate(path, folder, cancel, progress)
    return _publish(output, "precision", build)
