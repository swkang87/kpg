"""advanced_demo가 방금 만든 가상 프로젝트에 카메라 검수 실습 자료를 추가한다."""
import json
from pathlib import Path

from .advanced_demo import _json


def enrich(project):
    project = Path(project)
    sfm = project / "opensfm"
    top = sfm / "reconstruction.topocentric.json"
    stats = sfm / "stats/stats.json"
    tracks = sfm / "tracks.csv"
    prior = sfm / "camera_models.json"
    if (any(p.is_symlink() for p in (project, sfm, top, stats.parent, stats, tracks, prior))
            or tracks.exists() or prior.exists()):
        raise ValueError("새로 만든 합성 실습 자료가 필요합니다")
    part, = json.loads(top.read_text(encoding="utf-8"))
    report = json.loads(stats.read_text(encoding="utf-8"))
    if (set(part) != {"reference_lla", "shots", "cameras"} or set(part["cameras"]) != {"demo"}
            or set(part["shots"]) != {f"연습_{i:02}.jpg" for i in range(1, 9)}
            or any("gps_position" in shot for shot in part["shots"].values())
            or "synthetic exercise" not in (project / "log.json").read_text(encoding="utf-8")):
        raise ValueError("기존 프로젝트에는 실습용 보정값을 더할 수 없습니다")

    # 표고 11 m 수평면에서 1 m가 사진의 8 px에 해당하는 가상의 직하 카메라다.
    points = part["points"] = {}
    lines = ["OPENSFM_TRACKS_VERSION_v1"]
    for name, shot in part["shots"].items():
        tx, ty, h = shot["translation"]
        shifted = name == "연습_05.jpg"
        shot["gps_position"] = [-tx + (.3 if shifted else .03), ty + (.4 if shifted else .04), h]
        for j, y in enumerate((8, 18, 28, 38)):
            for i, x in enumerate((-15, -5, 5, 15)):
                u, v = (x+tx)*8, (ty-y)*8
                if abs(u) >= 168 or abs(v) >= 126:
                    continue
                pid = str(4*j+i+1)
                points[pid] = dict(coordinates=[x, y, 11])
                dx, dy = (3., 4.) if shifted and pid == "6" else (.3, .4)
                lines.append(f"{name}\t{pid}\t{pid}\t{(u+dx)/336}\t{(v+dy)/336}\t.01\t128\t128\t128")
    report["reconstruction_statistics"].update(observations_count=len(lines)-1, reprojection_error_pixels=.5)
    _json(prior, {"demo": dict(part["cameras"]["demo"], focal=.8)})
    tracks.write_text("\n".join(lines)+"\n", encoding="utf-8")
    _json(top, [part])
    _json(stats, report)
    return project
