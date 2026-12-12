"""야장 단면과 양단면평균법의 불변 입력 및 출력. 거리ㆍ높이 단위는 m."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Point:
    offset_m: float
    elevation_m: float
    source_id: str = ""
    source_row: int = 0
    point_seq: int = 0


@dataclass(frozen=True)
class Section:
    alignment_id: str
    station_id: str
    station_m: float
    face: str
    station_label: str
    ground: tuple[Point, ...]
    design: tuple[Point, ...]  # 토공 계산선. 빈 튜플이면 지반만 입력한 상태


@dataclass(frozen=True)
class Row:
    section: Section
    cut_m2: float | None
    fill_m2: float | None
    length_m: float | None
    cut_m3: float | None
    fill_m3: float | None
    cumulative_cut_m3: float | None
    cumulative_fill_m3: float | None
    issue: str = ""


@dataclass(frozen=True)
class Suggestion:
    alignment_id: str
    start_id: str
    end_id: str
    message: str
    station_m: float | None = None
    alternative_cut_m3: float | None = None
    alternative_fill_m3: float | None = None


@dataclass(frozen=True)
class Result:
    rows: tuple[Row, ...]
    suggestions: tuple[Suggestion, ...]
