"""토적표의 산출값과 기록. 출력 도구와 독립적이며 행 참조는 rows의 0부터 세는 순번이다."""
from dataclasses import dataclass

from .factors import summarize
from .model import Result, Row, Suggestion
from .transitions import TRANSITION_SOURCE


@dataclass(frozen=True, kw_only=True)
class TableRow(Row):
    average_cut_m2: float | None
    average_fill_m2: float | None
    is_transition: bool


@dataclass(frozen=True, kw_only=True)
class Transition(Suggestion):
    row_index: int
    cut_m3: float | None
    fill_m3: float | None
    delta_cut_m3: float | None
    delta_fill_m3: float | None


@dataclass(frozen=True)
class AlignmentTotal:
    alignment_id: str
    last_row_index: int
    cut_m3: float | None
    fill_m3: float | None
    simple_difference_m3: float | None
    compact_cut_m3: float | None
    loose_cut_m3: float | None
    bank_for_fill_m3: float | None
    C: float | None
    L: float | None
    C_status: str
    L_status: str


@dataclass(frozen=True)
class EarthworkTable:
    name: str
    revision: str
    transition_mode: str
    rows: tuple[TableRow, ...]
    suggestions: tuple[Transition, ...]
    totals: tuple[AlignmentTotal, ...]
    records: tuple[tuple[str, str, str], ...]


_STANDARD = {
    "standard_id": "기준 ID", "title": "기준명", "edition": "판본", "clause": "조항",
    "source": "출처", "scope": "적용 구간", "contract_notes": "과업 특기사항",
    "exception_reason": "예외 사유", "reviewer": "검토자", "review_note": "검토 메모",
    "applicability_confirmed": "적용 조건 확인",
}
_SOURCE = {
    "source_id": "자료 ID", "role": "자료 용도", "path": "파일", "sha256": "SHA-256",
    "vertical_datum": "표고 기준", "horizontal_crs": "수평 좌표계", "length_unit": "길이 단위",
    "positive_offset": "횡거리 양의 방향", "encoding": "인코딩",
}


def _records(project, checks, mode):
    yield "설계", "사업명", project["name"]
    yield "설계", "판번호", project["revision"]
    for key, title in (("base_revision", "기준 판번호"), ("scenario_role", "시나리오 구분"),
                       ("change_note", "변경 메모")):
        if project.get(key) is not None:
            yield "설계", title, project[key]
    yield "설계", "입력 규격", project.get("schema_version", "미기록")
    yield "설계", "대상", {"road": "도로", "site": "단지"}.get(project.get("mode"), "미기록")
    yield "산출", "전환점 정책", mode
    yield "산출", "면적과 거리", "지반고에서 토공고를 뺍니다. 양수는 절토, 음수는 성토로 나누고 각각 양의 면적을 씁니다. 거리는 누가거리의 차입니다."
    yield "산출", "계산 순서", "두 단면적의 평균에 구간 거리를 곱합니다. 계산 중에 반올림이나 절사를 하지 않습니다."
    yield "산출", "재계산 범위", "본표 거리와 면적에서 구간량과 누가량이 계산됩니다. 정점 변경이나 후보 채택 시 설계 원본으로 다시 산출하세요."
    for check in checks:
        yield check["status"], check["item"], check["message"]
    if not project.get("standards"):
        yield "미검토", "적용 기준", "기준이 등록되지 않았습니다."
    for group, entries, labels in (("기준", project.get("standards", []), _STANDARD),
                                   ("자료", project.get("sources", []), _SOURCE)):
        for i, entry in enumerate(entries, 1):
            for key, label in labels.items():
                value = entry.get(key)
                if isinstance(value, bool):
                    value = "확인" if value else "미확인"
                missing = "미검토" if key in ("edition", "clause", "scope", "source", "applicability_confirmed") else "미기록"
                yield f"{group} {i:02d}", label, value or missing
    if "revision_kind" in project:
        kind = project["revision_kind"]
        yield "설계", "판 구분 (재현판)" if kind == "reproduction" else "판 구분 (개선판)", kind
    if "input_sha256" in project:
        yield "설계", "설계 입력 SHA-256", project["input_sha256"]
    for accepted in project.get("accepted_transitions", []):
        yield "파생 단면", "채택한 전환 구간", "{alignment_id} / {start_id} ~ {end_id}".format(**accepted)


def _average(a, b):
    return (a+b)/2 if a is not None and b is not None else None


def _delta(alternative, original):
    return alternative-original if alternative is not None and original is not None else None


def build_table(result: Result, project: dict, checks: list[dict]) -> EarthworkTable:
    """원본 정점을 유지하고 본표, 검산, 노선별 참고량과 적용 근거를 한 번만 준비한다."""
    policy = project.get("quantity_policy", {})
    default = "existing_only" if project.get("revision_kind") == "reproduction" else "warn_and_suggest"
    mode = policy.get("transition_mode", default)
    rows = []
    last_index = {}
    intervals = {}
    previous = None
    for index, row in enumerate(result.rows):
        section = row.section
        alignment = section.alignment_id
        last_index[alignment] = index
        if previous is not None and previous.section.alignment_id != alignment:
            previous = None
        if previous and row.length_m and result.suggestions:
            intervals[alignment, previous.section.station_id, section.station_id] = index
        rows.append(TableRow(**vars(row),
                             is_transition=bool(section.ground and section.ground[0].source_id == TRANSITION_SOURCE),
                             average_cut_m2=_average(previous.cut_m2, row.cut_m2) if previous else None,
                             average_fill_m2=_average(previous.fill_m2, row.fill_m2) if previous else None))
        previous = row

    suggestions = []
    for s in result.suggestions:
        key = s.alignment_id, s.start_id, s.end_id
        if key not in intervals:
            raise ValueError("전환점 검산 구간을 토적표에서 찾을 수 없습니다.")
        index = intervals[key]
        row = rows[index]
        suggestions.append(Transition(**vars(s), row_index=index, cut_m3=row.cut_m3, fill_m3=row.fill_m3,
                                      delta_cut_m3=_delta(s.alternative_cut_m3, row.cut_m3),
                                      delta_fill_m3=_delta(s.alternative_fill_m3, row.fill_m3)))

    totals = tuple(AlignmentTotal(**entry, last_row_index=last_index[entry["alignment_id"]])
                   for entry in summarize(result, policy))
    return EarthworkTable(project["name"], project["revision"], mode, tuple(rows), tuple(suggestions),
                          totals, tuple(_records(project, checks, mode)))
