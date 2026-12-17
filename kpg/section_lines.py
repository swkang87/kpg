"""측점과 직전·직후로 구분한 횡단 보조선. 좌표는 중심 거리와 절대 표고(m)다."""
from copy import deepcopy

from designcore.geometry import number
from .design_section import FACE


def attach_lines(project, rows):
    if "section_lines" not in project:
        return
    by_key = {(r["station_m"], r["face"]): r for r in rows}
    entries = project["section_lines"]
    if not isinstance(entries, list):
        raise ValueError("횡단 보조선 목록을 확인하세요.")
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {"station_m", "face", "lines"}:
            raise ValueError("횡단 보조선의 측점·전후 구분·선 목록을 확인하세요.")
        s = float(number(entry["station_m"], "보조선 측점"))
        face = entry["face"]
        if not isinstance(face, str) or face not in FACE:
            raise ValueError("보조선 전후 구분을 확인하세요.")
        row = by_key.get((s, face))
        if row is None or "cad_lines" in row:
            raise ValueError(f"{s:g} m 보조선 측점이 없거나 중복됐습니다. 전후 구분을 확인하세요.")
        lines = entry["lines"]
        if not isinstance(lines, list) or not lines:
            raise ValueError(f"{s:g} m 보조선 목록을 확인하세요.")
        for line in lines:
            if not isinstance(line, list) or len(line) != 2:
                raise ValueError("보조선의 두 끝점이 필요합니다.")
            for p in line:
                if not isinstance(p, list) or len(p) != 2:
                    raise ValueError("보조선 끝점에 중심 거리와 표고가 필요합니다.")
                for v in p:
                    number(v, "보조선 좌표")
            if line[0] == line[1]:
                raise ValueError("보조선 길이가 0입니다.")
        row["cad_lines"] = deepcopy(lines)


def replace_lines(state, row, lines):
    changed = deepcopy(state)
    entries = changed.project.setdefault("section_lines", [])
    key = dict(station_m=row["station_m"], face=row["face"])
    entries[:] = [r for r in entries if any(r[k] != v for k, v in key.items())]
    if lines:
        entries.append(dict(**key, lines=deepcopy(lines)))
    if not entries:
        changed.project.pop("section_lines")
    return changed
