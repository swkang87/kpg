from dataclasses import dataclass
import math

from .config import InputError, number, positive, required
from .crs import survey_crs
from .marks import table

SURVEY_COLUMNS = dict(name="점명", role="구분", x_north="X", y_east="Y", h="H")
ROLES = {"GCP": "gcp", "기준점": "gcp", "CP": "check", "검사점": "check"}


@dataclass
class Point:
    raw: str
    label: str
    role: str
    enh: tuple[str, str, str]


def output_name(raw, role, names):
    name = raw if names.trim == "preserve" else raw.strip()
    # ODX splits whitespace, then joins point-name tokens with one space.
    if not name or name != " ".join(name.split()) or "\ufeff" in name:
        raise InputError(f"ODX에서 점명을 그대로 재독해할 수 없습니다: {raw!r}")
    if role == "gcp":
        if name.casefold().startswith("chk-"):
            raise InputError(f"GCP 예약 접두어 CHK-: {name}")
        return name
    while name[:4].casefold() == "chk-":
        name = name[4:]
    if not name.strip():
        raise InputError("CHK- 뒤의 검사점 이름이 비었습니다")
    return "CHK-" + name


def read_survey(cfg, run, names, plane):
    survey_crs(cfg, plane)
    group = cfg.section("survey")
    role_map = group.get("role_map", ROLES)
    if not isinstance(role_map, dict) or any(v not in ("gcp", "check") for v in role_map.values()):
        raise InputError("role_map 값은 gcp 또는 check여야 합니다")
    controls = cfg.section("crs").get("survey_controls", {})
    if not isinstance(controls, dict):
        raise InputError("survey_controls는 점명별 독립 기준 좌표 매핑이어야 합니다")
    controls = {names.point(str(label)): control for label, control in controls.items()}
    seen, labels, coords, points = set(), {}, {}, {}
    for row, raw in table(cfg, run, "survey", SURVEY_COLUMNS, True):
        where = dict(source="survey", row=row, point=raw["name"])
        try:
            key = names.point(raw["name"])
            if key in seen:
                raise InputError(f"중복 측량 점명: {raw['name']}")
            seen.add(key)
            role = role_map.get(raw["role"].strip())
            if role is None:
                raise InputError(f"매핑에 없는 역할: {raw['role']!r}")
            label = output_name(raw["name"], role, names)
            label_key = names.point(label)
            if label_key in labels:
                raise InputError(f"출력 점명 충돌: {label} / {labels[label_key]}")
            labels[label_key] = raw["name"]
            # The survey X/Y convention is rearranged only here.
            e, n, h = (number(raw[k], k) for k in ("y_east", "x_north", "h"))
            plane.check(e, n)
            if key in controls:
                control = controls[key]
                if not isinstance(control, dict):
                    raise InputError("독립 기준점은 좌표·허용차 매핑이어야 합니다")
                e0, n0 = (number(required(control, k), k) for k in ("easting_m", "northing_m"))
                tol = positive(required(control, "tolerance_m"), "tolerance_m")
                if math.hypot(e - e0, n - n0) > tol:
                    raise InputError(f"독립 현장 기준점과 불일치: E={e}, N={n}, 기준={e0}, {n0}")
            enh = tuple(format(v, ".3f") for v in (e, n, h))
            coord_key = tuple(float(v) for v in enh)
            if coord_key in coords:
                raise InputError(f"출력 정밀도에서 E/N/H 동일: {coords[coord_key]} / {label}")
            coords[coord_key] = label
            points[key] = Point(raw["name"], label, role, enh)
        except InputError as exc:
            run.error("survey_row", exc, **where)
    for key in controls.keys() - seen:
        run.error("missing_control", "독립 기준점이 측량좌표표에 없습니다", point=key)
    return points
