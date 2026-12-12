"""실측 자료 없이 검수 과정을 연습한다. 실행 예는 docs/quality.md 참조."""
import argparse
import json
from pathlib import Path
import shutil

from PIL import Image
from pyproj import Transformer

from kpg.__main__ import main as kpg
from kpg.report import write_csv, write_lines


PHOTOS = [f"합성_{i:02d}.JPG" for i in range(1, 6)]
# 이름, 합성 동·북·높이, 합성 오차(m)
POINTS = [
    ("기준01", 200000, 600000, 24, (.002, -.003, .007)),
    ("기준02", 200025, 600004, 26, (-.004, .003, .012)),
    ("기준03", 200012, 600029, 23, (.003, -.002, -.006)),
    ("CHK-검사01", 200005, 600011, 24, (.03, .04, -.06)),
    ("CHK-검사02", 200014, 600008, 23, (-.02, .01, .03)),
    ("CHK-검사03", 200013, 600024, 25, (.07, -.03, .12)),
    ("CHK-검사04", 200021, 600015, 26, (.01, -.02, -.02)),
]


def _json(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def _outputs(project, side, controls, details):
    """ODX 파일 형식만 모의한다. 실제 엔진은 실행하지 않는다."""
    b = side == "B"
    messages = ["Updated 5 image positions", "Found 5 usable images",
                "Unable to resect 합성_05.JPG: insufficient inliers (synthetic)"]
    log = dict(engine="ODX", version="3.8.7", images=5, success=True,
               startTime="2026-01-01T10:00:00", endTime="2026-01-01T10:03:00", totalTime=180,
               options=dict(name=f"KPG_SYNTHETIC_DEMO_{side}", use_exif=False, force_gps=b,
                            pc_quality="high", feature_quality="high", pc_classify=True),
               stages=[dict(name="opensfm", messages=[dict(message=t) for t in messages])])
    _json(project / "log.json", log)
    root = project / "opensfm"
    (root / "stats").mkdir(parents=True)
    (root / "config.yaml").write_text(
        "bundle_use_gcp: true\n" + ("bundle_use_gps: true\nbundle_compensate_gps_bias: true\n"
                                    if b else "bundle_use_gps: false\n"), encoding="utf-8")
    _json(root / "reference_lla.json", dict(latitude=38., longitude=129., altitude=24.))
    _json(root / "ground_control_points.json", dict(points=controls))
    _json(root / "reconstruction.json", [dict(shots={name: {} for name in PHOTOS[:4]})])
    stats = dict(reconstruction_statistics=dict(components=1, initial_shots_count=5,
                                                 reconstructed_shots_count=4, reconstructed_points_count=1000),
                 gcp_errors=dict(details=details), gps_errors=dict(mean=dict(x=.01, y=.01, z=.02)),
                 camera_errors={"synthetic": dict(bias=dict(translation=[0., 0., -.04 if b else 0.]))})
    _json(root / "stats" / "stats.json", stats)


def generate(folder: Path) -> Path:
    """새 실습 폴더를 만들고 KPG의 verify-ab와 odx-report를 그대로 실행한다."""
    folder = Path(folder).absolute()
    folder.mkdir(parents=True, exist_ok=False)
    a, b = folder / "project", folder / "project_B"
    (a / "images").mkdir(parents=True)
    for n, name in enumerate(PHOTOS):
        Image.new("RGB", (1280, 960), (90, 120 + n, 150)).save(a / "images" / name)
    write_lines(a / "geo.txt", ["EPSG:5187"] + [
        f"{name} {200000+n*5} 600010 100 nan nan nan 0.01 0.02" for n, name in enumerate(PHOTOS)])
    back = Transformer.from_crs(5187, 4326, always_xy=True)
    gcp = ["EPSG:5187"]
    controls, details, external = [], [], []
    for i, (point, east, north, height, errors) in enumerate(POINTS):
        role = "checkpoint" if point.startswith("CHK-") else "gcp"
        lon, lat = back.transform(east, north)
        obs, residuals = [], []
        for j, photo in enumerate(PHOTOS[:4]):
            x, y = 170 + i*129 + j*30, 200 + i*90 - j*10
            gcp.append(f"{east} {north} {height} {x} {y} {photo} {point}")
            obs.append(dict(shot_id=photo, projection=[(x-639.5)/1280, (y-479.5)/1280]))
            dx, dy = (3.4, -2.1) if (i, j) == (5, 2) else (.06 * (i - 3), .08 * (j - 1))
            residuals.append(dict(shot_id=photo, annotated=[x/1280, y/960],
                                  reprojected=[(x+dx)/1280, (y+dy)/960]))
        controls.append(dict(id=point, role=role, observations=obs,
                             position=dict(longitude=lon, latitude=lat, altitude=height)))
        details.append(dict(id=point, role=role, n_total=4, n_inliers=3 if i == 5 else 4,
                            error=dict(zip("xyz", errors)), observations=residuals))
        if role == "checkpoint":
            external.append(dict(point=point, easting=east+.012, northing=north-.016,
                                 height=height+.03, crs="EPSG:5187"))
    write_lines(a / "gcp_list.txt", gcp)
    write_csv(folder / "reference.csv", tuple(external[0]), external)
    shutil.copytree(a, b)
    config = folder / "synthetic.yaml"
    config.write_text("project:\n  output_dir: runs\nodx:\n  max_lost_photos: 1\n", encoding="utf-8")

    def execute(command, *args):
        if kpg([command, "--config", str(config), *map(str, args)]):
            raise RuntimeError(f"합성 실습 자료 생성 실패 ({command})")
        return next((folder / "runs" / command).iterdir())

    verified = execute("verify-ab", "--a", a, "--b", b)
    _outputs(a, "A", controls, details)
    _outputs(b, "B", controls, details)
    report = execute("odx-report", "--project", a, "--verified", verified, "--pair", b)
    report.rename(folder / "report")
    write_lines(folder / "합성자료.txt", ["검수 연습용 합성 자료입니다. 실측 또는 실제 사진측량 결과가 아닙니다."])
    return folder


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="검수 연습용 합성 자료 생성. 실제 정확도 평가에 사용 금지.")
    parser.add_argument("folder", type=Path, help="새로 만들 폴더")
    result = generate(parser.parse_args().folder)
    print(f"검수 연습용 합성 자료 생성 완료. 실측 근거로 사용 금지. {result}")
