"""원본 점 번호와 측정 조건을 보존하며 측정 한 건을 CSV와 ZWCAD용 DXF로 저장한다."""
from math import ceil, floor, hypot, isfinite, isnan
from pathlib import Path
import shutil
import tempfile

from . import report
from .config import InputError
from .measure_record import Record
from .sections import Section, Sheet, draw_plan, draw_sections


POINT_FIELDS = ("sequence", "point_number", "easting", "northing", "z", "classification")
PROFILE_FIELDS = ("profile", "station", "offset", "easting", "northing", "z", "points")


def _summary(mode, result):
    if mode == "distance":
        return dict(horizontal=result.horizontal, slope_length=result.slope_length, dz=result.dz,
                    grade_percent=result.grade, azimuth_deg=result.azimuth)
    if mode == "profile":
        return dict(cross_sections=len(result) - 1)
    row = dict(area=result.area, perimeter=result.perimeter)
    if mode == "volume":
        row.update(base_z=result.base_z, step=result.step, cut=result.cut, fill=result.fill, net=result.net,
                   covered_area=result.covered_area, coverage=result.coverage, points=result.points)
    return row


def _draw_measurement(path, hits, mode):
    import ezdxf

    # 사무실의 mm 도면에 붙여 넣을 때 좌표가 1,000배로 변하지 않게 삽입 단위를 비운다.
    drawing = ezdxf.new("R2010", units=0)
    drawing.layers.add("KPG_MEASURE", color=3)
    space = drawing.modelspace()
    layer = {"layer": "KPG_MEASURE"}
    if mode == "distance":
        space.add_line(hits[0].xyz, hits[1].xyz, dxfattribs=layer)
    else:
        space.add_polyline3d([hit.xyz for hit in hits], close=True, dxfattribs=layer)
    drawing.saveas(path)


def _sheet(section, profile, layer):
    """빈 칸마다 선을 끊는다. 고립된 표본은 draw_sections에서 점으로 그린다."""
    runs = []
    run = []
    for offset, height, count in zip(profile.offsets, profile.heights, profile.counts, strict=True):
        if not isfinite(offset) or count < 0 or int(count) != count:
            raise InputError("단면 거리와 점 수를 확인하세요")
        if count == 0 and isnan(height):
            run = []
            continue
        if not count or not isfinite(height):
            raise InputError("단면의 높이와 점 수가 맞지 않습니다")
        if not run:
            runs.append(run)
        run.append((offset, height, count))
    if not runs:
        section.name += " (NO DATA)"
        return Sheet(section, [], 0, 1)
    low = min(z for run in runs for _, z, _ in run)
    high = max(z for run in runs for _, z, _ in run)
    return Sheet(section, [(layer, runs)], floor(low) - 1, ceil(high) + 1)


def _profiles(folder, hits, profiles, settings, ground):
    start, end = (hit.xyz[:2] for hit in hits)
    de, dn = end[0] - start[0], end[1] - start[1]
    length = hypot(de, dn)
    if not length or not profiles or profiles[0].station is not None:
        raise InputError("종단 시작점과 끝점, 첫 종단 자료를 확인하세요")
    tangent = de / length, dn / length

    def along(distance):
        return start[0] + distance * tangent[0], start[1] + distance * tangent[1]

    layer = "KPG_GROUND" if ground else "KPG_SURFACE"
    source = "GROUND CLASS 2" if ground else "ALL POINTS"
    sections = [Section(f"PROFILE ({source})", 0, start, tangent, 0, length)]
    width = settings["width"]
    for index, p in enumerate(profiles[1:], 1):
        if p.station is None or not isfinite(p.station):
            raise InputError("횡단 측점 거리를 확인하세요")
        sections.append(Section(f"XS{index} STA {p.station:.3f}", p.station, along(p.station), tangent, width, width))
    # 평면 위치도에는 종단 제목이 없으므로 첫 횡단의 측점명에도 분류 조건을 표시한다.
    if len(sections) > 1:
        sections[1].name += f" ({source})"
    sheets = [_sheet(section, p, layer) for section, p in zip(sections, profiles)]

    def rows():
        for section, p in zip(sections, profiles):
            longitudinal = p.station is None
            for offset, height, count in zip(p.offsets, p.heights, p.counts):
                east, north = along(offset) if longitudinal else section.at(offset)
                yield dict(profile="종단" if longitudinal else "횡단", station=p.station, offset=offset,
                           easting=east, northing=north, z=height if count else None, points=count)

    report.write_csv(folder / "profiles.csv", PROFILE_FIELDS, rows())
    draw_plan([start, end], sections[1:], folder / "measurement.dxf", text=0.3, align_labels=True)
    # 긴 노선이나 넓은 횡단에서도 DXF 눈금 수가 측정점 수보다 지나치게 커지지 않도록 한다.
    tick = max(5, ceil(length / 1000), ceil(width / 10))
    draw_sections(sheets, {"offset_tick_m": tick}, folder / "profiles.dxf",
                  with_points=False, grounds=((layer, 3 if ground else 4),))


def export_measurement(directory, *, mode, hits, result, crs, ground=False, settings=None) -> Path:
    """측정 결과 폴더를 새로 만들고, 실패한 경우 이번 호출에서 만든 폴더만 제거한다."""
    hits = list(hits)
    if not crs or crs == "미지정" or any(len(hit.xyz) != 3 or not all(map(isfinite, hit.xyz)) for hit in hits):
        raise InputError("원본 점의 좌표계와 좌표를 확인하세요")
    if mode == "volume":
        calculated = dict(base_z=result.base_z, step=result.step)
        if settings is not None and settings != calculated:
            raise InputError("체적 계산에 쓴 기준고, 격자 크기와 내보내기 조건이 다릅니다")
        settings = calculated
    settings = settings if settings is not None else {}
    Record(mode, tuple(hit.id for hit in hits), ground, settings)
    summary = dict(mode=mode, crs=crs, unit="m", ground_only="yes" if ground else "no")
    summary.update({f"setting_{key}": value for key, value in settings.items()})
    summary.update(_summary(mode, result))
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    folder = Path(tempfile.mkdtemp(prefix=f"KPG-{mode}-", dir=directory))
    try:
        points = (dict(sequence=i, point_number=int(hit.id) + 1, easting=hit.xyz[0], northing=hit.xyz[1],
                       z=hit.xyz[2], classification=hit.classification) for i, hit in enumerate(hits, 1))
        report.write_csv(folder / "points.csv", POINT_FIELDS, points)
        report.write_csv(folder / "measurement.csv", list(summary), [summary])
        if mode == "profile":
            _profiles(folder, hits, result, settings, ground)
        else:
            _draw_measurement(folder / "measurement.dxf", hits, mode)
    except BaseException:
        shutil.rmtree(folder)
        raise
    return folder
