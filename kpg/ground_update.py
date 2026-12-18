"""자동 종횡단 입력을 적용하기 전에 측점과 연결된 입력을 확인한다."""
from copy import deepcopy
from math import isfinite

from designcore.alignment import build_road_alignment
from designcore.ground_features import build_features
from .design_road import _schedule
from .design_section import FACE
from .ground_levels import SCOPES, index_levels


def plan_update(state, rows, line, interval, *, regenerate):
    """현재 편집판을 보존한다. 재생성은 실제 계산과 같은 측점 생성기를 사용한다."""
    updated = deepcopy(state)
    data = updated.project
    levels = index_levels(data)
    data.pop("ground_levels", None)
    old = {(r["station_m"], r["face"]) for r in rows}
    new = old
    if regenerate:
        if "stations" in data:
            raise ValueError("고정 측점 목록은 정체인으로 다시 만들 수 없습니다.")
        if not isfinite(interval) or interval <= 0:
            raise ValueError("정체인 간격은 0보다 큰 수로 입력하세요.")
        if updated.alignment is not None:
            axis = updated.alignment
            axis["station_interval_m"] = interval
            line = build_road_alignment(axis["ips"], axis["start_sta_m"])
        data.pop("additional_stations_m", None)
        features = build_features(data.get("ground_features", []))
        new = {(s, face) for s, _, _, face, _ in _schedule(data, line, interval, data["templates"], features)}

    removed = old - new
    added = new - old
    def describe(keys):
        return ", ".join(f"{s:g} m" + ("" if face == "single" else f" {FACE[face]}")
                         for s, face in sorted(keys))

    for name, title in (("section_edits", "개별 횡단"), ("removal_by_station", "철거"),
                        ("section_lines", "횡단 보조선")):
        keys = {(r["station_m"], r["face"]) for r in data.get(name, [])}
        if keys - new:
            raise ValueError(f"{describe(keys-new)}에 {title} 입력이 연결돼 있습니다. "
                             "해당 입력을 유지할 수 있는 간격을 선택하거나 지반고만 다시 읽으세요.")
    if added and "removal_by_station" in data:
        raise ValueError(f"새 측점 {describe(added)}의 철거 범위가 없습니다. 철거 입력을 먼저 확인하세요.")
    info = [f"단면 {len(old)}개 → {len(new)}개"]
    if removed:
        info.append("제외할 측점   " + describe(removed))
    if added:
        info.append("추가할 측점   " + describe(added))
    for key, entry in sorted(levels.items()):
        effect = ("측점 제외" if key in removed else f'원지형 {entry["terrain_z_m"]:.3f} m')
        sides = " · 좌우 직접점 해제" if entry.get("sides") else ""
        info.append(f'{describe([key])}   {SCOPES[entry["scope"]]}   {entry["elevation_m"]:.3f} m → {effect}{sides}')
    if regenerate:
        info.append("추가점 지정을 해제합니다. 정체인과 설계 경계점은 유지합니다.")
    else:
        info.append("추가점과 정체인 간격은 유지합니다.")
    if levels:
        info.append("직접 입력한 중심과 좌우 지반고를 원지형에서 다시 읽습니다.")
    info.append("계획선·표준횡단과 연결된 개별 편집은 유지하고 토공량을 다시 계산합니다.")
    return updated, "\n".join(info)
