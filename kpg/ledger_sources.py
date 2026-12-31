"""기존 설계 계산판의 수량을 검산하고 통합 수량표 입력으로 옮긴다."""

from designcore.geometry import profile
from designcore.model import Point, Section
from designcore.revisions import fingerprint, input_fingerprint

from .design_audit import _check, _groups


_ROAD = "KPG-road-result/1"
_SITE = "KPG-site-result/1"
_BOOK = "KPG-design-result/2"


def _fieldbook(record):
    # 설계 결과의 판 지문에는 단면·구간량도 포함된다. 원본 dict에서는 키를 빼지 않는다.
    payload = dict(record)
    if payload.pop("revision_sha256", None) != fingerprint(payload):
        raise ValueError("야장 결과의 판 지문이 일치하지 않습니다")
    project = record["project"]
    if record["input_sha256"] != input_fingerprint(project):
        raise ValueError("야장 결과의 입력 지문이 일치하지 않습니다")
    # 검사점 등 지문 대조용 자료의 좌표계는 가져오지 않는다.
    books = [s for s in project["sources"] if s["role"] == "fieldbook"]
    if len(books) != 1 or books[0]["length_unit"] != "m" or books[0]["positive_offset"] != "right":
        raise ValueError("야장 한 개와 m 단위, 우측 양수 조건을 확인하세요")
    return books[0]


def _verify_shape(row, road, label):
    """도로·단지에는 판 지문이 없으므로 저장된 단면 형상에서도 절성토를 검산한다."""
    ground = tuple(Point(x, z) for x, z in row["stripped" if road else "ground"])
    design = tuple(Point(x, z) for x, z in row["design"])
    if not road and len(design) == 1 and ground and row["left_m"] == row["right_m"]:
        # 단지 꼭짓점에서 폭이 정확히 0인 단면은 유효하다.
        cut = fill = 0.
    else:
        shape, _ = profile(Section("", "", 0, "single", "", ground, design))
        cut, fill = (shape.cut, shape.fill) if shape else (None, None)
    _check(row["cut_m2"], cut, label + " 형상 절토 면적")
    _check(row["fill_m2"], fill, label + " 형상 성토 면적")


def _section(row, meta, fmt):
    road, site = fmt == _ROAD, fmt == _SITE
    origin = row if road or site else row["section"]
    line = meta["alignment_id"] if road else origin["block_id" if site else "alignment_id"]
    station = origin["station_m"]
    key = "S" + str(station).removesuffix(".0") if site else origin["station_id"]
    label = f"{line} {key} {origin['face']}"
    section = dict(alignment_id=line, station_id=key, station_m=station, face=origin["face"],
                   distance_m=row["length_m"], cut_m2=row["cut_m2"], fill_m2=row["fill_m2"],
                   ground_z_m=row["ground_z_m"] if road else None,
                   design_z_m=row["design_z_m"] if road else None,
                   source=f"{fmt} · {label}")
    if any((row[k] is None) != bool(row["issue"]) for k in ("cut_m2", "fill_m2")):
        raise ValueError(f"{line} {key} 미산정 사유와 절성토 단면적이 일치하지 않습니다")
    if road or site:
        _verify_shape(row, road, label)
    if road and "work_items" in meta:
        items = row["work_items"]
        for area in ("cut_m2", "fill_m2"):
            _check(items[area], row[area], f"{line} {key} 공종별 {area}")
        details = ["removal_m2", "topsoil_m2"]
        if meta["work_items"].get("subgrade_m"):
            details.extend(("subgrade_m2", "embankment_m2"))
        elif items["subgrade_m2"] is not None or items["embankment_m2"] is not None:
            raise ValueError(f"{label} 노상·노체 분리 조건과 저장 면적이 다릅니다")
        for area in details:
            if (items[area] is None) != bool(row["issue"]):
                raise ValueError(f"{label} 미산정 사유와 {area} 단면적이 일치하지 않습니다")
            section[area] = items[area]
    return section


def _convert(record, partial=False):
    fmt = record["format"]
    road, site = fmt == _ROAD, fmt == _SITE
    if fmt == _BOOK:
        coordinates = _fieldbook(record)
        # design-run의 메모리 결과는 tuple, 저장한 JSON은 list다.
        if isinstance(record["rows"], tuple):
            record = {**record, "rows": list(record["rows"])}
    else:
        if record["input"]["length_unit"] != "m":
            raise ValueError("도로·단지 결과의 단위는 m여야 합니다")
        coordinates = record["input"]

    # 검산 명령과 같은 기준으로 구간 길이, 양단면 평균 구간량, 공종별 합계와 누락을 검사한다.
    held = any(r.get("terrain_span", {}).get("blocked") for r in record.get("sections", record.get("rows", [])))
    if held and not (partial and road):
        raise ValueError("측선 사이 지형 결측·사면 검토 전 전체 토적표 발행을 보류합니다"
                         + (". 산정한 구간만 보려면 --partial을 지정하세요" if road else ""))
    groups, _, meta, complete = _groups(record)
    for (line, item), series in groups.items():
        if item == "cut" and not any(row["length_m"] for row in series):
            raise ValueError(f"{line} 노선에 양의 길이 구간이 없어 수량표를 만들 수 없습니다")
    kind = "road" if road else "site" if site else meta["mode"]
    rows = record["sections" if road else "rows"]
    from .terrain_link import notice
    sections, issues = [], []
    warning = notice(record.get("terrain_review"))
    if warning:
        issues.append(warning)
    if not complete:
        issues.append("원판에 미산정 구간이 있습니다. 결측을 0으로 처리하지 않습니다.")
    if record.get("review_notice"):
        issues.append(record["review_notice"])
    issues.extend(record.get("work_item_notes", []))
    gaps = {}
    if road and not complete:
        from .partial_quantity import NOTICE, summary
        part = summary(rows)
        gaps = {gap["end_m"]: gap["reason"] for gap in part["gaps"]}
        issues.insert(0, f"{NOTICE}. 산정 {part['covered_m']:.3f} m / 전체 {part['length_m']:.3f} m, "
                         f"소계 절토 {part['subtotal_cut_m3']:.3f} ㎥ 성토 {part['subtotal_fill_m3']:.3f} ㎥")
        issues.extend(f"빠진 구간 {gap['start_label']} ~ {gap['end_label']} {gap['length_m']:.3f} m · {gap['reason']}"
                      for gap in part["gaps"])
    for row in rows:
        section = _section(row, meta, fmt)
        if gaps and row["length_m"] and row["station_m"] in gaps:
            section["interval_hold"] = gaps[row["station_m"]]
        if row.get("ground_note"):
            section["ground_note"] = row["ground_note"]
            issues.append(f"{section['alignment_id']} {section['station_id']} {section['face']} · {row['ground_note']}")
        sections.append(section)
        if row["issue"]:
            issues.append(f"{section['alignment_id']} {section['station_id']} {section['face']} · {row['issue']}")

    if road:
        state = "post_demo"
        note = "도로의 제거 후 지반선과 토공선으로 산정한 원량입니다. 철거·표토를 다시 공제하지 마세요."
    else:
        state = "unknown"
        note = "원판의 절성토 단면적을 사용했습니다. 철거 적용 여부와 지반고·계획고를 별도 확인하세요."
        issues.append(note)
    if not coordinates.get("horizontal_crs"):
        issues.append("원판에 수평 좌표계가 없습니다. 같은 좌표계인지 별도 확인하세요.")
    project = dict(format="KPG-ledger/1", name=meta["name"], project_id=meta.get("project_id", meta["name"]),
                   revision=meta["revision"], kind=kind, vertical_datum=coordinates["vertical_datum"],
                   horizontal_crs=coordinates.get("horizontal_crs") or "미확인",
                   policy=dict(ground_state=state, digits=3, rounding="none", note=note),
                   sections=sections, source_issues=issues)
    # design-pair의 공통 분기 시작판은 두 판 중 어느 쪽의 비교 상대도 아니다.
    if meta.get("base_revision"):
        project["base_revision"] = meta["base_revision"]
    elif fmt == _BOOK and record.get("base_revision") not in (None, meta["revision"]):
        project["policy"]["note"] += f" 야장 계산 분기 시작판 {record['base_revision']}."
    if meta.get("change_note"):
        project["change_note"] = meta["change_note"]
    return project


def convert(record: dict, *, partial: bool = False) -> dict:
    """저장된 KPG 결과를 읽는다. 외부 파일을 열거나 입력·원판을 수정하지 않는다.

    partial은 빈 구간이 있는 도로에서 산정한 구간만 내보낼 때 명시한다. 전체 합계는 계속 미산정이다."""
    if not isinstance(record, dict) or record.get("format") not in (_ROAD, _SITE, _BOOK):
        raise ValueError("도로 road.json, 단지 site.json 또는 야장 result.json 결과를 지정하세요")
    try:
        return _convert(record, partial)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError("KPG 설계 결과의 필수 항목과 수량을 확인하세요") from exc
