"""직접 입력한 중심과 좌우 지반고를 해당 측선의 원지형에 한 번만 적용한다."""
from copy import deepcopy
from dataclasses import replace

from designcore.geometry import number
from designcore.ground_features import clip
from designcore.model import Point


SCOPES = {"center": "중심선만", "section": "횡단 함께", "cross": "횡단 직접"}
_AXES = ("e_m", "n_m", "right_e", "right_n")
SIDES = {"left": -1, "right": 1}


def _check_sides(sides):
    if not isinstance(sides, dict) or not sides or not sides.keys() <= SIDES.keys():
        raise ValueError("횡단지반고 좌우 구분을 확인하세요")
    for name, points in sides.items():
        side = "좌측" if name == "left" else "우측"
        if not isinstance(points, list) or not points:
            raise ValueError(f"{side} 지반점이 없습니다")
        last = 0
        for i, pair in enumerate(points, 1):
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError(f"{side} {i}행의 거리와 지반고를 함께 입력하세요")
            distance = number(pair[0], "횡단거리")
            number(pair[1], "횡단지반고")
            if distance <= last:
                raise ValueError(f"{side} {i}행의 거리는 중심에서 멀어지는 순서로 양수를 입력하세요")
            last = distance


def index_levels(data):
    entries = data.get("ground_levels", [])
    if not isinstance(entries, list):
        raise ValueError("직접 입력 지반고 목록을 확인하세요")
    result = {}
    for entry in entries:
        if not isinstance(entry, dict) or entry.keys() - {"sides"} != {
                "station_m", "face", "position", "terrain_z_m", "elevation_m", "side_shift_m", "scope"}:
            raise ValueError("직접 입력 지반고의 측선과 높이를 확인하세요")
        s = float(number(entry["station_m"], "지반고 측점"))
        face, position = entry["face"], entry["position"]
        if face not in ("single", "before", "after") or (s, face) in result:
            raise ValueError(f"{s:g} m 직접 입력 지반고의 중복 또는 단면 구분을 확인하세요")
        if entry["scope"] not in tuple(SCOPES) or not isinstance(position, list) or len(position) != 4:
            raise ValueError("지반고 적용 범위와 측선 위치를 확인하세요")
        if "sides" in entry:
            _check_sides(entry["sides"])
        if entry["scope"] == "cross" and ("sides" not in entry or entry["side_shift_m"] != 0
                                          or entry["terrain_z_m"] != entry["elevation_m"]):
            raise ValueError("횡단지반고와 중심 표고를 확인하세요")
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
    sides = entry.get("sides", {})
    if sides:
        # 수정한 쪽만 대체한다. 입력 범위 밖은 외삽하지 않고 원지형의 결측도 메우지 않는다.
        lo, hi = points[0].offset_m, points[-1].offset_m
        for name, pairs in sides.items():
            sign = SIDES[name]
            new = [Point(sign*x, z) for x, z in pairs]
            if sign < 0:
                points = new[::-1] + [p for p in points if p.offset_m >= 0]
            else:
                points = [p for p in points if p.offset_m <= 0] + new
    shifted = tuple(replace(p, elevation_m=entry["elevation_m"] if p.offset_m == 0
                            else p.elevation_m + entry["side_shift_m"]) for p in points)
    if not sides:
        return shifted
    # 보간·삽입으로 달라진 정점 순서를 다시 매긴다. 원지형의 순번은 그대로 둔다.
    return tuple(replace(p, point_seq=i) for i, p in enumerate(clip(shifted, lo, hi), 1))


def side_points(row, *, terrain=False):
    """표의 좌우는 모두 중심에서 바깥으로 잰 양의 절대거리다."""
    entry = row.get("ground_level", {})
    original = row.get("original_ground", row["ground"])
    result = {}
    for name, sign in SIDES.items():
        pairs = None if terrain else entry.get("sides", {}).get(name)
        if pairs is None:
            pairs = [[sign*x, z] for x, z in original if sign*x > 0]
            if sign < 0:
                pairs.reverse()
        result[name] = [[x, z + entry.get("side_shift_m", 0)] for x, z in pairs]
    return result


def change_sides(state, row, values):
    """해당 측점의 좌우만 바꾼다. 원지형과 같아진 쪽은 직접 지정을 해제한다."""
    if set(values) != SIDES.keys():
        raise ValueError("좌우 지반점을 모두 확인하세요")
    _check_sides(values)
    if row.get("issue") or row.get("ground_z_m") is None or (row.get("feature_ids") and not row.get("ground_level")):
        raise ValueError("미산정 단면 또는 별도 보완 지반은 직접 입력할 수 없습니다")
    updated = deepcopy(state)
    levels = index_levels(updated.project)
    key = row["station_m"], row["face"]
    entry = levels.pop(key, None)
    if not entry:
        entry = dict(station_m=key[0], face=key[1], position=[row[k] for k in _AXES],
                     terrain_z_m=row["ground_z_m"], elevation_m=row["ground_z_m"],
                     side_shift_m=0., scope="cross")
    base, current = side_points(row, terrain=True), side_points(row)
    sides = entry.pop("sides", {})
    shift = number(entry["side_shift_m"], "좌우 이동량")
    for name, points in values.items():
        if points == current[name]:
            continue
        if points == base[name]:
            sides.pop(name, None)
            continue
        if not base[name] or points[-1][0] < base[name][-1][0]:
            raise ValueError(("좌측" if name == "left" else "우측") + " 지반점이 계산 범위까지 필요합니다")
        sides[name] = [[x, float(number(z, "횡단지반고") - shift)] for x, z in points]
    if sides:
        entry["sides"] = sides
    if sides or entry["scope"] != "cross":
        levels[key] = entry
    return _store(updated, levels)


def entered_profile(row):
    """계산 폭 밖의 입력점도 원래의 좌우 거리와 높이로 보여 준다."""
    sides = side_points(row)
    return ([[-x, z] for x, z in reversed(sides["left"])]
            + [[0., row["ground_z_m"]]] + sides["right"])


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
        if scope not in ("center", "section"):
            raise ValueError("지반고를 적용할 범위를 선택하세요")
        current = row["ground_z_m"]
        dz = number(elevation, "직접 입력 지반고") - number(current, "현재 지반고")
        shift = number(old["side_shift_m"], "횡단 이동량") if old else 0
        if scope == "section":
            shift += dz
        levels[key] = dict(station_m=key[0], face=key[1], position=[row[name] for name in _AXES],
                           terrain_z_m=old["terrain_z_m"] if old else current,
                           elevation_m=elevation, side_shift_m=float(shift), scope=scope)
        if old and "sides" in old:
            levels[key]["sides"] = old["sides"]
    return _store(updated, levels)


def _store(updated, levels):
    data = updated.project
    if levels:
        data["ground_levels"] = [levels[k] for k in sorted(levels)]
    else:
        data.pop("ground_levels", None)
    return updated
