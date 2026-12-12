"""OpenSfM 정렬 사진별 위치·방향과 격자 중심의 시야 포함 여부를 계산한다."""
from concurrent.futures import CancelledError
import json
import math
from pathlib import Path
import re

import numpy as np
from pyproj import Transformer
from scipy.spatial.transform import Rotation

from .config import InputError
from .field_tasks import _unique


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("촬영 범위 검수를 중단했습니다")


def _read(path):
    if path.stat().st_size > 128 * 1024**2:
        raise InputError(f"{path.name}이 정렬 검수용 JSON 한도 128 MiB를 넘습니다")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique)


def _name(name):
    if (not name or not name.isprintable() or "/" in name or "\\" in name
            or Path(name).suffix.lower() not in (".jpg", ".jpeg")):
        raise InputError("정렬 기록에서 JPG 사진명을 확인하세요")
    return name


def _transforms(reference, crs):
    lon, lat, h = (float(reference[k]) for k in ("longitude", "latitude", "altitude"))
    if not (-180 <= lon <= 180 and -90 <= lat <= 90 and math.isfinite(h)):
        raise InputError("OpenSfM 기준 위도, 경도와 높이를 확인하세요")
    local = Transformer.from_pipeline(
        "+proj=pipeline +step +proj=unitconvert +xy_in=deg +xy_out=rad "
        "+step +proj=cart +ellps=WGS84 +step +proj=topocentric +ellps=WGS84 "
        f"+lat_0={lat} +lon_0={lon} +h_0={h}")
    plane = Transformer.from_crs(4326, crs, always_xy=True, allow_ballpark=False)

    def to_local(e, n, z):
        x, y = plane.transform(e, n, direction="INVERSE", errcheck=True)
        return np.column_stack(local.transform(x, y, z, errcheck=True))

    def to_map(point):
        lng, latitude, height = local.transform(*point, direction="INVERSE", errcheck=True)
        return np.array([*plane.transform(lng, latitude, errcheck=True), height])

    return to_local, to_map


def _pose(shot, to_map, row):
    rot, shift = (np.asarray(shot[k], dtype=float) for k in ("rotation", "translation"))
    if rot.shape != (3,) or shift.shape != (3,) or not np.isfinite([rot, shift]).all():
        raise InputError("OpenSfM 사진 회전과 이동 벡터를 확인하세요")
    R = Rotation.from_rotvec(rot).as_matrix()
    origin = -R.T @ shift
    position = to_map(origin)
    dx, dy, _ = to_map(origin - R[1]) - position
    heading = math.degrees(math.atan2(dx, dy)) % 360 if math.hypot(dx, dy) > 1e-6 else None
    row.update(easting_m=position[0], northing_m=position[1], height_m=position[2], heading_deg=heading,
               tilt_deg=math.degrees(math.acos(np.clip(-R[2, 2], -1, 1))))
    return origin, R


def _lens(camera):
    if not camera or camera.get("projection_type") not in ("brown", "perspective"):
        return None
    brown = camera["projection_type"] == "brown"
    fields = {"focal_x", "focal_y", "c_x", "c_y", "k3", "p1", "p2"} if brown else {"focal"}
    if not fields.union({"width", "height", "k1", "k2"}).issubset(camera):
        return None
    width, height = camera["width"], camera["height"]
    size = max(width, height)
    if brown:
        fx, fy, cx, cy, k3, p1, p2 = (camera[k] for k in ("focal_x", "focal_y", "c_x", "c_y", "k3", "p1", "p2"))
    else:
        fx = fy = camera["focal"]
        cx = cy = k3 = p1 = p2 = 0.
    k1, k2 = camera["k1"], camera["k2"]
    if (min(width, height, fx, fy) <= 0
            or not np.isfinite([width, height, fx, fy, cx, cy, k1, k2, k3, p1, p2]).all()):
        raise InputError("카메라의 영상 크기, 초점 거리와 왜곡 계수를 확인하세요")
    # 방사 왜곡식이 처음 감소하는 반경 밖에서는 화면 뒤의 먼 점도 안으로 접혀 들어올 수 있다.
    roots = np.roots([7*k3, 5*k2, 3*k1, 1])
    limit = min((r.real for r in roots if r.imag == 0 and r.real > 0), default=np.inf)
    return width/(2*size), height/(2*size), fx, fy, cx, cy, k1, k2, k3, p1, p2, limit


def project_normalized(points, origin, R, lens):
    """영상 중심에서 긴 변으로 정규화한 OpenSfM brown/perspective 순방향 투영."""
    w, h, fx, fy, cx, cy, k1, k2, k3, p1, p2, limit = lens
    x, y, z = ((points - origin) @ R.T).T
    front = z > 1e-6
    x[~front] = y[~front] = 0
    x[front] /= z[front]
    y[front] /= z[front]
    r = x*x + y*y
    radial = 1 + r*(k1 + r*(k2 + r*k3))
    u = fx*(x*radial + 2*p1*x*y + p2*(r + 2*x*x)) + cx
    v = fy*(y*radial + 2*p2*x*y + p1*(r + 2*y*y)) + cy
    return u, v, front & (r < limit)


def _in_image(points, origin, R, lens):
    u, v, front = project_normalized(points, origin, R, lens)
    return front & (np.abs(u) <= lens[0]) & (np.abs(v) <= lens[1])


def _record(source, warnings, *, keep_points=False):
    top = source / "opensfm/reconstruction.topocentric.json"
    plain = source / "opensfm/reconstruction.json"
    path = top if top.exists() else plain
    if not path.exists():
        warnings.append("OpenSfM 재구성 파일 없음. 사진별 정렬과 중복도를 확인할 수 없습니다")
        return {}, None
    parts = _read(path)
    if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0].get("shots"), dict):
        raise InputError("정렬 묶음이 하나인 OpenSfM 재구성 결과가 필요합니다")
    part = parts[0]
    del parts
    if not keep_points:
        part.pop("points", None)
    shots = part["shots"]
    for name in shots:
        _name(name)
    if path != top:
        # ODX의 reconstruction.json은 지역 ENU를 지도로 옮긴 뒤의 좌표일 수 있다.
        warnings.append("지역 ENU 재구성 파일 없음. 정렬 목록만 검사하고 좌표와 중복도는 비웁니다")
        return {}, shots
    if not part.get("reference_lla"):
        warnings.append("OpenSfM의 지역 좌표 원점이 없어 투영 좌표를 확인할 수 없습니다")
    return part, shots


def _diagnostics(source, shots, summary, evidence):
    warnings = summary["warnings"]
    photos = source / "images"
    disk = {_name(p.name) for p in photos.iterdir() if p.is_file()
            and p.suffix.lower() in (".jpg", ".jpeg")} if photos.is_dir() else set()
    names = set(disk) | set(shots or {})
    listed = source / "opensfm/image_list.txt"
    if listed.is_file():
        names.update(_name(line.strip().replace("\\", "/").split("/")[-1])
                     for line in listed.read_text(encoding="utf-8-sig").splitlines() if line.strip())
    stats = source / "opensfm/stats/stats.json"
    if stats.is_file():
        rec = _read(stats)["reconstruction_statistics"]
        count = rec["reconstructed_shots_count"]
        if (rec["components"] != 1 or type(count) is not int or count < 0
                or (shots is not None and count != len(shots))):
            raise InputError("OpenSfM의 정렬 수 또는 재구성 묶음이 통계와 다릅니다")
        summary["reported_aligned"] = count
        evidence.append(dict(source=stats.name, image="", message=f"집계상 정렬 {count}장"))
    else:
        warnings.append("정렬 집계(stats.json) 없음. 사진별 재구성 목록과 집계를 대조할 수 없습니다")
    messages = []
    log = source / "log.json"
    if log.is_file():
        record = _read(log)
        total = record.get("images")
        if type(total) is not int or total < 0:
            warnings.append("로그에 처리 사진 수가 없습니다")
        elif total != len(names):
            warnings.append(f"로그 사진 수({total})와 확인 가능한 사진명 수({len(names)})가 다릅니다")
        if type(total) is int and total >= 0:
            summary["reported_photos"] = total
            evidence.append(dict(source="log.json", image="", message=f"처리 사진 집계 {total}장"))
        if record.get("success") is not True:
            warnings.append("ODX 성공 기록을 확인할 수 없습니다. 중간 결과일 수 있습니다")
        for stage in record.get("stages") or []:
            for entry in stage.get("messages") or []:
                text = str(entry.get("message", ""))[:2000]
                if ".jp" in text.lower():
                    messages.append(text)
                if entry.get("type") in ("warning", "error"):
                    evidence.append(dict(source="log.json", image="", message=text))
    else:
        warnings.append("ODX 로그 없음. 미정렬 원인을 확인할 수 없습니다")
    return names, disk, messages


def inspect(source, crs, xyz, summary, cancel):
    """입력 명단과 정렬 명단을 분리하고, 미확인 중복도는 0으로 표시하지 않는다."""
    warnings, evidence = summary["warnings"], []
    part, shots = _record(source, warnings)
    names, disk, messages = _diagnostics(source, shots, summary, evidence)
    transforms = _transforms(part["reference_lla"], crs) if part.get("reference_lla") else None
    cameras = part.get("cameras", {})
    rows, poses = [], []
    for name in sorted(names):
        check(cancel)
        present = name in disk
        aligned = shots is not None and name in shots
        row = dict(image=name, status="정렬 미확인" if shots is None else "정렬" if aligned else "미정렬",
                   file_status="있음" if present else "없음" if (source / "images").is_dir() else "목록 미확인",
                   projection="미산정")
        reason = ["OpenSfM shots에 있음" if aligned else "OpenSfM shots에 없음" if shots is not None else "정렬 기록 없음"]
        if not aligned:
            pattern = re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])")
            matches = [s for s in messages if pattern.search(s)]
            reason.append("log.json " + " / ".join(matches[:2]) if matches else "관련 로그 미확인")
        if aligned and transforms:
            shot = shots[name]
            if "rotation" in shot and "translation" in shot:
                origin, R = _pose(shot, transforms[1], row)
                lens = _lens(cameras.get(shot.get("camera")))
                if lens is not None:
                    poses.append((origin, R, lens))
                    row["projection"] = "추정"
                else:
                    reason.append("지원하는 카메라 보정값 없음")
            else:
                reason.append("회전·이동 벡터 없음")
        if not present:
            reason.append("프로젝트 JPG 미확인")
        row["evidence"] = " | ".join(reason)
        evidence.append(dict(source="OpenSfM", image=name, message=row["evidence"]))
        rows.append(row)

    summary.update(photos=len(rows), aligned=len(shots or {}), projected=len(poses),
                   missing=sum(p["status"] == "미정렬" for p in rows),
                   unknown=sum(p["status"] == "정렬 미확인" for p in rows),
                   absent_files=sum(p["file_status"] == "없음" for p in rows))
    if not (source / "images").is_dir():
        warnings.append("images 폴더 없음. 정렬 이전의 전체 사진 목록을 확인하세요")
    elif summary["absent_files"]:
        warnings.append(f"프로젝트에 원본 JPG {summary['absent_files']}장이 없습니다")
    if summary["missing"]:
        warnings.append(f"재구성 목록에서 빠진 사진 {summary['missing']}장. 근거는 photos.csv를 확인하세요")
    if not poses or len(poses) != len(shots):
        warnings.append("전체 정렬 사진의 카메라 투영을 확인하지 못해 중복도 판정을 생략했습니다")
        return rows, evidence, None
    if len(poses) * len(xyz[0]) > 500_000_000:
        raise InputError("사진 수와 격자 수의 곱이 5억을 넘습니다. 격자 간격을 늘리세요")
    points = transforms[0](*xyz)
    views = np.zeros(len(points), dtype=np.int32)
    for pose in poses:
        for i in range(0, len(points), 65536):
            check(cancel)
            sl = slice(i, i + 65536)
            views[sl] += _in_image(points[sl], *pose)
    if not views.any():
        raise InputError("추정 사진 범위가 정사사진과 전혀 겹치지 않습니다. 좌표·높이·정렬 자료를 확인하세요")
    return rows, evidence, views
