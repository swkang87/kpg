"""도로 검토의 사용자 확인과 저장. 실제 선형 계산은 designcore에서 수행한다."""
from copy import deepcopy
from datetime import datetime, timezone
from math import isfinite

from designcore.project import resource
from designcore.road_review import CONDITIONS, FIELDS, NOTES, changes, confirm, review_rows

from .design_task import _save
from .report import write_csv


def retain(data, rows):
    """유효한 수동 입력은 그대로 보존한다. 보류한 값도 이전 근거와 함께 검토 목록에 남긴다."""
    data["geometry_reviews"] = rows
    active = [r["manual"] for r in rows if r["manual"] and not r["stale"]]
    if active:
        data["geometry_checks"] = active
    elif data.get("geometry_checks"):
        data.pop("geometry_checks")


def acknowledge(data, rows, uid, *, reviewer, scope, road_type, design_speed_kmh,
                max_superelevation_pct=None, review_note=None, exception_reason=None, contract_notes=None,
                confirmed=False, standard_id=None):
    """호출자가 복사한 설계안에만 개별 확인을 반영한다. 공유 기준 변경은 별도 행으로 나눈다."""
    target = next((row for row in rows if row["uid"] == uid), None)
    if not target:
        raise ValueError("검토할 선형 항목을 선택하세요")
    if review_note is None:
        review_note = target["review_note"]
    if exception_reason is None:
        exception_reason = target["exception_reason"]
    if contract_notes is None:
        contract_notes = target["contract_notes"]
    if type(confirmed) is not bool:
        raise ValueError("적용 여부를 확인하세요")
    for k, text in (("검토자", reviewer), ("적용 범위", scope), ("도로 유형", road_type),
                    ("메모", review_note), ("특기사항", contract_notes), ("예외 사유", exception_reason)):
        if (not isinstance(text, str) or len(text) > 2048 or
                any(not c.isprintable() and c not in "\t\r\n" for c in text)):
            raise ValueError(f"{k}에 2048자 이내의 문구를 입력하세요")
    if not all(text.strip() for text in (reviewer, scope, road_type)):
        raise ValueError("검토자, 적용 범위와 도로 유형을 입력하세요")
    if type(design_speed_kmh) is not int or design_speed_kmh <= 0:
        raise ValueError("설계속도는 양의 정수로 입력하세요")
    if max_superelevation_pct is not None or target["kind"] == "radius":
        if (type(max_superelevation_pct) not in (int, float) or
                not isfinite(max_superelevation_pct) or max_superelevation_pct <= 0):
            raise ValueError("최대 편경사에 양수를 입력하세요")
    standards = data.setdefault("standards", [])
    ref = target["standard_id"] if standard_id is None else standard_id
    current = next((s for s in standards if s["standard_id"] == ref), None)
    if ref and not current:
        raise ValueError("현재 판의 적용 기준을 찾을 수 없습니다")
    if current:
        basis = current.copy()
    else:
        rules = resource("resources/rules.json")
        basis = {k: rules[k] for k in ("title", "edition", "source")}
        basis.update(clause=rules[target["kind"]]["clause"])
    basis.update(reviewer=reviewer.strip(), scope=scope.strip(), applicability_confirmed=confirmed)
    for k, value in (("contract_notes", contract_notes), ("review_note", review_note),
                     ("exception_reason", exception_reason)):
        if value.strip():
            basis[k] = value.strip()
        else:
            basis.pop(k, None)
    if not current or (basis != current and any(r["uid"] != uid and r["standard_id"] == ref for r in rows)):
        ref = "KPG-" + uid
        used = {r["standard_id"] for r in standards}
        for i in range(1, len(used)+2):
            if ref not in used:
                break
            ref = f"KPG-{uid}-{i}"
        basis["standard_id"] = ref
        standards.append(basis)
    else:
        standards[standards.index(current)] = basis
    timestamp = datetime.now(timezone.utc).isoformat()
    revised = deepcopy(rows)
    confirm(revised, uid, basis, road_type.strip(), design_speed_kmh, max_superelevation_pct, timestamp)
    retain(data, revised)


def report(folder, rows, previous):
    fields = ("uid", "source", "element", "kind", "station_id", "station_m", "start_m", "end_m",
              "face", *FIELDS, "status", "stale", "reason", "message", "calculated_status",
              "standard_id", "title", "edition", "clause", "source_url", "road_type", *CONDITIONS,
              "applicability_confirmed", *NOTES, "reviewed_at")

    def printable(row):
        basis = row["standard"]
        values = {**basis, **row, "source_url": basis.get("source", "")}
        return {key: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                for key in fields if (v := values.get(key)) is not None}

    write_csv(folder / "geometry_reviews.csv", fields, map(printable, rows))
    _save(folder / "review_changes.json", changes(previous, rows))
