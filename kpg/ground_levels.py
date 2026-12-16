"""직접 입력한 중심 지반고를 해당 측선의 원지형에 한 번만 적용한다."""
from copy import deepcopy
from dataclasses import replace

from designcore.geometry import number


SCOPES = {"center": "중심선만", "section": "횡단 함께"}
_AXES = ("e_m", "n_m", "right_e", "right_n")


def index_levels(data):
    entries = data.get("ground_levels", [])
    if not isinstance(entries, list):
        raise ValueError("직접 입력 지반고 목록을 확인하세요")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() != {
                "station_m", "face", "position", "terrain_z_m", "elevation_m", "side_shift_m", "scope"}:
            raise ValueError("직접 입력 지반고의 측선과 높이를 확인하세요")
        s = float(number(entry["station_m"], "지반고 측점"))
        face, position = entry["face"], entry["position"]
        if face not in ("single", "before", "after") or (s, face) in result:
            raise ValueError(f"{s:g} m 직접 입력 지반고의 중복 또는 단면 구분을 확인하세요")
        if entry["scope"] not in ("center", "section") or not isinstance(position, list) or len(position) != 4:
            raise ValueError("지반고 적용 범위와 측선 위치를 확인하세요")
        for value in (*position, entry["terrain_z_m"], entry["elevation_m"], entry["side_shift_m"]):
            number(value, "측선 위치와 지반고")
        result[s, face] = entry
    return result


def apply_level(points, position, entry):
    if not entry:
        return points
    center = [p.elevation_m for p in points if p.offset_m == 0]
    if ([getattr(position, name) for name in _AXES] != entry["position"]
            or center != [entry["terrain_z_m"]]):
        raise ValueError(f'{entry["station_m"]:g} m 측선 위치·방향 또는 원지반이 달라 직접 입력을 적용할 수 없습니다')
    return tuple(replace(p, elevation_m=entry["elevation_m"] if p.offset_m == 0
                         else p.elevation_m + entry["side_shift_m"]) for p in points)


def change_level(state, row, elevation=None, scope="section"):
    """수정은 현재 값에서 시작하고 복원은 해당 측점의 직접 입력만 해제한다."""
    updated = deepcopy(state)
    data = updated.project
    levels = index_levels(data)
    key = row["station_m"], row["face"]
    old = levels.pop(key, None)
    if elevation is not None:
        if row.get("issue") or row.get("ground_z_m") is None or (row.get("feature_ids") and not old):
            raise ValueError("미산정 단면 또는 별도 보완 지반은 직접 입력할 수 없습니다")
        if scope not in SCOPES:
            raise ValueError("지반고를 적용할 범위를 선택하세요")
        current = row["ground_z_m"]
        dz = number(elevation, "직접 입력 지반고") - number(current, "현재 지반고")
        shift = number(old["side_shift_m"], "횡단 이동량") if old else 0
        if scope == "section":
            shift += dz
        levels[key] = dict(station_m=key[0], face=key[1], position=[row[name] for name in _AXES],
                           terrain_z_m=old["terrain_z_m"] if old else current,
                           elevation_m=elevation, side_shift_m=float(shift), scope=scope)
    if levels:
        data["ground_levels"] = [levels[k] for k in sorted(levels)]
    else:
        data.pop("ground_levels", None)
    return updated
