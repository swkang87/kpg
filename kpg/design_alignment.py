"""독립 평면선형 계산기와 측점 성과표를 연결한다."""
from dataclasses import asdict
from fractions import Fraction
from math import inf, nextafter
from pathlib import Path

from designcore.alignment import TransitionCurve, build_road_alignment
from designcore.project import parse_json

from . import __version__
from .design_task import _digest, _file, _publish, _save, _verify_inputs
from .report import write_csv


_LIMIT = 100_000


def _project(raw):
    try:
        data = parse_json(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ValueError("평면선형 JSON은 UTF-8로 저장하세요") from exc
    if not isinstance(data, dict) or data.get("schema_version") != "KPG-alignment/1":
        raise ValueError("평면선형 schema_version은 KPG-alignment/1이어야 합니다")
    if data.keys() != {"schema_version", "start_sta_m", "station_interval_m", "ips"}:
        raise ValueError("평면선형에는 schema_version, start_sta_m, station_interval_m, ips 네 항목이 필요합니다")
    if not isinstance(data["ips"], list) or not 2 <= len(data["ips"]) <= _LIMIT:
        raise ValueError(f"ips 배열에 시점과 종점을 포함해 2~{_LIMIT:,}개 점을 입력하세요")
    interval = data["station_interval_m"]
    if type(interval) not in (float, int) or interval <= 0:
        raise ValueError("station_interval_m에 양수인 측점 간격(m)을 입력하세요")
    return data


def _stations(line, interval):
    # 입력한 소수 간격을 누적 덧셈하지 않는다.
    start = Fraction(str(line.start_sta_m))
    step = Fraction(str(interval))
    end = Fraction(str(line.end_sta_m))
    count = (end - start) // step + 1
    if count > _LIMIT:
        raise ValueError(f"정규 측점이 {_LIMIT:,}개를 초과합니다. 측점 간격을 늘리세요")
    marks = {line.start_sta_m: ["시점"], line.end_sta_m: ["종점"]}
    boundaries = set(marks)
    for c in line.curves:
        boundaries.update((c.bc_m, c.ec_m))
        if isinstance(c, TransitionCurve):
            boundaries.update((c.ts_m, c.st_m))
    for s in getattr(line, "corner_stations", ()):
        boundaries.add(s)
        marks.setdefault(s, []).append("절점")
    # 0.1+0.2와 0.3처럼 표현이 한 칸 다른 정규점은 경계의 실제 누가거리를 쓴다.
    # 서로 다른 두 경계끼리는 절대로 합치지 않는다.
    upper = nextafter(line.end_sta_m, inf)
    if upper < inf and start + count*step <= Fraction(str(upper)):
        count += 1
    previous = None
    for i in range(count):
        s = float(start + i*step)
        if s not in boundaries:
            for near in (nextafter(s, -inf), nextafter(s, inf)):
                if near in boundaries:
                    s = near
                    break
        if s > line.end_sta_m:
            break
        if previous is not None and previous >= s:
            raise ValueError("누가거리에서 연속한 정규 측점을 구분할 수 없습니다. 측점 간격을 늘리세요")
        marks.setdefault(s, []).append("정규")
        previous = s
    for c in line.curves:
        points = ((c.bc_m, "BC"), (c.ec_m, "EC"))
        if isinstance(c, TransitionCurve):
            points = ((c.ts_m, "TS"), (c.bc_m, "SC"), (c.ec_m, "CS"), (c.st_m, "ST"))
        for station, label in points:
            marks.setdefault(station, []).append(f"{label}[{c.ip_index}]")
    if len(marks) > _LIMIT:
        raise ValueError(f"곡선 경계를 포함한 측점이 {_LIMIT:,}개를 초과합니다")
    return [asdict(line.at(s)) | {"kind": "|".join(marks[s])} for s in sorted(marks)]


def run(project_path, output):
    path = _file(Path(project_path))
    raw = path.read_bytes()
    digest = _digest(raw)
    project = _project(raw)
    line = build_road_alignment(project["ips"], project["start_sta_m"])
    record = {
        "format": "KPG-alignment-result/1", "kpg_version": __version__,
        "project": project, "project_sha256": digest,
        "start_sta_m": line.start_sta_m, "end_sta_m": line.end_sta_m,
        "length_m": line.end_sta_m - line.start_sta_m,
        "curves": [asdict(c) for c in line.curves],
        "stations": _stations(line, project["station_interval_m"]),
    }

    def build(folder):
        _save(folder / "alignment_result.json", record)
        rows = record["stations"]
        write_csv(folder / "stations.csv", tuple(rows[0]), rows)
        _verify_inputs({path: digest})
        return record

    return _publish(output, "design-alignment", build)


def command(args):
    folder, record = run(args.project, args.output)
    print(f"평면선형 연장 {record['length_m']:.3f} m, 원곡선 {len(record['curves'])}개, "
          f"측점 {len(record['stations'])}개")
    print(f"측점 좌표와 접선, 우측 법선  {folder / 'stations.csv'}")
    print(f"IP와 곡선 제원, 측점 기록  {folder / 'alignment_result.json'}")
    print("직선과 원곡선의 평면 계산입니다. 도로 설계기준은 별도로 검토하세요.")
    return 0
