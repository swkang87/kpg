"""ODX 지역 ENU 재구성에서 원본 사진 후보를 찾고 카메라 보정 결과를 검토한다."""
from dataclasses import dataclass, field
from pathlib import Path
import re

import laspy
import numpy as np
from pyproj.exceptions import ProjError

from . import coverage_camera as camera
from . import camera_audit_tracks as tracks
from .cloud_index import hash_file
from .config import InputError
from .coverage import _table
from .dji_meta import photo_data
from .engine import CLOUD, _folder
from .terrain import _crs


_TOP = "opensfm/reconstruction.topocentric.json"
_PLAIN = "opensfm/reconstruction.json"
_STATS = "opensfm/stats/stats.json"
_TRACKS = "opensfm/tracks.csv"
_MODELS = "opensfm/camera_models.json"
_ERRORS = (ArithmeticError, AttributeError, KeyError, TypeError, ValueError, OSError, ProjError,
           laspy.errors.LaspyException)


def _stamp(path):
    if path.resolve() != path or path.is_symlink():
        raise InputError(f"링크를 거치지 않는 원본 파일을 지정하세요. {path.name}")
    if not path.exists():
        return None
    if not path.is_file():
        raise InputError(f"일반 파일이 필요합니다. {path.name}")
    st = path.stat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _verify(stamps):
    for path, stamp in stamps.items():
        if _stamp(path) != stamp:
            raise InputError(f"원본이 변경되었습니다. 다시 여세요. {path.name}")


def _inputs(source):
    """배치 재개 시 관련 파일 목록과 해시를 대조할 수 있다."""
    files = {}
    for name in (CLOUD, _TOP, _PLAIN, _MODELS, _STATS, _TRACKS, "opensfm/image_list.txt", "log.json"):
        path = source / name
        stamp = _stamp(path)
        if stamp:
            files[path] = stamp
    folder = source / "images"
    if folder.exists() or folder.is_symlink():
        for path in _folder(folder).iterdir():
            if path.suffix.lower() in (".jpeg", ".jpg"):
                files[path] = _stamp(path)
    return files


@dataclass(frozen=True)
class Candidate:
    image: str
    path: Path
    x: float
    y: float
    width: int
    height: int
    distance: float
    margin: float
    verified: bool
    _stamps: dict = field(default_factory=dict, repr=False, compare=False)

    def check(self):
        _verify(self._stamps)


@dataclass
class _Shot:
    origin: np.ndarray
    rotation: np.ndarray
    lens: tuple
    width: int
    height: int

    def pixels(self, points):
        u, v, front = camera.project_normalized(points, self.origin, self.rotation, self.lens)
        scale = max(self.width, self.height)
        return u*scale + (self.width-1)/2, v*scale + (self.height-1)/2, front


def _geometry(source, warnings, *, audit=False, cancel=None):
    if not _stamp(source / CLOUD):
        raise InputError("프로젝트의 원본 점군 LAZ로 투영 좌표계를 확인해야 합니다")
    with laspy.open(source / CLOUD) as cloud:
        crs = _crs(cloud.header).to_2d()
        if not cloud.header.point_count:
            raise InputError("비어 있는 원본 점군입니다")
    part, shots = camera._record(source, warnings, keep_points=audit)
    if not shots or not part.get("reference_lla"):
        raise InputError("기준 위경도와 정렬 사진이 있는 opensfm/reconstruction.topocentric.json이 필요합니다")
    to_local, to_map = camera._transforms(part["reference_lla"], crs)
    rows, models, seen = {}, {}, set()
    for name, shot in shots.items():
        camera.check(cancel)
        if re.search(r'[:*?"<>|]', name) or name.casefold() in seen:
            raise InputError(f"사진명이 잘못됐거나 중복입니다. {name}")
        seen.add(name.casefold())
        row = rows[name] = dict(image=name, camera=shot.get("camera"), status="정렬")
        if "translation" not in shot or "rotation" not in shot:
            row["note"] = "자세 정보 없음"
            continue
        origin, rotation = camera._pose(shot, to_map, row)
        if audit:
            row["_origin"] = origin
        model = part.get("cameras", {}).get(shot.get("camera"))
        lens = camera._lens(model)
        if not lens:
            row["note"] = "카메라 모델 미지원 또는 보정값 누락"
        elif shot.get("orientation", 1) != 1:
            row["note"] = "회전된 원본 방향 미지원"
        elif any(type(model[k]) is not int for k in ("width", "height")):
            raise InputError("보정한 사진의 가로·세로 크기는 정수여야 합니다")
        else:
            models[name] = _Shot(origin, rotation, lens, model["width"], model["height"])
    if len(models) < len(shots):
        warnings.append(f"카메라 자세·방향·보정값을 확인할 수 없는 사진 {len(shots)-len(models)}장")
    return crs, to_local, to_map, part, rows, models


class CameraSet:
    """원본 점군과 같은 투영 좌표계의 (E,N,Z)를 사진 좌상단 픽셀 중심 (0,0) 기준으로 계산한다."""

    def __init__(self, source: Path, cancel=None, *, photos: Path | None = None):
        camera.check(cancel)
        self.source = _folder(Path(source))
        self._originals = self.source / "images"
        if self._originals.exists() or self._originals.is_symlink():
            _folder(self._originals)
        self._photos = _folder(Path(photos)) if photos else self._originals
        self._stamps = {self.source / n: _stamp(self.source / n) for n in (CLOUD, _TOP, _PLAIN)}
        self.warnings = []
        self._cache = {}
        try:
            crs, self._local, _, _, _, self._models = _geometry(self.source, self.warnings, cancel=cancel)
        except InputError:
            raise
        except _ERRORS as exc:
            raise InputError(f"카메라 정렬 기록을 확인하세요. {exc}") from exc
        if not self._models:
            raise InputError("투영 가능한 정렬 카메라가 없습니다. 모델과 원본 방향을 확인하세요")
        self.crs = crs.to_string()
        camera.check(cancel)
        self.check()

    def check(self):
        _verify(self._stamps)
        for _, _, stamps in self._cache.values():
            _verify(stamps)

    def _image(self, name, shot, cancel):
        if name in self._cache:
            return self._cache[name]
        path, original = self._photos / name, self._originals / name
        stamps = {p: _stamp(p) for p in (path, original)}
        if not stamps[path]:
            raise InputError("사진 파일 없음")
        info = photo_data(path, metadata=False)
        if (info["width"], info["height"]) != (shot.width, shot.height) or info["orientation"] not in (1, None):
            raise InputError("사진 크기나 EXIF 방향 불일치")
        verified = bool(stamps[original])
        if verified and path != original and hash_file(path, cancel) != hash_file(original, cancel):
            raise InputError("처리 사본과 원본 사진의 SHA-256 불일치")
        _verify(stamps)
        self._cache[name] = path, verified, stamps
        return self._cache[name]

    def candidates(self, xyz, cancel=None) -> list[Candidate]:
        camera.check(cancel)
        self.check()
        try:
            point = np.asarray(xyz, dtype=float)
            if point.shape != (3,) or not np.isfinite(point).all():
                raise InputError("점군의 유효한 동·북·높이 좌표가 필요합니다")
            local = self._local(*point)
        except (ProjError, TypeError, ValueError) as exc:
            raise InputError("점군의 좌표와 좌표계를 확인하세요") from exc
        candidates = []
        for name, shot in self._models.items():
            camera.check(cancel)
            x, y, front = shot.pixels(local)
            u, v = float(x[0]), float(y[0])
            w, h = shot.width, shot.height
            if not front[0] or not (-.5 <= u < w-.5 and -.5 <= v < h-.5):
                continue
            try:
                path, verified, stamps = self._image(name, shot, cancel)
            except (InputError, OSError, SyntaxError, ValueError) as exc:
                warning = f"{name} 제외. {exc}"
                if warning not in self.warnings:
                    self.warnings.append(warning)
                continue
            distance = float(np.linalg.norm(local[0]-shot.origin))
            margin = min(u+.5, w-.5-u, v+.5, h-.5-v)
            candidates.append(Candidate(name, path, u, v, w, h, distance, margin, verified,
                                        {**self._stamps, **stamps}))
        self.check()
        return sorted(candidates, key=lambda c: (-c.margin/min(c.width, c.height), c.distance, c.image))


_POSITION = ("image", "status", "camera", "file_status", "easting_m", "northing_m", "height_m",
             "heading_deg", "tilt_deg", "gps_easting_m", "gps_northing_m", "gps_height_m",
             "delta_e_m", "delta_n_m", "delta_up_m", "horizontal_m", "distance_m", "position_review",
             *tracks.Totals().summary(), "note")
_MODEL = ("camera", "projection_type", "width", "height", "parameter", "initial", "calibrated", "delta")


def _parameters(source, part, warnings):
    path = source / _MODELS
    prior = camera._read(path) if path.is_file() else {}
    rows = []
    for key, model in part.get("cameras", {}).items():
        initial = prior.get(key, {})
        axes = ("width", "height", "projection_type")
        if not initial or any(initial.get(k) != model.get(k) for k in axes):
            initial = {}
            warnings.append(f"같은 카메라 초기값을 확인할 수 없습니다. {key}")
        for name in ("focal", "focal_x", "focal_y", "c_x", "c_y", "k1", "k2", "k3", "p1", "p2"):
            if name not in model:
                continue
            a, b = initial.get(name), model[name]
            if any(type(v) not in (int, float) or not np.isfinite(v) for v in ([b] if a is None else [a, b])):
                raise InputError(f"카메라 보정값이 유한하지 않습니다. {key} / {name}")
            rows.append(dict(camera=key, parameter=name, **{k: model.get(k) for k in axes},
                             initial=a, calibrated=b, delta=b-a if a is not None else None))
    return rows


def _position(row, shot, to_map, limit):
    """OpenSfM이 보관한 초기 GPS 위치에서 보정 광심까지의 차이를 지역 ENU에서 계산한다."""
    origin = row.pop("_origin", None)
    if shot.get("gps_position") is None:
        return
    gps = np.asarray(shot["gps_position"], dtype=float)
    if gps.shape != (3,) or not np.isfinite(gps).all():
        raise InputError(f"카메라 초기 위치가 잘못되었습니다. {row['image']}")
    e, n, h = to_map(gps)
    row.update(gps_easting_m=e, gps_northing_m=n, gps_height_m=h)
    if origin is None:
        return
    de, dn, du = origin - gps
    distance = float(np.linalg.norm(origin - gps))
    row.update(delta_e_m=de, delta_n_m=dn, delta_up_m=du, horizontal_m=float(np.hypot(de, dn)), distance_m=distance,
               position_review=None if limit is None else ("기준 초과" if distance > limit else "기준 이내"))


def _audit(source, folder, position, residual, cancel):
    from .camera_audit_plot import draw

    files = _inputs(source)
    warnings, evidence = [], []
    crs, _, to_map, part, rows, models = _geometry(source, warnings, audit=True, cancel=cancel)
    shots = part["shots"]
    summary = dict(preview="camera_audit.png", crs=crs.to_string(), aligned=len(shots), warnings=warnings,
                   position=position, residual=residual, **tracks.Totals().summary())
    names, disk, _ = camera._diagnostics(source, shots, summary, evidence)
    params = _parameters(source, part, warnings)
    _table(folder / "camera_models.csv", _MODEL, params, cancel)
    totals = {image: tracks.Totals() for image in models}
    observations = tracks.residuals(source / _TRACKS, part.get("points"), models, totals, summary, residual, cancel)
    _table(folder / "camera_residuals.csv", tracks.FIELDS, observations, cancel)
    if (source / _STATS).is_file():
        stats = camera._read(source / _STATS)["reconstruction_statistics"]
        summary.update(reported_observations=stats.get("observations_count"),
                       reported_mean_px=stats.get("reprojection_error_pixels"))
        if (summary["observations"] and summary["reported_observations"] is not None
                and summary["observations"] != summary["reported_observations"]):
            warnings.append("재계산한 관측 수와 OpenSfM 집계가 다릅니다. 제외 관측과 자료 출처를 확인하세요")
    if summary.get("missing_point"):
        evidence.append(dict(source=_TRACKS, image="", message=f"복원된 연결점이 없어 제외한 관측 {summary['missing_point']}건"))
    for name in sorted(names):
        camera.check(cancel)
        row = rows.setdefault(name, dict(image=name, status="미정렬", note="OpenSfM shots에 없음"))
        row["file_status"] = "있음" if name in disk else "미확인"
        if name in shots:
            _position(row, shots[name], to_map, position)
        if name in totals:
            row.update(totals[name].summary())
        if row.get("note"):
            evidence.append(dict(source=_TOP, image=name, message=row["note"]))
    distances = [p["distance_m"] for p in rows.values() if "distance_m" in p]
    if len(distances) < len(shots):
        warnings.append(f"초기 GPS 또는 자세 자료 부족으로 위치 변화를 확인할 수 없는 사진 {len(shots)-len(distances)}장")
    if len(names) > len(shots):
        warnings.append(f"재구성 목록에 없는 사진 {len(names)-len(shots)}장")
    if names - disk:
        warnings.append(f"프로젝트에서 원본 JPG {len(names-disk)}장을 찾지 못했습니다")
    summary.update(photos=len(names), gps_pairs=len(distances), models=len(part.get("cameras", {})),
                   missing=len(names)-len(shots), absent_files=len(names-disk),
                   max_position_m=max(distances, default=None),
                   position_exceeded=sum(v > position for v in distances) if position is not None and distances else None)
    rmse = f"연결점 RMS {summary['rmse_px']:.3f} px" if summary["observations"] else "재투영 잔차 미산정"
    summary["assessment"] = f"정렬 {len(shots)}/{len(names)}장   ·   GPS 대조 {len(distances)}장   ·   {rmse}"
    evidence.extend(dict(source="KPG", image="", message=w) for w in warnings)
    _table(folder / "camera_positions.csv", _POSITION, (rows[k] for k in sorted(rows)), cancel)
    _table(folder / "camera_diagnostics.csv", ("source", "image", "message"), evidence, cancel)
    draw(folder / summary["preview"], summary, list(rows.values()))
    summary["input_files"] = {p.relative_to(source).as_posix(): hash_file(p, cancel) for p in files}
    if files != _inputs(source):
        raise InputError("카메라 검수 도중 ODX 입력이 변경되었습니다")
    return summary


def build(source: Path, folder: Path, *, position=None, residual=2., cancel=None) -> dict:
    """같은 정렬에서 초기 GPS·카메라 보정값과 연결점별 잔차를 대조한다."""
    camera.check(cancel)
    if (type(residual) not in (int, float) or not .001 <= residual <= 10000 or
            position is not None and (type(position) not in (int, float) or not .000001 <= position <= 100000)):
        raise InputError("위치 차이 기준(m)과 재투영 잔차 기준(px)을 확인하세요")
    source = _folder(source)
    if not folder.is_dir() or folder.is_symlink() or folder.resolve().is_relative_to(source) or any(folder.iterdir()):
        raise InputError("카메라 검수 결과는 처리 자료 밖의 새 빈 폴더에 저장하세요")
    try:
        return _audit(source, folder, position, residual, cancel)
    except InputError:
        raise
    except _ERRORS as exc:
        raise InputError(f"OpenSfM 카메라·연결점 기록을 확인하세요. {exc}") from exc
