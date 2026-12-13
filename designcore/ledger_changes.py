"""검산한 두 토적표의 구간과 정산을 대조한다. 증감의 부호는 후판 - 전판이다."""
from math import fsum, isclose, isfinite


_FACE = {"before": 0, "single": 1, "after": 2}
_FIELDS = {
    "station_m": "측점 위치", "ground_z_m": "지반고", "design_z_m": "계획고", "source": "단면 근거",
    "cut_m2": "절토", "fill_m2": "성토", "soil_m2": "토사", "ripping_m2": "리핑암", "blasting_m2": "발파암",
    "subgrade_m2": "노상", "embankment_m2": "노체", "topsoil_m2": "표토", "removal_m2": "철거",
    "clearing_m": "벌개제근 폭", "excavation_m2": "터파기", "backfill_m2": "공제 전 되메우기",
    "sand_m2": "모래부설",
    "excavation_soil_m2": "터파기 토사", "excavation_ripping_m2": "터파기 리핑암",
    "excavation_blasting_m2": "터파기 발파암",
}
_SETTLEMENT = {
    "deduction_m3": "관로 등 공제", "backfill_m3": "공제 후 되메우기",
    "generated_bank_m3": "발생토(자연)", "required_bank_m3": "소요토(자연)",
    "reuse_bank_m3": "전용토(자연)", "surplus_bank_m3": "사토(자연)", "import_bank_m3": "반입토(자연)",
    "surplus_loose_m3": "사토(느슨한 상태)", "import_loose_m3": "반입토(느슨한 상태)",
}


def _check(previous, result):
    for record in (previous, result):
        p = record["project"]
        if (record["format"] != "KPG-ledger-result/1" or p["format"] != "KPG-ledger/1"
                or p["kind"] not in ("road", "site") or not record["rows"] or not p["revision"]):
            raise ValueError("비교할 토적표 결과의 형식, 구분, 판번호와 단면을 확인하세요")
    a, b = previous["project"], result["project"]
    for key, name in (("project_id", "과업 ID"), ("kind", "과업 종류"), ("horizontal_crs", "평면 좌표계"),
                      ("vertical_datum", "표고 기준")):
        if not a[key] or a[key] != b[key]:
            raise ValueError(f"{name} 미지정 또는 불일치로 두 판을 비교할 수 없습니다")
    if a["revision"] == b["revision"]:
        raise ValueError("같은 판번호로는 비교할 수 없습니다. 새 판번호를 지정하세요")
    if b.get("base_revision") and b["base_revision"] != a["revision"]:
        raise ValueError("후판이 지정한 기준 판번호와 전판의 판번호가 다릅니다")
    if previous.get("input_sha256") and previous["input_sha256"] == result.get("input_sha256"):
        raise ValueError("서로 다른 판의 입력 지문이 같습니다")


def _routes(rows):
    routes = {}
    for r in rows:
        route = routes.setdefault(r["alignment_id"], {})
        key = r["station_id"], r["face"]
        if key in route or key[1] not in _FACE:
            raise ValueError("같은 노선의 측점 ID와 전후 구분이 중복되거나 잘못됐습니다")
        route[key] = r
    return routes


def _same(a, b):
    # 크기에 관계없이 0과 양수는 구분하고 실수 표현 차이만 허용한다.
    return a == b or type(a) in (float, int) and type(b) in (float, int) and isclose(a, b, rel_tol=1e-15)


def _same_point(a, b):
    if a is None or b is None:
        return a is b
    return (a["station_id"] == b["station_id"] and a["face"] == b["face"]
            and _same(a["station_m"], b["station_m"]))


def _same_extent(a, b):
    if not a or not b:
        return False
    for first, second in ((iter(a.values()), iter(b.values())), (reversed(a.values()), reversed(b.values()))):
        if not _same_point(next(first), next(second)):
            return False
    # 구간 분할은 허용하되 같은 노선의 양 끝과 실제 연장이 모두 일치해야 한다.
    def length(route):
        return fsum(r["distance_m"] for r in route.values() if r["distance_m"] is not None)
    return _same(length(a), length(b))


def _delta(a, b, comparable):
    if not comparable or a is None or b is None:
        return None
    if _same(a, b):
        return 0.0
    value = b - a
    if not isfinite(value):
        raise ValueError("두 판의 증감이 계산 범위를 초과했습니다")
    return value


def _deltas(a, b, comparable):
    return {k: _delta(a.get(k), b.get(k), comparable) for k in sorted(a.keys() | b.keys())}


def _starts(route):
    rows = list(route.values())
    return dict(zip(route, [None, *rows[:-1]]))


def _fields(a, b):
    return [name for k, name in _FIELDS.items() if not _same(a.get(k), b.get(k))]


def _rows(alignment, old, new, policy):
    previous, current = _starts(old), _starts(new)

    def order(key):
        row = new.get(key) or old[key]
        return row["station_m"], _FACE[key[1]], key[0]

    for key in sorted(old.keys() | new.keys(), key=order):
        a, b = old.get(key), new.get(key)
        row = b or a
        before = a["amounts"] if a else {}
        after = b["amounts"] if b else {}
        comparable = False
        if not a:
            status, reasons = "added", ["단면 추가"]
        elif not b:
            status, reasons = "removed", ["단면 삭제"]
        else:
            left, right = previous[key], current[key]
            names = _fields(a, b)
            reasons = [", ".join(names) + " 변경"] if names else []
            same_start = _same_point(left, right)
            same_distance = _same(a["distance_m"], b["distance_m"])
            if not same_distance:
                reasons.append("구간 거리 변경")
            direct = bool(names) or (same_start and not same_distance)
            if not same_start:
                reasons.append("구간 시작 단면 변경")
            else:
                comparable = _same_point(a, b) and same_distance
                if left and b["distance_m"] and _fields(left, right):
                    reasons.append("직전 단면 변경")
            if policy and b["distance_m"]:
                reasons.extend(policy)
            if a["issues"] != b["issues"]:
                reasons.append("검토 사유 변경")
            if not reasons and any(not _same(before.get(k), after.get(k)) for k in before.keys() | after.keys()):
                reasons.append("구간 수량 변경")
            status = "changed" if direct else "affected" if reasons else "unchanged"
        yield dict(alignment_id=alignment, station_id=key[0], face=key[1], station_m=row["station_m"],
                   status=status, stale=status != "unchanged", reasons=reasons,
                   before=dict(before), after=dict(after), delta=_deltas(before, after, comparable))


def _policies(a, b):
    active = []
    if a["ground_state"] != b["ground_state"]:
        active.append("철거 기준 변경")
    if a["rounding"] != b["rounding"] or a["rounding"] != "none" and a["digits"] != b["digits"]:
        active.append("구간 반올림 또는 절사 정책 변경")
    return active


def _settlement(record):
    return dict((record.get("balance") or {}).get("totals", {}),
                deduction_m3=(record.get("pipe") or {}).get("deduction_m3"),
                backfill_m3=record.get("backfill_m3") if "backfill_m3" in record["totals"] else None)


def compare(previous: dict, result: dict) -> dict:
    """전판과 후판의 입력 무결성과 산출값을 호출부에서 검산한 뒤 호출한다."""
    _check(previous, result)
    a, b = previous["project"], result["project"]
    policy = _policies(a["policy"], b["policy"])
    reasons = list(policy)
    if a["policy"] != b["policy"] and not policy:
        reasons.append("표시 자릿수 또는 기준 기록 변경")
    if a.get("pipe") != b.get("pipe") or a.get("no_pipe_evidence") != b.get("no_pipe_evidence"):
        reasons.append("관로 공제 조건 또는 근거 변경")
    if a.get("materials") != b.get("materials"):
        reasons.append("재료 배분 또는 정산 조건 변경")
    old, new = _routes(previous["rows"]), _routes(result["rows"])
    rows, issues = [], []
    for alignment in dict.fromkeys([*old, *new]):
        left, right = old.get(alignment, {}), new.get(alignment, {})
        if not _same_extent(left, right):
            issues.append(f"{alignment} 노선 범위 또는 실제 연장 변경. 전체 증감 보류")
        rows.extend(_rows(alignment, left, right, policy))
    totals = _deltas(previous["totals"], result["totals"], not issues)
    first, second = _settlement(previous), _settlement(result)
    settlement = [dict(key=k, label=name, before=first.get(k), after=second.get(k),
                       delta=_delta(first.get(k), second.get(k), not issues))
                  for k, name in _SETTLEMENT.items() if first.get(k) is not None or second.get(k) is not None]
    return dict(rows=rows, totals=totals, issues=issues, settlement=settlement, reasons=reasons)
