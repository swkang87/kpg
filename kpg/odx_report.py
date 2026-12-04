"""odx-report: ODX 처리 폴더 하나를 읽어 비교시험에 필요한 값을 뽑는다.

읽는 파일 (ODX 3.8.7 커밋 3730775b, OpenSfM c303f195 소스로 형식을 맞췄고, 2026-12-04 도커판 webodm/odx 3.8.7을
실제로 돌린 결과로 확인했다: GCP·검사점·geo를 넣은 A/B 처리, 검사점에 넣어 둔 오차와 사진 높이 오류가 부호까지 맞게 나옴)
  log.json                              버전, 실행 옵션, 단계별 메시지, 처리시간
  opensfm/config.yaml                   번들조정 실효 설정
  opensfm/ground_control_points.json    ODX가 읽은 점의 역할·좌표·마킹(프로젝트의 gcp_list.txt와 값까지 대조)
  opensfm/stats/stats.json              GCP·검사점 오차, GPS 오차, GPS 편향, 재구성 덩어리·사진 수
  opensfm/exif, reference_lla.json      ODX가 쓴 사진 위치(편향을 사진 위치에서의 이동량으로 바꾸는 데 쓴다)
--pair를 주면 짝 시험의 폴더도 같은 기준으로 읽는다.
산출물은 문제가 있어도 남긴다. 시험을 무효로 만드는 문제는 오류로 기록하고 종료 코드 1을 돌려준다.
결과 파일의 구조가 예상과 다른 것도 오류(odx_format)로 남기고, 읽을 수 있는 나머지는 보고서에 쓴다.
"""
from datetime import datetime
import json
from math import cos, hypot, isfinite, radians, sin, sqrt
import re

from pyproj import CRS, Transformer
from pyproj.exceptions import ProjError
import yaml

from . import __version__
from .config import InputError, choice, number, positive
from .dji_meta import photo_data
from .report import write_csv

EXPECTED_VERSION = "3.8.7"
QUALITIES = ("ultra", "high", "medium", "low", "lowest")
POINT_FIELDS = ("point", "role", "used_marks", "total_marks", "error_e_m", "error_n_m", "error_h_m",
                "horizontal_m", "error_3d_m", "mean_residual_px", "note")
# A/B 대조에서 빼는 옵션: 시험 구분(force_gps)과, 결과를 바꾸지 않는 실행 관리용 값.
PAIR_IGNORED = {"force_gps", "name", "project_path", "gcp", "geo", "rerun", "rerun_all", "rerun_from", "end_with",
                "max_concurrency", "copy_to"}
MARK_FIELDS = ("point", "role", "image", "marked_px", "marked_py", "reprojected_px", "reprojected_py",
               "residual_x_px", "residual_y_px")
# ODX가 이전 실행의 결과물을 찾아 그 단계를 건너뛸 때 남기는 메시지(modules/osfm.py 등). 하나라도 있으면 그 결과는
# 이번 실행이 만든 것이 아니고 처리시간도 비교할 수 없다. 새 폴더에서 끝까지 돌린 실제 로그에는 하나도 없다.
REUSED = r"already exists, not rerunning|already done: |Found a valid |Found existing "
# ODX가 읽은 점과 gcp_list.txt를 값으로 대조할 때의 허용 차. gcp_list.txt는 소수 3자리이고, 실제 처리(EPSG:32617,
# EPSG:5187)에서 두 값의 차이는 0.000000 m, 0.000000 px였다.
POSITION_TOLERANCE_M = 0.002
PIXEL_TOLERANCE = 0.01
FORMAT_ERRORS = (LookupError, TypeError, AttributeError, ValueError, ArithmeticError)


def tolerant(label, fallback=None):
    """결과 파일의 구조가 예상과 다르면(ODX 버전이 바뀌었거나 파일이 손상) 프로그램 오류로 죽지 않고 진단 오류로 남긴다."""
    def wrap(function):
        def guarded(run, *args, **kwargs):
            try:
                return function(run, *args, **kwargs)
            except FORMAT_ERRORS as exc:
                run.error("odx_format", f"{label}의 구조가 예상과 다릅니다({type(exc).__name__}: {exc}). "
                          "ODX 버전과 파일이 온전한지 확인하세요")
                return fallback
        return guarded
    return wrap


class Quiet:
    """짝 시험을 같은 기준으로 읽되, 문제를 이 실행의 진단표에 하나씩 적지 않고 오류 코드만 모은다."""

    def __init__(self, run):
        self.read, self.digest, self.found = run.read, run.digest, []

    def error(self, code, message, **where):
        if code not in self.found:
            self.found.append(code)

    def warn(self, code, message, **where):
        pass


def load_json(run, path, label):
    if not path.is_file():
        run.error("odx_missing", f"{label}이 없습니다. ODX 처리가 그 단계까지 끝났는지 확인하세요", source=str(path))
        return None
    try:
        data = json.loads(run.read(path))
    except ValueError as exc:
        run.error("odx_format", f"{label}을 읽을 수 없습니다: {exc}", source=str(path))
        return None
    if not isinstance(data, dict):
        run.error("odx_format", f"{label}의 내용이 비었거나 형식이 다릅니다", source=str(path))
        return None
    return data


def rms(values):
    return sqrt(sum(v * v for v in values) / len(values)) if values else None


def rounded(value, digits=4):
    return None if value is None else round(value, digits) + 0.0      # + 0.0: -0.0을 0.0으로


def whole(value, label):
    result = number(value, label)
    if isinstance(value, bool) or result < 0 or result != int(result):
        raise InputError(f"{label}: 0 이상의 정수가 필요합니다")
    return int(result)


def moment(text):
    try:
        return datetime.fromisoformat(str(text))
    except ValueError:
        return None


def stage_times(log):
    """단계별 처리시간(초). 실제 log.json은 단계마다 시작 시각만 남기므로(마지막 단계만 totalTime이 있다)
    다음 단계가 시작한 시각, 마지막 단계는 전체가 끝난 시각과의 차로 구한다."""
    stages = log.get("stages") or []
    starts = [moment(stage.get("startTime")) for stage in stages] + [moment(log.get("endTime"))]
    rows = []
    for stage, begin, end in zip(stages, starts, starts[1:]):
        seconds = stage.get("totalTime")
        if seconds is None and begin and end:
            seconds = round((end - begin).total_seconds(), 2)
        rows.append(dict(name=stage.get("name"), seconds=seconds))
    return rows


@tolerant("log.json")
def read_log(run, project, expected_version, expected_quality):
    """log.json에서 옵션과 입력 반영 여부를 확인한다."""
    log = load_json(run, project / "log.json", "log.json")
    if log is None:
        return None
    options = log.get("options") or {}
    texts = [str(m.get("message")) for stage in log.get("stages") or [] for m in stage.get("messages") or []]

    def count(pattern):
        found = [int(m.group(1)) for text in texts for m in [re.search(pattern, text)] if m]
        return found[-1] if found else None

    result = dict(
        engine=log.get("engine"), version=log.get("version"), success=log.get("success"),
        total_time_s=log.get("totalTime"), start_time=log.get("startTime"), end_time=log.get("endTime"),
        images=log.get("images"), updated_positions=count(r"Updated (\d+) image positions"),
        usable_images=count(r"Found (\d+) usable images"),
        force_gps=bool(options.get("force_gps")), use_exif=bool(options.get("use_exif")),
        gps_accuracy=options.get("gps_accuracy"), gcp=options.get("gcp"), geo=options.get("geo"),
        pc_quality=options.get("pc_quality"), feature_quality=options.get("feature_quality"),
        pc_classify=options.get("pc_classify"),
        stages=stage_times(log), options=options,
    )
    result["test"] = "B" if result["force_gps"] else "A"
    if not log.get("success"):
        run.error("odx_failed", f"ODX 실행이 성공으로 끝나지 않았습니다: {log.get('error')}")
    if str(result["version"]) != expected_version:
        run.warn("odx_version", f"ODX 버전 {result['version']} (검토 기준 {expected_version}). 파일 형식과 옵션 의미를 다시 확인하세요")
    if result["use_exif"]:
        run.error("use_exif", "--use-exif가 켜져 있어 GCP가 지오레퍼런싱에 쓰이지 않았습니다")
    # 점군 밀도와 특징점 품질은 결과를 바꾸는 시험 조건이다. 정한 값과 다르면 판정용 처리가 아니다.
    for key, option in (("pc_quality", "--pc-quality"), ("feature_quality", "--feature-quality")):
        if result[key] != expected_quality[key]:
            run.error(key, f"{option}가 {result[key]}입니다(시험 조건 {expected_quality[key]}). 연습 처리라면 설정 "
                      f"odx.expected_{key}를 그 값으로 바꾸고, 판정용이라면 시험 조건으로 다시 처리하세요")
    if not result["pc_classify"]:
        run.warn("pc_classify", "--pc-classify가 꺼져 있어 점군에 지면 분류가 없습니다. 횡단 비교에서 classes: [2]를 쓸 수 없습니다")
    # ODX는 --gcp/--geo를 따로 주지 않으면 프로젝트 폴더의 gcp_list.txt·geo.txt를 읽고 옵션에는 null로 남긴다(실제 확인).
    # 경로를 따로 주었다면 KPG와 verify-ab가 대조하는 프로젝트 폴더의 파일이 아닐 수 있다.
    root = str(options.get("project_path") or "").replace("\\", "/").rstrip("/")
    for key, name in (("gcp", "gcp_list.txt"), ("geo", "geo.txt")):
        given = options.get(key)
        if given is not None and str(given).replace("\\", "/") != f"{root}/{name}":
            run.error("input_path", f"ODX가 프로젝트 폴더의 {name} 대신 다른 파일을 읽었습니다(--{key} {given}). KPG는 프로젝트 폴더의 "
                      f"{name}만 대조합니다. 그 파일을 프로젝트 폴더에 두고 --{key} 없이 새 폴더에서 다시 처리하세요")
    for pattern, code, why in (
        (r"Forcing GPS DOP", "gps_accuracy", "전역 --gps-accuracy가 사진별 정확도를 덮어썼습니다"),
        (r"Loading images database", "images_cache", "이전 실행의 images.json을 다시 썼습니다. 새 프로젝트에서 다시 처리하세요"),
        (REUSED, "outputs_reused", "이전 실행의 결과물을 다시 썼습니다. 이번 실행이 만든 결과가 아니거나 처리시간을 비교할 수 없습니다. "
                                   "새 프로젝트 폴더에서 처음부터 다시 처리하세요"),
        (r"Multiple reconstructions detected", "reconstructions_merged",
         "사진 겹침이 부족해 재구성이 여러 덩어리로 나뉘었고 ODX가 합쳤습니다. 덩어리마다 따로 맞춰진 결과이고 GPS 편향 추정값도 사라집니다"),
        (r"Only checkpoints in this GCP file", "only_checkpoints", "GCP 없이 검사점만 있어 ODX가 force-gps를 켰습니다"),
        (r"Image geolocation file .* does not exist", "geo_missing", "지정한 geo.txt를 ODX가 찾지 못했습니다"),
        (r"Cannot find .* in image list", "gcp_image_missing", "gcp_list의 사진을 ODX가 찾지 못했습니다"),
        (r"seems corrupted and will not be used", "photo_corrupted", "ODX가 손상된 사진을 제외했습니다"),
    ):
        hits = [text for text in texts if re.search(pattern, text)]
        if hits:
            run.error(code, f"{why}: {hits[0]}" + (f" 외 {len(hits) - 1}건" if len(hits) > 1 else ""))
    if result["updated_positions"] is None:
        run.error("geo_not_applied", "로그에 'Updated … image positions'가 없습니다. geo.txt가 적용되지 않았습니다")
    elif result["updated_positions"] != result["usable_images"]:
        run.error("geo_partial", f"위치 갱신 {result['updated_positions']}장과 사용 사진 {result['usable_images']}장이 다릅니다. "
                  "원본 위치와 geo 위치가 섞였습니다")
    result["unused_points"] = [text for text in texts if "was not used (observations" in text]
    return result


@tolerant("opensfm/config.yaml")
def read_config(run, project, test):
    path = project / "opensfm" / "config.yaml"
    if not path.is_file():
        run.error("odx_missing", "opensfm/config.yaml이 없습니다", source=str(path))
        return None
    try:
        data = yaml.safe_load(run.read(path))
    except yaml.YAMLError as exc:
        run.error("odx_format", f"opensfm/config.yaml을 읽을 수 없습니다: {exc}", source=str(path))
        return None
    if not isinstance(data, dict):
        run.error("odx_format", "opensfm/config.yaml의 내용이 비었거나 형식이 다릅니다", source=str(path))
        return None
    result = {key: data.get(key) for key in ("bundle_use_gcp", "bundle_use_gps", "bundle_compensate_gps_bias",
                                             "align_method", "use_altitude_tag", "optimize_camera_parameters")}
    use_gps = result["bundle_use_gps"] is not False        # OpenSfM 기본값은 사용
    if result["bundle_use_gcp"] is not True:
        run.error("config_gcp", "bundle_use_gcp가 켜져 있지 않습니다. GCP가 번들조정에 쓰이지 않았습니다")
    # log.json을 읽지 못했으면(test가 None) A/B를 알 수 없으므로 시험별 판정은 하지 않는다.
    if test == "A" and use_gps:
        run.error("config_gps", "A 시험인데 bundle_use_gps가 꺼져 있지 않습니다")
    if test == "B" and (not use_gps or result["bundle_compensate_gps_bias"] is not True):
        run.error("config_gps", "B 시험인데 GPS 위치 제약 또는 bundle_compensate_gps_bias 설정이 기대와 다릅니다")
    return result


@tolerant("opensfm/ground_control_points.json")
def read_points(run, project):
    """ODX가 실제로 읽은 점: 역할, 좌표(WGS84 위경도·높이), 사진별 마킹(OpenSfM 정규화 좌표)."""
    data = load_json(run, project / "opensfm" / "ground_control_points.json", "opensfm/ground_control_points.json")
    if data is None:
        return None
    return {str(p["id"]): dict(role=p.get("role"), marks=len(p["observations"]), position=p.get("position") or {},
                               observations={o["shot_id"]: o["projection"] for o in p["observations"]})
            for p in data.get("points") or []}


def image_sizes(project):
    """사진 크기를 필요할 때 읽어 기억해 두는 함수를 돌려준다. 읽지 못한 사진은 None."""
    cache = {}

    def size(name):
        if name not in cache:
            try:
                row = photo_data(project / "images" / name, metadata=False)
                cache[name] = (row["width"], row["height"])
            except (OSError, ValueError):
                cache[name] = None
        return cache[name]

    size.cache = cache
    return size


def ecef(latitude, longitude, altitude):
    """위경도·타원체고(WGS84) -> 지심 좌표."""
    a, e2 = 6378137.0, 6.69437999014e-3
    lat, lon = radians(latitude), radians(longitude)
    n = a / sqrt(1 - e2 * sin(lat) ** 2)
    return ((n + altitude) * cos(lat) * cos(lon), (n + altitude) * cos(lat) * sin(lon), (n * (1 - e2) + altitude) * sin(lat))


def photo_centers(project):
    """카메라별 사진 위치의 평균. ODX가 실제로 쓴 위치(opensfm/exif)를 OpenSfM 지역 좌표(기준점 둘레의 동·북·상)로 바꾼 것이다."""
    osfm = project / "opensfm"
    try:
        ref = json.loads((osfm / "reference_lla.json").read_text(encoding="utf-8"))
        lat, lon = radians(ref["latitude"]), radians(ref["longitude"])
        x0, y0, z0 = ecef(ref["latitude"], ref["longitude"], ref["altitude"])
        sums = {}
        for path in sorted((osfm / "exif").glob("*.exif")):
            data = json.loads(path.read_text(encoding="utf-8"))
            gps = data["gps"]
            x, y, z = ecef(gps["latitude"], gps["longitude"], gps["altitude"])
            dx, dy, dz = x - x0, y - y0, z - z0
            east = -sin(lon) * dx + cos(lon) * dy
            north = -sin(lat) * cos(lon) * dx - sin(lat) * sin(lon) * dy + cos(lat) * dz
            up = cos(lat) * cos(lon) * dx + cos(lat) * sin(lon) * dy + sin(lat) * dz
            total = sums.setdefault(data.get("camera"), [0.0, 0.0, 0.0, 0])
            for index, value in enumerate((east, north, up)):
                total[index] += value
            total[3] += 1
    except (OSError, ValueError, KeyError, TypeError):
        return {}
    return {camera: [value / total[3] for value in total[:3]] for camera, total in sums.items()}


def bias_shift(bias, center):
    """편향 보정이 사진 위치를 실제로 얼마나 옮겼는지(보정 뒤 - 넣어 준 위치)를 사진 위치 평균에서 구한다.
    편향은 회전·축척·이동을 함께 가진 변환(보정 뒤 = 축척 x 회전 x 위치 + 이동)이라, 이동 성분만 읽으면
    작은 회전이 사진 높이만큼의 팔 길이로 섞여 엉뚱한 값이 된다(실제 처리에서 확인)."""
    rx, ry, rz = bias.get("rotation") or (0, 0, 0)
    angle = sqrt(rx * rx + ry * ry + rz * rz)
    if angle < 1e-15:
        rotated = list(center)
    else:
        kx, ky, kz = rx / angle, ry / angle, rz / angle
        dot = kx * center[0] + ky * center[1] + kz * center[2]
        cross = (ky * center[2] - kz * center[1], kz * center[0] - kx * center[2], kx * center[1] - ky * center[0])
        rotated = [center[i] * cos(angle) + cross[i] * sin(angle) + (kx, ky, kz)[i] * dot * (1 - cos(angle)) for i in range(3)]
    scale, t = bias.get("scale", 1), bias.get("translation") or (0, 0, 0)
    return [scale * rotated[i] + t[i] - center[i] for i in range(3)]


def unestimated(bias):
    """편향이 추정되지 않은 채(회전 0, 이동 0, 축척 1) 적혀 있는가. A 시험의 stats.json에는 늘 이렇게 적힌다."""
    return (all(v == 0 for v in (*(bias.get("rotation") or ()), *(bias.get("translation") or ())))
            and bias.get("scale", 1) == 1)


@tolerant("opensfm/stats/stats.json", fallback=(None, [], []))
def read_stats(run, project, test, need, size, known):
    stats = load_json(run, project / "opensfm" / "stats" / "stats.json", "opensfm/stats/stats.json")
    if stats is None:
        return None, [], []
    recon = stats.get("reconstruction_statistics") or {}
    shots = (recon.get("initial_shots_count"), recon.get("reconstructed_shots_count"))
    if not all(isinstance(v, int) for v in shots):
        run.error("odx_format", "opensfm/stats/stats.json에 재구성 통계(reconstruction_statistics)가 없습니다. "
                  "ODX의 통계 단계가 끝났는지 확인하세요")
        return None, [], []
    details = (stats.get("gcp_errors") or {}).get("details") or []
    points, marks = [], []
    for d in details:
        name, role = str(d["id"]), d.get("role")
        residuals = []
        for o in d.get("observations") or []:
            wh = size(o["shot_id"])
            if not wh:
                continue
            (ax, ay), (rx, ry) = o["annotated"], o["reprojected"]
            row = dict(point=name, role=role, image=o["shot_id"],
                       marked_px=round(ax * wh[0], 3), marked_py=round(ay * wh[1], 3),
                       reprojected_px=round(rx * wh[0], 3), reprojected_py=round(ry * wh[1], 3))
            row["residual_x_px"] = rounded(row["reprojected_px"] - row["marked_px"], 3)
            row["residual_y_px"] = rounded(row["reprojected_py"] - row["marked_py"], 3)
            residuals.append(hypot(row["residual_x_px"], row["residual_y_px"]))
            marks.append(row)
        error = d.get("error")
        row = dict(point=name, role=role, used_marks=d.get("n_inliers"), total_marks=d.get("n_total"),
                   mean_residual_px=rounded(sum(residuals) / len(residuals), 2) if residuals else None)
        if error is None:
            row["note"] = "삼각측량 실패: 오차 없음"
            emit = run.error if role == "checkpoint" else run.warn
            emit("point_not_triangulated", "ODX가 이 점을 삼각측량하지 못했습니다", point=name)
        else:
            # OpenSfM 오차는 (삼각측량 위치 - 측량 위치), 국소 동·북·상 좌표계의 m 단위다.
            row.update(error_e_m=rounded(error["x"]), error_n_m=rounded(error["y"]), error_h_m=rounded(error["z"]),
                       horizontal_m=rounded(hypot(error["x"], error["y"])),
                       error_3d_m=rounded(sqrt(error["x"] ** 2 + error["y"] ** 2 + error["z"] ** 2)))
        points.append(row)
    # ODX가 읽은 점인데 통계에 없으면 그 점의 오차를 모르는 것이다. 검사점이면 판정할 수 없다.
    seen = {row["point"] for row in points}
    for name, p in (known or {}).items():
        if name not in seen:
            emit = run.error if p["role"] == "checkpoint" else run.warn
            emit("point_not_triangulated", "stats.json에 이 점의 오차가 없습니다(삼각측량하지 못했거나 통계에서 빠짐)", point=name)
            points.append(dict(point=name, role=p["role"], total_marks=p["marks"], note="stats.json에 없음"))
    if not any(p["role"] == "checkpoint" for p in points):
        run.warn("no_checkpoints", "검사점이 하나도 없습니다. 이 처리로는 정확도를 판정할 수 없습니다")

    def summary(role):
        rows = [p for p in points if p["role"] == role and "error_e_m" in p]
        own = [m for m in marks if m["role"] == role]
        result = dict(points=len([p for p in points if p["role"] == role]), with_error=len(rows))
        if rows:
            result.update(
                rmse_e_m=rounded(rms([p["error_e_m"] for p in rows])), rmse_n_m=rounded(rms([p["error_n_m"] for p in rows])),
                rmse_h_m=rounded(rms([p["error_h_m"] for p in rows])), rmse_horizontal_m=rounded(rms([p["horizontal_m"] for p in rows])),
                rmse_3d_m=rounded(rms([p["error_3d_m"] for p in rows])),
                mean_e_m=rounded(sum(p["error_e_m"] for p in rows) / len(rows)),
                mean_n_m=rounded(sum(p["error_n_m"] for p in rows) / len(rows)),
                mean_h_m=rounded(sum(p["error_h_m"] for p in rows) / len(rows)),
                max_horizontal_m=max(p["horizontal_m"] for p in rows), max_abs_h_m=max(abs(p["error_h_m"]) for p in rows))
        if own:
            # 반 픽셀 원점 판정용: 마킹 기준이 어긋나면 x·y 평균 잔차가 한쪽으로 치우친다.
            result.update(marks=len(own), mean_residual_x_px=rounded(sum(m["residual_x_px"] for m in own) / len(own), 3),
                          mean_residual_y_px=rounded(sum(m["residual_y_px"] for m in own) / len(own), 3))
        return result

    gps = stats.get("gps_errors") or {}
    biases = {camera: dict(values["bias"]) for camera, values in (stats.get("camera_errors") or {}).items()
              if isinstance(values, dict) and values.get("bias")}
    centers = photo_centers(project)
    for camera, bias in biases.items():
        if camera in centers:
            bias["shift_at_photos_m"] = [rounded(v) for v in bias_shift(bias, centers[camera])]
        elif test == "B":
            run.warn("bias_center", "사진 위치(opensfm/exif, reference_lla.json)를 읽지 못해 편향을 사진 위치에서의 값으로 "
                     "바꾸지 못했습니다. 아래 편향은 이동 성분만 읽은 것이라 회전이 섞였을 수 있습니다", source=camera)
    result = dict(gcp=summary("gcp"), check=summary("checkpoint"),
                  gps_errors={k: gps.get(k) for k in ("mean", "std", "error", "average_error", "average_gps_std")},
                  gps_bias=biases,
                  reconstruction={k: recon.get(k) for k in ("components", "initial_shots_count", "reconstructed_shots_count",
                                                            "reconstructed_points_count")})
    # 덩어리가 나뉘었거나 사진이 빠지면 A와 B가 같은 사진으로 만든 결과가 아니다.
    if recon.get("components") != 1:
        run.error("components", f"재구성이 {recon.get('components')}개 덩어리로 나뉘었습니다. 덩어리 사이의 위치 관계는 믿을 수 없습니다")
    lost = shots[0] - shots[1]
    if lost:
        text = f"입력 {shots[0]}장 중 {shots[1]}장만 재구성됐습니다(빠진 사진 {lost}장, 허용 {need['max_lost']}장)"
        if lost > need["max_lost"]:
            run.error("shots_lost", f"{text}. 빠진 사진이 횡단 구간과 상관없어 받아들일 수 있으면 설정 odx.max_lost_photos를 "
                      "그 수로 올리고, 아니면 그 사진을 두 시험의 입력에서 빼고 다시 처리하세요")
        else:
            run.warn("shots_lost", text)
    # 일정한 높이 기준 오류는 A에서는 GPS 오차 평균으로, B에서는 편향 추정값으로 드러난다. B는 편향 보정 뒤의 값이라
    # 평균이 0에 가까워야 한다(실제 확인: 편향 -25.2 m일 때 평균 -0.002 m).
    mean = [(gps.get("mean") or {}).get(axis) for axis in "xyz"]
    if not all(isinstance(v, (int, float)) and isfinite(v) for v in mean):
        run.warn("gps_mean", "stats.json에 GPS 오차 평균이 없어, 결과가 사진 위치와 일정하게 다른지 확인하지 못했습니다")
    elif any(abs(v) > need["bias_warn"] for v in mean):
        text = f"결과 - 사진 위치의 평균: 동 {mean[0]:.3f}, 북 {mean[1]:.3f}, 상 {mean[2]:.3f} m"
        if test == "B":
            run.error("gps_offset", f"B 시험인데 편향 보정 뒤에도 결과가 사진 위치와 일정하게 다릅니다({text}). GPS 편향이 추정되지 "
                      "않았거나, 서로 어긋난 사진 위치와 GCP가 함께 쓰였습니다")
        else:
            run.warn("gps_offset", f"GCP 기준 결과가 넣어 준 사진 위치와 일정하게 다릅니다({text}). 높이 기준(지오이드)과 좌표계를 확인하세요")
    if test == "B" and (not biases or any(unestimated(bias) for bias in biases.values())):
        run.error("bias_missing", "B 시험인데 GPS 편향이 추정되지 않았습니다(stats.json에 회전 0, 이동 0, 축척 1 또는 없음). "
                  "ODX가 재구성을 합쳤거나 편향 보정이 적용되지 않은 처리입니다")
    for camera, bias in biases.items():
        t = bias.get("shift_at_photos_m") or bias.get("translation") or [0, 0, 0]
        if test == "B" and any(abs(v) > need["bias_warn"] for v in t):
            run.warn("gps_bias", f"ODX가 사진 위치를 평균 동 {t[0]:.3f}, 북 {t[1]:.3f}, 상 {t[2]:.3f} m 옮겨 GCP에 맞췄습니다"
                     "(GPS 편향 보정. 상이 음수면 사진 높이가 GCP 기준보다 높았다). "
                     "이 값이 크면 사진 위치의 높이 기준 오류가 숨겨진 것입니다", source=camera)
    return result, points, marks


def read_gcp_list(text):
    """gcp_list.txt -> 좌표계 줄, {점명: (동, 북, 높이)}, {점명: {사진: (px, py)}}"""
    lines = text.splitlines()
    positions, marks = {}, {}
    for line in lines[1:]:
        fields = line.split()
        if len(fields) >= 7:
            name = " ".join(fields[6:])
            positions[name] = tuple(float(v) for v in fields[:3])
            marks.setdefault(name, {})[fields[5]] = (float(fields[3]), float(fields[4]))
    return (lines[0].strip() if lines else ""), positions, marks


def header_crs(header):
    """gcp_list.txt 첫 줄의 좌표계. ODX가 받는 'EPSG:n', PROJ 문자열, 'WGS84 UTM 52N' 꼴을 읽는다. 못 읽으면 None."""
    zone = re.fullmatch(r"WGS84\s+UTM\s+(\d{1,2})([NS])", header, re.IGNORECASE)
    try:
        if zone:
            return CRS.from_epsg((32600 if zone.group(2).upper() == "N" else 32700) + int(zone.group(1)))
        return CRS.from_user_input(header)
    except (ProjError, ValueError):
        return None


@tolerant("gcp_list.txt와 ODX가 읽은 점의 대조")
def compare_gcp(run, project, points, size):
    """ODX가 실제로 읽은 점(opensfm/ground_control_points.json)이 프로젝트의 gcp_list.txt와 값까지 같은지 대조한다.
    이름과 개수만 보면, gcp_list.txt를 고친 뒤 ODX를 다시 돌리지 않은 처리(좌표만 다름)가 통과한다."""
    if points is None:
        return
    path = project / "gcp_list.txt"
    if not path.is_file():
        if points:
            run.error("gcp_list_missing", "프로젝트 폴더에 gcp_list.txt가 없어 ODX가 읽은 점과 대조할 수 없습니다", source=str(path))
        return
    header, positions, marks = read_gcp_list(run.read(path))
    given = {name: len(images) for name, images in marks.items()}
    read = {name: p["marks"] for name, p in points.items()}
    if given != read:
        changed = sorted(n for n in given.keys() | read.keys() if given.get(n) != read.get(n))
        run.error("gcp_not_reflected", f"gcp_list.txt와 ODX가 읽은 점·관측 수가 다릅니다: {changed[:10]}")
    for name, p in points.items():
        if (p["role"] == "checkpoint") != name.casefold().startswith("chk-"):
            run.error("point_role", f"점 역할이 이름과 다릅니다: {p['role']}", point=name)
    crs = header_crs(header)
    if crs is None:
        run.warn("gcp_crs", f"gcp_list.txt 첫 줄의 좌표계({header})를 해석하지 못해 평면 좌표는 대조하지 않고 높이만 대조했습니다")
    back = Transformer.from_crs("EPSG:4326", crs, always_xy=True) if crs else None
    moved, shifted = {}, []
    for name in sorted(positions.keys() & points.keys()):
        east, north, height = positions[name]
        where = points[name]["position"]
        gap = abs(where["altitude"] - height)
        if back:
            got_e, got_n = back.transform(where["longitude"], where["latitude"])
            gap = max(gap, hypot(got_e - east, got_n - north))
        if not gap <= POSITION_TOLERANCE_M:
            moved[name] = gap
        for image, (px, py) in marks[name].items():
            projection, wh = points[name]["observations"].get(image), size(image)
            if projection is None or wh is None:
                continue
            # OpenSfM 정규화 좌표 -> 픽셀(맨 위 왼쪽 픽셀의 중심이 0,0). 실제 처리 결과로 확인한 식이다.
            got_x = projection[0] * max(wh) + (wh[0] - 1) / 2
            got_y = projection[1] * max(wh) + (wh[1] - 1) / 2
            if not hypot(got_x - px, got_y - py) <= PIXEL_TOLERANCE:
                shifted.append(f"{name}/{image}")
    if moved:
        run.error("gcp_not_reflected", f"ODX가 읽은 점 좌표가 gcp_list.txt와 다릅니다(가장 큰 차이 {max(moved.values()):.3f} m): "
                  f"{sorted(moved)[:10]}. gcp_list.txt를 바꾼 뒤 ODX를 다시 처리하지 않았는지 확인하세요")
    if shifted:
        run.error("gcp_not_reflected", f"ODX가 읽은 마킹 픽셀이 gcp_list.txt와 다릅니다({len(shifted)}개): {shifted[:5]}")


def load_manifest(run, folder):
    path = folder / "ab_manifest.json"
    if not path.is_file():
        raise InputError(f"--verified 폴더에 ab_manifest.json이 없습니다. verify-ab가 성공한 실행 폴더를 주세요: {folder}")
    try:
        data = json.loads(run.read(path))
    except ValueError as exc:
        raise InputError(f"ab_manifest.json을 읽을 수 없습니다: {exc}") from exc
    if not isinstance(data, dict) or not isinstance(data.get("files"), dict) or not isinstance(data.get("counts"), dict):
        raise InputError(f"ab_manifest.json의 형식이 다릅니다. verify-ab가 성공한 실행 폴더를 주세요: {folder}")
    return data


def check_verified(run, project, manifest, log, points):
    """ODX가 쓴 입력이 verify-ab로 확인한 것과 같은지 대조한다."""
    counts = manifest["counts"]
    if log and log.get("usable_images") != counts.get("photos"):
        run.error("photo_count", f"ODX 사용 사진 {log.get('usable_images')}장, verify-ab 확인 {counts.get('photos')}장")
    for name, digest in manifest["files"].items():
        path = project / name
        if not path.is_file():
            run.error("input_moved", f"프로젝트에 {name}이 없어 verify-ab 확인본과 대조할 수 없습니다")
        elif run.digest(path) != digest:
            run.error("input_changed", f"{name}이 verify-ab 확인 이후 바뀌었습니다")
    if points is not None:
        roles = [p["role"] for p in points.values()]
        if (roles.count("gcp"), roles.count("checkpoint")) != (counts.get("gcp"), counts.get("check")):
            run.error("point_count", f"ODX가 읽은 GCP {roles.count('gcp')}점·검사점 {roles.count('checkpoint')}점이 "
                      f"verify-ab 확인({counts.get('gcp')}, {counts.get('check')})과 다릅니다")


def read_project(run, project, need, manifest):
    """ODX 프로젝트 하나를 읽고, 시험을 무효로 만드는 문제를 run에 적는다."""
    size = image_sizes(project)
    log = read_log(run, project, need["version"], need["quality"])
    test = log["test"] if log else None
    config = read_config(run, project, test)
    points = read_points(run, project)
    stats, point_rows, mark_rows = read_stats(run, project, test, need, size, points)
    compare_gcp(run, project, points, size)
    if manifest:
        check_verified(run, project, manifest, log, points)
    else:
        run.warn("no_verified", "--verified가 없어 verify-ab로 확인한 입력과의 대조를 생략했습니다")
    unread = sum(value is None for value in size.cache.values())
    if unread:
        run.warn("residual_px", f"images 폴더에서 크기를 읽지 못한 사진 {unread}장은 픽셀 잔차 계산과 마킹 대조를 하지 않았습니다")
    return dict(test=test, log=log, config=config, points=points, stats=stats, point_rows=point_rows, mark_rows=mark_rows)


def check_pair(run, mine, pair, need, manifest):
    """짝이 되는 시험(A면 B, B면 A)을 같은 기준으로 읽어 대조한다. 두 처리는 force-gps만 달라야 하고,
    짝도 그 자체로 유효한 처리여야 한다(옵션만 같고 실패했거나 입력이 다른 처리를 짝으로 받지 않는다)."""
    probe = Quiet(run)
    other = read_project(probe, pair, need, manifest)
    record = dict(project=str(pair), errors=probe.found, options_differ=[])
    if probe.found:
        run.error("pair_invalid", f"짝 시험 자체에 문제가 있습니다: {', '.join(probe.found)}. "
                  "짝 폴더를 --project로 odx-report를 실행해 내용을 확인하세요")
    a, b = mine["log"], other["log"]
    if a and b:
        for key, label in (("engine", "엔진"), ("version", "버전"), ("images", "사진 수")):
            if a[key] != b[key]:
                run.error("pair_differs", f"A/B 두 처리가 서로 다릅니다. {label}: 이 처리 {a[key]}, 짝 {b[key]}")
        if a["test"] == b["test"]:
            run.error("pair_same_test", f"두 처리가 모두 {a['test']} 시험입니다(force-gps가 같음). A와 B를 짝지어야 합니다")
        ours, theirs = a["options"], b["options"]
        changed = sorted(key for key in ours.keys() | theirs.keys()
                         if key not in PAIR_IGNORED and ours.get(key) != theirs.get(key))
        if changed:
            shown = ", ".join(f"{key}(이 처리 {ours.get(key)}, 짝 {theirs.get(key)})" for key in changed[:10])
            run.error("pair_options", f"A/B 두 처리의 ODX 옵션이 force-gps 말고도 다릅니다: {shown}"
                      + (f" 외 {len(changed) - 10}개" if len(changed) > 10 else ""))
        record["options_differ"] = changed
    if a:
        a["pair"] = record
    shots = [side["stats"]["reconstruction"]["reconstructed_shots_count"] for side in (mine, other) if side["stats"]]
    if len(shots) == 2 and shots[0] != shots[1]:
        run.error("pair_differs", f"A/B 두 처리가 재구성한 사진 수가 다릅니다: 이 처리 {shots[0]}장, 짝 {shots[1]}장")


def odx_report(cfg, run, stage, args):
    group = cfg.section("odx")
    need = dict(version=str(group.get("expected_version", EXPECTED_VERSION)),
                bias_warn=positive(group.get("bias_warn_m", 0.5), "odx.bias_warn_m"),
                max_lost=whole(group.get("max_lost_photos", 0), "odx.max_lost_photos"),
                quality={key: choice(group.get(f"expected_{key}", "high"), QUALITIES, f"odx.expected_{key}")
                         for key in ("pc_quality", "feature_quality")})
    project, pair = args.project, args.pair
    # 명령에 준 폴더가 틀린 것은 ODX 결과의 문제가 아니므로 읽기 전에 멈춘다.
    if not project.is_dir():
        raise InputError(f"ODX 프로젝트 폴더가 아닙니다: {project}")
    if pair is not None and not pair.is_dir():
        raise InputError(f"--pair가 ODX 프로젝트 폴더가 아닙니다: {pair}")
    if pair is not None and pair.resolve() == project.resolve():
        raise InputError("--pair에는 --project와 다른 시험의 프로젝트 폴더를 주어야 합니다")
    manifest = load_manifest(run, args.verified) if args.verified else None
    mine = read_project(run, project, need, manifest)
    if pair is not None:
        check_pair(run, mine, pair, need, manifest)
    test, log, stats, points = mine["test"], mine["log"], mine["stats"], mine["points"]
    write_csv(run.path / "point_errors.csv", POINT_FIELDS, mine["point_rows"])
    write_csv(run.path / "mark_residuals.csv", MARK_FIELDS, mine["mark_rows"])
    data = dict(version=1, kpg=__version__, project=str(project), test=test, log=log, opensfm_config=mine["config"],
                points=None if points is None else {name: dict(role=p["role"], marks=p["marks"]) for name, p in points.items()},
                results=stats, verified=str(args.verified) if args.verified else None)
    (run.path / "odx_report.json").write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8", newline="\n")
    if log:
        run.summary(f"시험 {test}: ODX {log['version']}, 처리시간 {log['total_time_s']}초, 사용 사진 {log['usable_images']}장, "
                    f"위치 갱신 {log['updated_positions']}장")
    if stats:
        for role, label in (("check", "검사점"), ("gcp", "GCP")):
            s = stats[role]
            if "rmse_3d_m" in s:
                run.summary(f"{label} {s['with_error']}/{s['points']}점  RMSE 수평 {s['rmse_horizontal_m']} m, "
                            f"높이 {s['rmse_h_m']} m, 3차원 {s['rmse_3d_m']} m  (높이 평균 {s['mean_h_m']} m)")
            if "mean_residual_x_px" in s:
                run.summary(f"{label} 마킹 잔차 평균 x {s['mean_residual_x_px']} px, y {s['mean_residual_y_px']} px ({s['marks']}개)")
        for camera, bias in stats["gps_bias"].items():
            if test != "B":
                continue        # A 시험은 편향을 추정하지 않는다(실제 stats.json에는 이동 0, 축척 1로 적힌다)
            if unestimated(bias):
                run.summary(f"GPS 편향 보정 [{camera}] 추정되지 않음")
                continue
            t = [rounded(v, 3) for v in bias.get("shift_at_photos_m") or bias.get("translation") or [0, 0, 0]]
            run.summary(f"GPS 편향 보정 [{camera}] 사진 위치를 평균 동 {t[0]:.3f}, 북 {t[1]:.3f}, 상 {t[2]:.3f} m 옮김"
                        + ("" if "shift_at_photos_m" in bias else " (이동 성분만 읽음)"))
    return f"ODX 시험 {test or '?'} 결과 요약"
