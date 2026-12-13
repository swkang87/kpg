"""설계 검사점과 실제 지형 조정 기준점 연결. 사진별 마킹 수를 기준점 수로 세지 않는다."""
import csv
from math import hypot, isfinite
from pathlib import Path

from scipy.spatial import cKDTree

from .design_road import _fields, _label, _source
from .evidence import read_record
from .design_task import _verify_inputs


def _known(value, key):
    from .design_ground import _known as known
    if not known(_label(value, key)):
        raise ValueError(f"{key} 근거가 없습니다")
    return value


def _units(values):
    if (not isinstance(values, list) or len(values) != 3
            or any(type(v) not in (int, float) or not isfinite(v) or v <= 0 for v in values)):
        raise ValueError("동·북·표고 순의 원자료 기록 단위(m) 세 개가 필요합니다")
    return values


def _precision(cfg, precision):
    _fields(precision, "method control_m survey_m")
    if precision["method"] != "nearest":
        raise ValueError("절사·변환·불명 좌표는 반올림 오차로 대조할 수 없습니다")
    controls, survey = (_units(precision[k]) for k in ("control_m", "survey_m"))
    # 설계 검증표끼리도 대조한다. 두 자료의 반올림 단위를 각각 반영한다.
    for other in (controls, survey):
        x, y, z = [(u+v)/2 for u, v in zip(other, survey)]
        if hypot(x, y) > cfg["horizontal_m"]+1e-12 or z > cfg["height_m"]+1e-12:
            raise ValueError("대장 허용값이 평면·표고 반올림 한계보다 작습니다")


def _odx(files, spec):
    manifest = read_record(files["manifest"])
    lines = files["marks"].read_text(encoding="utf-8-sig").splitlines()
    if (not lines or not isinstance(manifest.get("outputs"), dict) or not isinstance(manifest.get("survey"), dict)
            or manifest.get("horizontal") != lines[0] or lines[0] != spec["horizontal_crs"]
            or manifest.get("outputs", {}).get("gcp_list.txt") != spec["evidence"]["marks"]["sha256"]
            or manifest.get("survey", {}).get("sha256") != spec["evidence"]["survey"]["sha256"]):
        raise ValueError("ODX 좌표계·원측량표·마킹 지문 불일치")
    with files["mapping"].open(encoding="utf-8-sig", newline="") as stream:
        roles = {}
        for row in csv.DictReader(stream):
            name = row.get("output")
            if not name or name in roles or row.get("role") not in ("gcp", "check"):
                raise ValueError("ODX 점명 대응표 중복 또는 역할 불명")
            roles[name] = row["role"]
    found = {}
    for row in lines[1:]:
        parts = row.split()
        if len(parts) < 7 or parts[-1] not in roles:
            raise ValueError("ODX 마킹·점명 대응표 불일치")
        name = parts[-1]
        if roles[name] == "check":
            continue
        xyz = list(map(float, parts[:3]))
        if name.startswith("CHK-") or found.setdefault(name, xyz) != xyz:
            raise ValueError("ODX 검사점 역할 또는 기준점 좌표 불일치")
    return found


def read(root, spec, book, context, tracked):
    """확인된 조정 목록을 처리 증거와 고정한다. 입력 점목록 전체를 사용했다고 추정하지 않는다."""
    fields = spec.get("control_record")
    if fields is None:
        return None
    _fields(fields, "path", "sha256")
    files = {}
    path, digest = _source(root, fields, files)
    src = read_record(path)
    _fields(src, "method processing_revision reviewer reason horizontal_crs vertical_datum length_unit "
            "terrain_sha256 height_reference precision evidence points", "point_check")
    method = src["method"]
    if method not in ("ODX", "PIX4Dmatic", "photo_no_gcp", "TS", "GNSS"):
        raise ValueError("기준 지형의 조정 방식이 필요합니다")
    for k in ("processing_revision", "reviewer", "reason"):
        _known(src[k], k)
    if (src["terrain_sha256"] != context["terrain_sha256"] or
            any(src[k] != book.config[k] for k in ("horizontal_crs", "vertical_datum", "length_unit"))):
        raise ValueError("조정 기록과 지형 원본·좌표·표고 기준 불일치")
    _precision(book.config, src["precision"])
    height = src["height_reference"]
    if isinstance(height, dict) and height.get("type") == "levelled":
        _fields(height, "type benchmark")
        _known(height["benchmark"], "직접 수준측량 기준")
        for key in ("terrain_height", "survey_height"):
            h = spec[key]
            if (h.get("benchmark") != height["benchmark"] or h.get("conversions") != 0
                    or "geoid_model" in h or "geoid_version" in h):
                raise ValueError("직접 수준측량 근거가 다릅니다")
    else:
        _fields(height, "geoid_model geoid_version")
        for k in ("geoid_model", "geoid_version"):
            if any(spec[key].get(k) != _known(height[k], "지오이드 모델 및 판")
                   for key in ("terrain_height", "survey_height")):
                raise ValueError("지오이드 모델·판 누락 또는 불일치")
    required = "processing survey" + (" manifest marks mapping" if method == "ODX" else "")
    _fields(src["evidence"], required)
    paths = {}
    for key, value in src["evidence"].items():
        _fields(value, "path sha256")
        paths[key], _ = _source(path.parent, value, files)
        if not paths[key].stat().st_size:
            raise ValueError("조정 근거 파일이 비어 있습니다")
    if len(set(paths.values())) != len(paths):
        raise ValueError("처리 기록과 원측량표를 구분하세요")
    marks = _odx(paths, src) if method == "ODX" else None
    rows = src["points"]
    if not isinstance(rows, list) or bool(rows) != (method in ("ODX", "PIX4Dmatic")):
        raise ValueError("실제 조정 기준점 목록과 처리 방법을 확인하세요")
    names, ids = set(), set()
    for r in rows:
        _fields(r, "name observation_id xyz axes")
        name = _known(r["name"], "조정점명")
        uid = _known(r["observation_id"], "조정 관측 ID").casefold()
        xyz = r["xyz"]
        if (name.casefold() in names or uid in ids or r["axes"] not in ("xy", "z", "xyz")
                or not isinstance(xyz, list) or len(xyz) != 3
                or any(type(v) not in (int, float) or not isfinite(v) for v in xyz)):
            raise ValueError("조정점 중복·사용 축·좌표 오류")
        if marks is not None and marks.get(name) != xyz:
            raise ValueError("ODX 조정점이 기준점 목록과 다르거나 검사점입니다")
        names.add(name.casefold())
        ids.add(uid)
    reconciled = None
    if "point_check" in src:
        from .trial_points import check
        reconciled = check(path.parent, src, files)
        if reconciled["holds"]:
            raise ValueError("점 대응 등록 보류 · " + " / ".join(reconciled["holds"][:5]))
    _verify_inputs(files)
    tracked.update(files)
    return dict(method=method, revision=src["processing_revision"], reviewer=src["reviewer"],
                reason=src["reason"], height_reference=height, precision=src["precision"],
                points=rows, point_check=reconciled, sha256=digest, evidence={str(k): v for k, v in files.items()})


def require_table(control):
    if control and control["method"] in ("ODX", "PIX4Dmatic") and not (control.get("point_check") or {}).get("ready"):
        raise ValueError("원측량표와 처리 기록의 점 대응 미확인 · 독립 접수 보류")


def confirm(control):
    if not control:
        raise ValueError("지형 조정 기록 누락 · 독립 시험 등록 보류")
    _verify_inputs({Path(k): v for k, v in control["evidence"].items()})


def cross_check(book, context, rows):
    """사용 축 하나만 일치해도 조정점은 검증용으로 돌리지 않는다. 재관측 증빙으로 우회하지 않는다."""
    ctrl = context.get("controls")
    if ctrl:
        confirm(ctrl)
    history = {}
    old = []
    for event in book.events:
        if event["action"] != "observation":
            continue
        data = event["data"]
        earlier = data["context"].get("controls")
        if earlier:
            if ctrl and earlier["height_reference"] != ctrl["height_reference"]:
                raise ValueError("보관 대장의 지오이드 모델·판 또는 수준측량 기준 불일치")
            if ctrl:
                _precision(book.config, dict(ctrl["precision"], control_m=earlier["precision"]["survey_m"]))
                _precision(book.config, dict(ctrl["precision"], control_m=earlier["precision"]["control_m"]))
                _precision(book.config, dict(earlier["precision"], control_m=ctrl["precision"]["control_m"]))
            history.update({p["observation_id"].casefold(): p for p in earlier["points"]})
        old.extend(data["observation"]["rows"])
    for p in (ctrl or {}).get("points", []):
        key = p["observation_id"].casefold()
        if key in history and history[key]["xyz"] != p["xyz"]:
            raise ValueError("동일 조정 관측 ID의 좌표 변경")
        history[key] = p
    if not history:
        return
    control = list(history.values())
    tree = cKDTree([r["xyz"][:2] for r in control])
    for r in old + rows:
        if r["role"] == "gcp":
            continue
        near = tree.query_ball_point(r["xyz"][:2], book.config["horizontal_m"]+1e-10)
        if r["observation_id"].casefold() in history or any(
                abs(control[i]["xyz"][2]-r["xyz"][2]) <= book.config["height_m"]+1e-10
                or control[i]["axes"] == "xy" for i in near):
            raise ValueError("동일 관측 의심 · 조정 기준점과 검사·지형 관측 중복 " + r["observation_id"])
    require_table(ctrl)
