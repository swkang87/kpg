"""odx-report 1의 입력 검증. JSON에 저장된 다른 폴더 경로는 열지 않는다."""
from concurrent.futures import CancelledError
import csv
from hashlib import sha256
import io
import json
from math import cos, hypot, isfinite, radians, sin
from pathlib import Path
import re

from pyproj import Transformer
from pyproj.exceptions import ProjError

from . import odx_report as odx
from .config import InputError, number
from .report import Run
from .selection import geo_names


AXES = ("error_e_m", "error_n_m", "error_h_m")
ERRORS = (*AXES, "horizontal_m", "error_3d_m")
COORDINATES = ("point", "easting", "northing", "height", "crs")


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("품질보고서 작성을 중단했습니다")


def _unique(pairs):
    data = {}
    for key, value in pairs:
        if key in data:
            raise InputError(f"중복된 JSON 항목입니다. {key}")
        data[key] = value
    return data


def _json(text):
    # Python json은 기본적으로 NaN/Infinity와 1e999를 받아들인다.
    def finite(value):
        result = float(value)
        if not isfinite(result):
            raise InputError("JSON 수치가 유한하지 않습니다")
        return result

    return json.loads(text, object_pairs_hook=_unique, parse_float=finite, parse_constant=finite)


def _id(text):
    if not isinstance(text, str) or not text.strip() or text != text.strip() or not text.isprintable():
        raise InputError("점명과 사진명에 빈 값이나 제어 문자가 있습니다")
    return text


def _photo(text):
    if re.search(r"[/\\:]", _id(text)) or Path(text).suffix.lower() not in (".jpg", ".jpeg"):
        raise InputError("폴더를 제외한 JPG 사진명이 필요합니다")
    return text


def _count(value):
    if not ((type(value) is int and value >= 0) or (isinstance(value, str) and value.isdecimal())):
        raise InputError("사진, 점, 관측 수에 음수가 아닌 정수가 필요합니다")
    return int(value)


class Inputs:
    """호출자가 지정한 파일만 읽고, 보고서에 쓰는 입력의 SHA-256을 기록한다."""

    def __init__(self, cancel):
        self.cancel = cancel
        self.hashes = {}
        self.stamps = {}

    def text(self, path, *, external=False):
        check(self.cancel)
        if path.is_symlink() or not path.is_file():
            raise InputError(f"검수에 필요한 파일을 찾을 수 없거나 링크입니다. {path}")
        st = path.stat()
        raw = path.read_bytes()
        key = "reference" if external else path.name
        digest = sha256(raw).hexdigest()
        if path in self.stamps and digest != self.hashes[key]:
            raise InputError(f"검수 중 입력이 바뀌었습니다. {path.name}")
        self.stamps[path] = st
        self.hashes[key] = digest
        try:
            return raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            if external:
                return raw.decode("cp949")
            raise InputError(f"UTF-8로 작성한 KPG 실행 결과가 필요합니다. {path.name}")

    def table(self, path, fields, *, external=False):
        reader = csv.DictReader(io.StringIO(self.text(path, external=external), newline=""), strict=True)
        if tuple(reader.fieldnames or ()) not in fields:
            raise InputError(f"{path.name} 열 구성이 다릅니다. " + " 또는 ".join(",".join(f) for f in fields))
        rows = []
        for row in reader:
            check(self.cancel)
            if None in row or None in row.values():
                raise InputError(f"{path.name} {reader.line_num}행의 열 수가 다릅니다")
            rows.append(row)
        return rows

    def verify(self):
        for path, st in self.stamps.items():
            check(self.cancel)
            now = path.stat()
            if (now.st_size, now.st_mtime_ns, now.st_ino) != (st.st_size, st.st_mtime_ns, st.st_ino):
                raise InputError(f"검수 중 입력이 바뀌었습니다. {path.name}")


def report(inputs, folder):
    data = _json(inputs.text(folder / "odx_report.json"))
    if type(data["version"]) is not int or data["version"] != 1 or not _id(data["project"]):
        raise InputError("KPG odx-report 버전 1 결과 폴더를 선택하세요")
    if not isinstance(data.get("verified"), str) or not data["verified"].strip():
        raise InputError("verify-ab 입력 대조 기록이 필요합니다. odx-report에 --verified를 지정하세요")
    diagnostics = inputs.table(folder / "diagnostics.csv", [Run.fields])
    if any(r["level"] != "WARNING" or r["code"] == "no_verified" for r in diagnostics):
        raise InputError("odx-report 진단표에 오류가 있거나 A/B 입력 대조 기록이 없습니다")
    test = data["test"]
    last = inputs.text(folder / "run_log.txt").rstrip().splitlines()[-1]
    if last != f"성공: ODX 시험 {test} 결과 요약 (경고 {len(diagnostics)}건)":
        raise InputError("odx-report 성공 기록과 진단 건수를 확인하세요")
    log, config = data["log"], data["opensfm_config"]
    options = log["options"]
    pair = log.get("pair")
    b = test == "B"
    if (test not in ("A", "B") or test != log["test"] or log["success"] is not True
            or log["force_gps"] is not b or log["use_exif"] is not False
            or bool(options.get("force_gps")) is not b or options.get("use_exif")
            or config["bundle_use_gcp"] is not True
            or (not b and config["bundle_use_gps"] is not False)
            or (b and (config["bundle_use_gps"] is False or config["bundle_compensate_gps_bias"] is not True))
            or (pair is not None and (pair["errors"] != [] or pair["options_differ"] != []))):
        raise InputError("A/B 시험 구분, GCP·GPS 설정 또는 짝 대조 결과가 올바르지 않습니다")
    if any(log[k] != expected or options[k] != expected
           for k, expected in (("pc_quality", "high"), ("feature_quality", "high"), ("pc_classify", True))):
        raise InputError("비교시험에는 고품질 점군·특징점(high)과 지면 분류가 필요합니다")
    biases = data["results"]["gps_bias"]
    if b and (not biases or any(odx.unestimated(v) for v in biases.values())):
        raise InputError("B 시험의 GPS 편향 추정 결과가 필요합니다")
    recon = data["results"]["reconstruction"]
    initial = _count(recon["initial_shots_count"])
    aligned = _count(recon["reconstructed_shots_count"])
    if (not 0 < aligned <= initial <= _count(log["usable_images"]) or recon["components"] != 1
            or log["updated_positions"] != log["usable_images"]):
        raise InputError("ODX 사진 수와 재구성 통계를 확인하세요")
    points = inputs.table(folder / "point_errors.csv", [odx.POINT_FIELDS])
    marks = inputs.table(folder / "mark_residuals.csv", [odx.MARK_FIELDS])
    return data, points, marks, diagnostics


def parse_rows(data, points, marks):
    known = data["points"]
    seen = set()
    for p in points:
        name = _id(p["point"])
        role = "checkpoint" if name.casefold().startswith("chk-") else "gcp"
        if (name not in known or name in seen or p["role"] != role or known[name]["role"] != role):
            raise InputError(f"점명 중복, 역할 또는 원본 점 목록 불일치. {name}")
        seen.add(name)
        p["imported_marks"] = _count(known[name]["marks"])
        for key in ("total_marks", "used_marks"):
            p[key] = _count(p[key]) if p[key] else None
        if (p["used_marks"] or 0) > (p["total_marks"] or 0):
            raise InputError(f"사용한 관측이 전체 관측보다 많습니다. {name}")
        for key in (*ERRORS, "mean_residual_px"):
            p[key] = float(number(p[key], key)) if p[key] else None
        if any(p[k] is None for k in ERRORS):
            if role == "checkpoint" or not p["note"] or any(p[k] is not None for k in ERRORS):
                raise InputError(f"점 오차 성분이 누락되었습니다. {name}")
        else:
            for n, key in ((2, "horizontal_m"), (3, "error_3d_m")):
                # odx-report가 성분과 길이를 각각 0.0001 m로 반올림한다.
                if p[key] < 0 or abs(p[key] - hypot(*(p[k] for k in AXES[:n]))) > .00014:
                    raise InputError(f"오차 성분과 길이가 다릅니다. {name}")
    if not seen or seen != set(known):
        raise InputError("원본 점 목록과 점 오차표의 점명이 다릅니다")
    if not any(p["role"] == "gcp" for p in points):
        raise InputError("기준점이 없는 결과는 A/B 시험에 사용할 수 없습니다")
    pairs = set()
    for m in marks:
        name, image = _id(m["point"]), _photo(m["image"])
        if (name, image) in pairs or name not in known or known[name]["role"] != m["role"]:
            raise InputError(f"마킹 대응 중복 또는 점 역할 불일치. {name} / {image}")
        pairs.add((name, image))
        for key in odx.MARK_FIELDS[3:]:
            m[key] = float(number(m[key], key))
        for axis in ("x", "y"):
            residual = m[f"reprojected_p{axis}"] - m[f"marked_p{axis}"]
            if abs(residual - m[f"residual_{axis}_px"]) > .00051:
                raise InputError(f"기존 마킹과 재투영 좌표의 잔차가 다릅니다. {name} / {image}")


class _Audit:
    """ODX 원본 대조 시 기존 odx-report와 같은 해석기와 허용 반올림을 쓴다."""

    def __init__(self, inputs, photos):
        self.inputs = inputs
        self.photos = photos

    def read(self, path):
        text = self.inputs.text(path)
        if path.name == "log.json":
            self.messages = [str(m.get("message")) for stage in _json(text)["stages"]
                             for m in stage.get("messages") or []]
        if path.name == "stats.json":
            # 기존 해석기가 사진 크기를 읽기 전에 프로젝트 밖을 가리키는 파일명을 차단한다.
            for p in (_json(text).get("gcp_errors") or {}).get("details") or []:
                for obs in p.get("observations") or []:
                    if obs["shot_id"] not in self.photos:
                        raise InputError("재투영 관측의 사진명이 프로젝트와 다릅니다")
        return text

    def error(self, code, message, **where):
        raise InputError(f"프로젝트 재대조 실패 [{code}] {message}")

    def warn(self, *args, **kwargs):
        pass  # 원본 진단표의 경고를 그대로 표시한다.


def _same_rows(source, rebuilt, fields):
    return (sorted(tuple(row[k] for k in fields) for row in source) ==
            sorted(tuple("" if row.get(k) is None else str(row[k]) for k in fields) for row in rebuilt))


def project_evidence(inputs, root, data, points, marks):
    """원본을 명시한 경우만 읽는다. 보고서와 로그·점 오차·관측을 대조한 뒤 근거를 보충한다."""
    for part in ("images", "opensfm", "opensfm/stats", "opensfm/exif", "opensfm/reference_lla.json"):
        if (root / part).is_symlink():
            raise InputError("링크를 거치지 않는 ODX 프로젝트를 지정하세요")
    gcp = inputs.text(root / "gcp_list.txt")
    header, positions, imported = odx.read_gcp_list(gcp)
    names = {_photo(name) for name in geo_names(inputs.text(root / "geo.txt"), header)}
    files = {p.name for p in (root / "images").iterdir() if p.is_file() and p.suffix.lower() in (".jpg", ".jpeg")}
    if (names != files or len(names) != data["log"]["usable_images"] or
            any((root / "images" / name).is_symlink() for name in names)):
        raise InputError("사진 목록, geo.txt와 odx-report의 사용 사진 수를 확인하세요")
    if (set(positions) != set(data["points"]) or sum(map(len, imported.values())) != len(gcp.splitlines()) - 1
            or any(not set(obs) <= names for obs in imported.values())):
        raise InputError("gcp_list.txt의 점명, 사진명 또는 중복 관측을 확인하세요")
    for line in gcp.splitlines()[1:]:
        fields = line.split()
        xyz = tuple(float(number(v, "기준 좌표")) for v in fields[:3])
        if not all(isfinite(float(v)) for v in fields[3:5]):
            raise InputError("유한한 마킹 픽셀 좌표가 필요합니다")
        if xyz != positions[" ".join(fields[6:])]:
            raise InputError("한 점의 기준 좌표가 관측마다 다릅니다")
    if any(p.is_symlink() for p in (root / "opensfm/exif").glob("*.exif")):
        raise InputError("링크된 EXIF 파일을 대조할 수 없습니다")
    audit = _Audit(inputs, names)
    # 허용 누락 수와 GPS 편향 경고값은 기존 실행에서 이미 적용했다. 여기서는 결과의 동일성만 대조한다.
    need = dict(version=data["log"]["version"], quality={"pc_quality": "high", "feature_quality": "high"},
                max_lost=len(names), bias_warn=float("inf"))
    raw = odx.read_project(audit, root, need, None)
    observed = {name: dict(role=p["role"], marks=p["marks"]) for name, p in raw["points"].items()}
    if (raw["log"] != {k: v for k, v in data["log"].items() if k != "pair"}
            or raw["config"] != data["opensfm_config"] or observed != data["points"]
            or raw["stats"] != data["results"]
            or not _same_rows(points, raw["point_rows"], odx.POINT_FIELDS)
            or not _same_rows(marks, raw["mark_rows"], odx.MARK_FIELDS)):
        raise InputError("지정한 ODX 프로젝트와 odx-report의 처리 조건, 점 또는 관측 결과가 다릅니다")
    for name, item in raw["points"].items():
        if set(item["observations"]) != set(imported[name]):
            raise InputError(f"gcp_list.txt와 OpenSfM의 사진별 관측 대응이 다릅니다. {name}")
    aligned = None
    rec = root / "opensfm/reconstruction.json"
    reason = "reconstruction.json 없음"
    if rec.is_file():
        # 밀집점 정보까지 포함한 대형 JSON을 통째로 메모리에 올리지 않는다.
        reason = "reconstruction.json 64 MiB 초과"
        if rec.stat().st_size <= 64 * 1024**2:
            parts = _json(inputs.text(rec))
            if not isinstance(parts, list) or len(parts) != 1 or not isinstance(parts[0]["shots"], dict):
                raise InputError("reconstruction.json의 재구성 수와 사진 목록을 확인하세요")
            aligned = set(parts[0]["shots"])
            if (not aligned <= names or
                    len(aligned) != data["results"]["reconstruction"]["reconstructed_shots_count"]):
                raise InputError("reconstruction.json의 정렬 사진과 집계 수가 다릅니다")
            reason = "opensfm/reconstruction.json의 shots"
    return dict(names=names, aligned=aligned, evidence=reason, messages=audit.messages,
                positions=positions, imported=imported, header=header)


def _transform(inputs, project, evidence):
    if not evidence:
        raise InputError("외부 좌표와 대조하려면 측량 원본이 있는 ODX 프로젝트를 지정하세요")
    crs = odx.header_crs(evidence["header"])
    if (not crs or not crs.is_projected or not crs.to_epsg() or
            any(a.unit_conversion_factor != 1 for a in crs.axis_info)):
        raise InputError("외부 좌표에는 기준점과 같은 미터 단위 투영 EPSG 좌표계가 필요합니다")
    ref = _json(inputs.text(project / "opensfm/reference_lla.json"))
    lat, lon = (radians(float(number(ref[k], k))) for k in ("latitude", "longitude"))
    if abs(lat) > radians(90) or abs(lon) > radians(180):
        raise InputError("OpenSfM 기준 위경도를 확인하세요")
    try:
        geo = Transformer.from_crs(crs, 4326, always_xy=True)
    except ProjError as exc:
        raise InputError("외부 검사점의 좌표계 변환을 준비할 수 없습니다") from exc

    def xyz(point):
        e, n, h = point
        lng, latitude = geo.transform(e, n, errcheck=True)
        return odx.ecef(latitude, lng, h)

    def error(row):
        if row["crs"].upper() != f"EPSG:{crs.to_epsg()}":
            raise InputError("외부 결과와 gcp_list.txt의 좌표계가 다릅니다")
        a = xyz(evidence["positions"][row["point"]])
        b = xyz(tuple(float(number(row[k], k)) for k in COORDINATES[1:4]))
        # 지심좌표 차를 OpenSfM과 같은 국소 동·북·상 축으로 회전한다.
        dx, dy, dz = (v - u for u, v in zip(a, b))
        inward = cos(lon)*dx + sin(lon)*dy
        return (-sin(lon)*dx + cos(lon)*dy, -sin(lat)*inward + cos(lat)*dz, cos(lat)*inward + sin(lat)*dz)

    return error


def external_errors(inputs, path, points, project, evidence):
    rows = inputs.table(path, [("point", *AXES), COORDINATES], external=True)
    expected = {p["point"] for p in points if p["role"] == "checkpoint"}
    if not expected or {r["point"] for r in rows} != expected or len(rows) != len(expected):
        raise InputError("외부 CSV는 같은 독립 검사점 전부를 CHK- 포함 점명으로 한 번씩 담아야 합니다")
    convert = _transform(inputs, project, evidence) if "crs" in rows[0] else None
    result = {}
    for row in rows:
        check(inputs.cancel)
        try:
            vector = convert(row) if convert else tuple(float(number(row[k], k)) for k in AXES)
        except ProjError as exc:
            raise InputError("외부 검사점 좌표를 변환할 수 없습니다") from exc
        if not all(map(isfinite, vector)):
            raise InputError("외부 검사점 오차가 유한하지 않습니다")
        result[row["point"]] = vector
    return result, ("좌표" if convert else "오차")
