"""횡단별 대표 지반선에서 양쪽의 경사 변화와 단차를 검토할 점을 고른다."""
from bisect import bisect_left, bisect_right
import csv
from concurrent.futures import CancelledError
from itertools import pairwise
from math import atan, cos, degrees, hypot, isfinite, radians, sin
from pathlib import Path

from pyproj.exceptions import CRSError

from .cloud_index import hash_file
from .config import InputError
from .crs import projected
from .evidence import regular, verify_result
from .sections import PROFILE_FIELDS, SUMMARY_FIELDS

LABELS = dict(curb_top="경계석 상단", curb_bottom="경계석 하단", ditch="측구 바닥",
              edge="도로 경계", **{"break": "법면 꺾임점"})
_INT = {"points", "filled_bins", "total_bins", "gaps"}


def check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def table(path, fields, limit, cancel):
    if regular(path).stat().st_size > 128*1024**2:
        raise InputError(f"{path.name}은 최대 128 MiB까지 지원합니다")
    with path.open("r", encoding="utf-8-sig", newline="") as fp:
        try:
            data = csv.reader(fp, strict=True)
            if next(data, None) != list(fields):
                raise InputError(f"{path.name} 열 이름이나 순서를 확인하세요")
            for i, row in enumerate(data, 1):
                if i > limit or len(row) != len(fields):
                    raise InputError(f"{path.name} 행 수 한도({limit:,}) 또는 열 수를 확인하세요")
                if i % 1024 == 1:
                    check(cancel)
                yield dict(zip(fields, row))
        except (csv.Error, UnicodeError) as exc:
            raise InputError(f"{path.name} UTF-8 CSV 형식을 확인하세요") from exc


def _parse(row):
    for key, value in row.items():
        if key in ("station", "note"):
            continue
        if not value:
            row[key] = None
            continue
        try:
            v = int(value) if key in _INT else float(value)
            if not isfinite(v) or abs(v) > 1e12:
                raise ValueError
        except (OverflowError, ValueError) as exc:
            raise InputError(f"횡단의 수치를 확인하세요. {row['station']} / {key}") from exc
        row[key] = v
    return row


def xy(section, offset):
    azimuth = radians(section["azimuth_right_deg"])
    return (section["center_easting_m"] + offset*sin(azimuth),
            section["center_northing_m"] + offset*cos(azimuth))


def read_sections(source: Path, cancel=None) -> tuple[dict, list[dict], dict[str, list[dict]]]:
    """검증을 통과한 도면의 측점 요약과 단면 표를 읽는다. 빈 측점도 순서를 유지한다."""
    check(cancel)
    source = Path(source)
    task = verify_result(source, cancel)
    required = {"section_summary.csv", "section_profile.csv"}
    if task["command"] != "cad-sheets" or not required.issubset(task.get("artifacts", {})):
        raise InputError("해시와 횡단 자료가 있는 종횡단 도면(cad-sheets) 결과 폴더를 선택하세요")
    stats = task["summary"]
    try:
        projected(stats.get("crs"))
    except CRSError as exc:
        raise InputError("도면의 미터 투영 좌표계를 확인하세요") from exc
    sections, profiles = {}, {}
    last = -1.
    for row in table(source/"section_summary.csv", SUMMARY_FIELDS, 10_000, cancel):
        name = row["station"]
        s = _parse(row)
        if (not name.isprintable() or not name.startswith("No.") or len(name) > 80 or name in sections
                or any(s[k] is None for k in SUMMARY_FIELDS[1:10])
                or not 0 <= s["azimuth_right_deg"] <= 360 or s["station_m"] <= last
                or min(s["left_m"], s["right_m"]) <= 0 or not 0 <= s["filled_bins"] <= s["points"]):
            raise InputError(f"횡단의 이름·순서·위치·점 개수를 확인하세요. {name}")
        sections[name], profiles[name] = s, []
        last = s["station_m"]
    if not sections or stats.get("stations") != len(sections):
        raise InputError("횡단의 개수와 작업 기록이 다릅니다")
    for row in table(source/"section_profile.csv", PROFILE_FIELDS, 500_000, cancel):
        name = row["station"]
        p = _parse(row)
        if name not in sections or None in p.values() or p["points"] < 1:
            raise InputError(f"횡단 지반선의 측점과 관측값을 확인하세요. {name}")
        s, group, off = sections[name], profiles[name], p["offset_m"]
        e, n = xy(s, off)
        # CSV의 거리·중심·좌표·방위각은 각각 소수 셋째 자리로 반올림된다.
        if (not -s["left_m"]-.001 <= off <= s["right_m"]+.001 or group and off <= group[-1]["offset_m"]
                or hypot(e-p["easting_m"], n-p["northing_m"]) > .002 + abs(off)*.000009):
            raise InputError(f"지반선의 거리 순서나 동·북 좌표를 확인하세요. {name}")
        group.append(p)
    for name, group in profiles.items():
        if (len(group) != sections[name]["filled_bins"]
                or sum(p["points"] for p in group) > sections[name]["points"]):
            raise InputError(f"지반선과 횡단 요약의 점 개수가 다릅니다. {name}")
    for key in required:
        if hash_file(source/key, cancel) != task["artifacts"][key]:
            raise InputError("도면을 읽는 중 횡단 자료가 변경되었습니다")
    return task, list(sections.values()), profiles


def split(points, gap):
    """연속 표본을 구분한다. 입력은 거리와 표고의 쌍이다."""
    start = 0
    for i, (a, b) in enumerate(pairwise(points), 1):
        if b[0]-a[0] > gap + 1e-9:
            yield points[start:i]
            start = i
    if start < len(points):
        yield points[start:]


def _detect(points, settings, gap):
    """중심에서 바깥쪽으로 조사한다. 모든 후보는 실제 횡단의 표본 위치에 둔다."""
    start, turn = settings["start"], settings["angle"]
    found, breaks = {}, []
    for run in split(points, gap):
        if len(run) < 4 or run[-1][0] < start:
            continue
        x, z = zip(*run)
        grades = [(b-a)/(v-u) for (u, a), (v, b) in pairwise(run)]
        # 급한 같은 방향 경사가 연속된 짧은 구간 양끝에 완만한 면이 있는지 확인한다.
        i = 1
        while i < len(grades)-1:
            if x[i] < start or abs(grades[i]) < .35 or abs(grades[i-1]) > .25:
                i += 1
                continue
            j = i+1
            while j < len(grades) and abs(grades[j]) >= .35 and grades[j]*grades[i] > 0:
                j += 1
            dz, dx = abs(z[j]-z[i]), x[j]-x[i]
            if (j < len(grades) and abs(grades[j]) <= .25 and dx <= .35+1e-9
                    and dz+1e-9 >= settings["curb"] and "curb_top" not in found):
                text = f"단차 {dz:.3f} m, 수평 폭 {dx:.3f} m"
                lo, hi = sorted((i, j), key=z.__getitem__)
                found["curb_bottom"] = *run[lo], text
                found["curb_top"] = *run[hi], text
            i = j

        # 저점 양쪽 1.5 m 안에서 회복한 작은 쪽 높이를 쓴다. 평탄한 바닥은 중앙 표본을 택한다.
        i = 1
        while i < len(run)-1:
            j = i
            while j+1 < len(run) and z[j+1] == z[i]:
                j += 1
            k = (i+j)//2
            if x[k] >= start and j+1 < len(run) and z[i-1] > z[i] < z[j+1]:
                left, right = bisect_left(x, x[k]-1.5), bisect_right(x, x[k]+1.5)
                depth = min(max(z[left:k+1]), max(z[k:right]))-z[k]
                if depth+1e-9 >= settings["depth"] and depth > found.get("ditch", (0, 0, "", 0))[3]:
                    found["ditch"] = *run[k], f"양쪽 회복 높이 {depth:.3f} m", depth
            i = j+1

        for i in range(2, len(run)-2):
            if x[i] < start:
                continue
            a = (z[i]-z[i-2])/(x[i]-x[i-2])
            b = (z[i+2]-z[i])/(x[i+2]-x[i])
            change = abs(degrees(atan(b)-atan(a)))
            if change < turn:
                continue
            text = f"경사 {a*100:.1f}%에서 {b*100:.1f}%, 꺾임 {change:.1f}도"
            if (x[0] <= start+gap and abs(a) <= .15 and abs(b) > .15
                    and abs(grades[i]) > .15 and "edge" not in found):
                found["edge"] = *run[i], text
            # 한 칸의 스파이크와 경계석 단차가 긴 법면으로 검출되는 것을 줄인다.
            if (max(abs(a), abs(b)) >= .2
                    and max(abs(grades[i-1]-grades[i-2]), abs(grades[i+1]-grades[i])) <= .25):
                breaks.append((change, *run[i], text))
    if "curb_bottom" in found:
        toe = found["curb_bottom"]
        if toe[0] <= found.get("edge", (float("inf"),))[0]+.35 and points[0][0] <= start+gap:
            if all(b[0]-a[0] <= gap+1e-9 for a, b in pairwise(points) if b[0] <= toe[0]):
                found["edge"] = toe[0], toe[1], "경계석 하단과 일치"
    if "ditch" in found:
        found["ditch"] = found["ditch"][:3]
    outside = max((v[0]+(.6 if k == "ditch" else .25) for k, v in found.items()), default=start)
    first = next((p[1] for p in breaks if p[1] > outside), None)
    if first is not None:
        # 같은 법면의 위·아래에서 무작위로 번갈아 고르는 것을 막기 위해 가까운 꺾임에 우선권을 준다.
        best = max((p for p in breaks if first <= p[1] <= first+.25), key=lambda p: p[0])
        found["break"] = best[1:]
    return found


def detect(sections, profiles, settings, gap, cancel):
    rows = []
    for index, section in enumerate(sections, 1):
        check(cancel)
        name = section["station"]
        points = profiles[name]
        for side, sign in (("L", -1), ("R", 1)):
            selected = [(sign*p["offset_m"], p["elevation_m"]) for p in points if sign*p["offset_m"] >= 0]
            if sign == -1:
                selected.reverse()
            found = _detect(selected, settings, gap)
            by_offset = {p["offset_m"]: p for p in points}
            for kind in LABELS:
                if kind not in found:
                    continue
                distance, z, text = found[kind]
                p = by_offset[sign*distance]
                rows.append(dict(id=f"F{index:05d}-{side}-{kind}", station=name, station_m=section["station_m"],
                                 side=side, kind=kind, offset_m=sign*distance, elevation_m=z,
                                 easting_m=p["easting_m"], northing_m=p["northing_m"], reason=text))
    return rows
