"""사진별 마킹을 점별로 묶고 원관측·처리 기록·조정 목록을 서로 대조한다."""
import csv
from math import hypot, isfinite

from scipy.spatial import cKDTree

from .design_audit_io import _csv_report
from .design_road import _fields, _label, _source
from .design_task import _publish, _save, _verify_inputs
from .evidence import read_record

SURVEY = ("name", "observation_id", "role", "e_m", "n_m", "z_m")
USAGE = ("name", "role", "axes", "photo", "reason")
FIELDS = ("name", "observation_id", "role", "processing", "axes", "photos", "de_m", "dn_m", "dz_m", "issues")


def _table(path, fields):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream)
        if not rows.fieldnames or len(rows.fieldnames) != len(fields) or set(rows.fieldnames) != set(fields):
            raise ValueError("정리표 열 이름과 m 단위를 확인하세요. "+", ".join(fields))
        for r in rows:
            if None in r or None in r.values() or any(x != x.strip() for x in r.values()):
                raise ValueError("점 대응표의 열 수·공백을 확인하세요")
            _label(r["name"], "점명")
            yield r


def _indexed(records, key):
    result = {}
    for r in records:
        label = _label(r[key], key).casefold()
        if label in result:
            raise ValueError("점 이름·원관측 ID 중복 · "+r[key])
        result[label] = r
    return result


def compare(points, survey, usage, count, precision):
    from .trial_controls import _units
    if type(count) is not int or count < 0 or precision.get("method") != "nearest":
        raise ValueError("실제 사용 점 수와 반올림 근거가 필요합니다")
    control = _units(precision["control_m"])
    measured = _units(precision["survey_m"])
    eps = [(x+y)/2+1e-10 for x, y in zip(control, measured)]
    xy = hypot(*eps[:2])
    targets = _indexed(points, "name")
    _indexed(points, "observation_id")
    source = _indexed(survey, "name")
    _indexed(survey, "observation_id")
    processed = {}
    for r in usage:
        name = r["name"].casefold()
        sig = (r["role"], r["axes"], r["reason"])
        v = processed.setdefault(name, dict(sig=sig, name=r["name"], photos=set(), conflict=False))
        if sig != v["sig"]:
            v["conflict"] = True
        if r["photo"]:
            v["photos"].add(r["photo"])
    if not source:
        raise ValueError("원측량표가 비었습니다")
    rows, holds = [], []
    if count != len(points) or count != sum(u["sig"][0] == "used" for u in processed.values()):
        holds.append("52-3J 처리 기록과 실제 사용 점 수 불일치")
    names = list(targets)
    duplicate = set()
    if points:
        xyz = [targets[n]["xyz"] for n in names]
        if any(len(p) != 3 or any(type(t) not in (int, float) or not isfinite(t) for t in p) for p in xyz):
            raise ValueError("조정점 좌표에는 동·북·표고의 유한 숫자를 사용하세요")
        tree = cKDTree([p[:2] for p in xyz])
        for i, j in tree.query_pairs(hypot(*control[:2])+1e-10):
            if abs(xyz[i][2]-xyz[j][2]) <= control[2]+1e-10:
                duplicate.update((names[i], names[j]))
    for name in sorted(source.keys() | targets.keys() | processed.keys()):
        p, measured, use = targets.get(name), source.get(name), processed.get(name)
        issues = []
        actual, axes, reason = use["sig"] if use else ("", "", "")
        role = measured["role"] if measured else ""
        if not measured:
            issues.append("52-3D 원측량표에 없음")
        if name in duplicate:
            issues.append("52-3F 다른 이름의 동일 위치 조정점")
        if role == "gcp" and not (p and actual == "used") and not (not p and actual == "unused" and reason):
            issues.append("52-3E 사용 여부 누락 · 미사용 사유 확인")
        if (role not in ("gcp", "check") or use and use["conflict"] or
                actual not in ("used", "unused", "check") or
                role == "check" and (actual != "check" or p) or role == "gcp" and actual == "check" or
                bool(p) != (actual == "used") or (p and (p["axes"] != axes or axes not in ("xy","z","xyz")))
                or not p and axes):
            issues.append("52-3I 역할·사용 축 충돌")
        delta = [None]*3
        if measured:
            ref = [float(measured[k]) for k in ("e_m", "n_m", "z_m")]
            if not all(map(isfinite, ref)):
                raise ValueError("원측량표 좌표를 확인하세요")
            if p:
                x, y, _ = p["xyz"]
                delta = [a-b for a,b in zip(p["xyz"], ref)]
                if p["observation_id"].casefold() != measured["observation_id"].casefold():
                    issues.append("원관측 ID 불일치")
                if hypot(*delta[:2]) > xy or abs(delta[2]) > eps[2]:
                    issues.append("52-3H 동·북 축 순서 의심" if hypot(x-ref[1], y-ref[0]) <= xy and
                                  hypot(*delta[:2]) > xy else "52-3G 점 좌표 불일치")
        label = (measured or p or use)["name"]
        rows.append(dict(name=label, observation_id=(measured or p or {}).get("observation_id"),
                         role=role, processing=actual, axes=axes, photos=len(use["photos"]) if use else 0,
                         de_m=delta[0], dn_m=delta[1], dz_m=delta[2], issues=" / ".join(issues), reason=reason))
        holds.extend(label+" · "+s for s in issues)
    return dict(rows=rows, holds=holds, used=len(targets), declared=count, ready=not holds)


def check(root, spec, tracked):
    mapping = spec.get("point_check")
    _fields(mapping, "survey usage used_count")
    paths = {}
    for name in ("survey", "usage"):
        _fields(mapping[name], "path sha256")
        paths[name], _ = _source(root, mapping[name], tracked)
    return compare(spec["points"], list(_table(paths["survey"], SURVEY)), list(_table(paths["usage"], USAGE)),
                   mapping["used_count"], spec["precision"])


def run(path, output):
    spec = read_record(path)
    files = {}
    _source(path.parent, dict(path=path.name), files)
    for source in spec["evidence"].values():
        _fields(source, "path sha256")
        _source(path.parent, source, files)
    result = check(path.parent, spec, files)

    def build(folder):
        _csv_report(folder/"points.csv", (*FIELDS, "reason"), result["rows"])
        _save(folder/"points.json", result)
        _verify_inputs(files)
        return result
    return _publish(output, "trial-points", build)
