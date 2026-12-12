"""확인한 열만 읽는다. 엑셀 수식은 실행하지 않고 참조와 저장값을 따로 대조한다."""
from contextlib import ExitStack
from math import fsum, isclose, isfinite
import re
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.formula import Tokenizer
from openpyxl.formula.tokenizer import TokenizerError
from openpyxl.utils import column_index_from_string, coordinate_to_tuple, range_boundaries

from designcore.work_items import WorkItemKey, difference, interval, rounded


def _value(raw, cached):
    formula = raw.value if raw.data_type == "f" else None
    value = cached.value
    if formula is not None and not isinstance(formula, str):
        return "invalid", None, None
    if cached.data_type == "e" or raw.data_type == "e" or formula and "#REF!" in formula.upper():
        return "error", None, formula
    if formula and "[" in formula:
        return "external", None, formula
    if value is None:
        return ("uncached" if formula else "blank"), None, formula
    if isinstance(value, str) and value.strip() in ("-", "—", "–"):
        return "dash", None, formula
    if type(value) not in (float, int) or not isfinite(value) or abs(value) > 1.e14:
        return "invalid", None, formula
    return ("formula" if formula else "literal"), value, formula


def _missing(formula, sheet, required):
    """셀 참조와 직사각형 범위만 확인한다. 다른 시트의 같은 주소는 제외한다."""
    ranges = []
    try:
        for token in Tokenizer(formula or "").items:
            if token.subtype != "RANGE":
                continue
            prefix, _, name = token.value.rpartition("!")
            if prefix and prefix.strip("'").replace("''", "'") != sheet:
                continue
            box = range_boundaries(name.upper())
            if None not in box:
                ranges.append(box)
    except (TokenizerError, ValueError, IndexError):
        return required
    missing = []
    for cell in required:
        r, c = coordinate_to_tuple(cell)
        if not any(x <= c <= u and y <= r <= v for x, y, u, v in ranges):
            missing.append(cell)
    return missing


def _direct(formula, prev, curr, distance, digits, mode):
    """시산은 직접 양단면 합산식에만 허용한다. 괄호나 연산자가 다른 식은 보류한다."""
    expr = re.sub(r"\s|\$", "", formula or "").upper().lstrip("=")
    for x, y in ((prev, curr), (curr, prev)):
        pair = f"({x}+{y})"
        for body in (f"{pair}/2*{distance}", f"({pair}/2)*{distance}",
                     f"{distance}*{pair}/2", f"{pair}*{distance}/2"):
            if expr == body or any(expr == f"{op}({body},{digits})" for op in (
                    ("ROUND",) if mode == "round" else ("ROUNDDOWN", "TRUNC"))):
                return True
    return False


def _delta(v, stored):
    delta = difference(v, stored)
    if delta is not None and isclose(v, stored, rel_tol=1e-13):
        return 0.0
    return delta


def _validate(block):
    first, last, stations = block["first"], block["last"], block["stations"]
    faces = block.get("faces", ["single"] * len(stations))
    if (type(first) is not int or type(last) is not int or last - first + 1 != len(stations)
            or len(faces) != len(stations) or any(abs(s) > 1.e10 for s in stations)):
        raise ValueError("원표 행 수와 측점·전후 구분을 확인하세요")
    for i, station in enumerate(stations):
        a = i and station == stations[i - 1]
        b = i + 1 < len(stations) and station == stations[i + 1]
        if (i and station < stations[i - 1] or a and b or
                faces[i] != ("after" if a else "before" if b else "single")):
            raise ValueError("증가하는 측점 순서와 동일 측점의 before, after 쌍을 확인하세요")
    keys, occupied = set(), {block["distance"]}
    for item in block["items"]:
        key = WorkItemKey.read(item)
        columns = {item["area"], item["volume"]}
        if (key in keys or len(columns) != 2 or columns & occupied or
                any(column_index_from_string(c) > 16384 for c in columns | occupied)):
            raise ValueError("공종·재료 또는 대응 열의 중복과 열 범위를 확인하세요")
        if any(type(item[k]) is not int for k in ("digits", "total_digits") if k in item):
            raise ValueError("소수 자릿수는 정수로 기입하세요")
        keys.add(key)
        occupied.update(columns)
    return faces


def _distance_replay(formula, get):
    """두 측점의 (번호 × 간격 + 잔거리) 차로 명시된 식만 저장값과 독립 대조한다."""
    match = re.fullmatch(r"=\(([A-Z]+[0-9]+)\*([0-9]+)\+([A-Z]+[0-9]+)\)-"
                         r"\(([A-Z]+[0-9]+)\*\2\+([A-Z]+[0-9]+)\)",
                         re.sub(r"\s|\$", "", formula or "").upper())
    if not match:
        return None
    point, step, plus, prev, prev_plus = match.groups()
    values = [get(address)[1] for address in (point, plus, prev, prev_plus)]
    if None in values or len(step) > 6:
        return None
    i, a, j, b = values
    return (i * float(step) + a) - (j * float(step) + b)


def _block(index, b, get, issue, rows, totals):
    faces = _validate(b)
    first, stations = b["first"], b["stations"]
    positions = []
    for i, (station, face) in enumerate(zip(stations, faces)):
        n = first + i
        distance_cell = b["distance"] + str(n)
        kind, distance, fx = get(distance_cell)
        mapped = difference(station, stations[i - 1]) if i else None
        valid = True
        if not i:
            if distance not in (0, None) or kind not in ("formula", "literal", "blank"):
                issue("first_distance", distance_cell, "시점 앞 거리의 적용 여부를 확인하세요")
            distance = None
        elif distance is None or distance < 0:
            issue("distance", distance_cell, f"거리 미확인 또는 음수 ({kind})")
            distance, valid = None, False
        elif not isclose(distance, mapped, rel_tol=1e-12, abs_tol=1e-9) or bool(distance) != bool(mapped):
            issue("station", distance_cell, f"저장 거리 {distance} m, 측점 차 {mapped} m. 원표 거리로만 검산")
            valid = False
            if not mapped:
                distance = None
        positions.append((dict(row=n, station_m=station, face=face, distance_cell=distance_cell,
                               distance_m=distance, mapped_distance_m=mapped, distance_formula=fx), valid))

    for item in b["items"]:
        key = WorkItemKey.read(item)
        base = dict(block=index, sheet=b["sheet"], work_item=key.work_item,
                    material_class=key.material_class, unit=item["unit"])
        digits, mode = item["digits"], item.get("rounding", "round")
        group = []
        for pos, valid in positions:
            n = pos["row"]
            ac, vc = item["area"] + str(n), item["volume"] + str(n)
            kind, area, afx = get(ac)
            state, stored, formula = get(vc)
            used = area
            if kind == "blank" and b.get("blank_input_zero", False):
                used = 0
            elif area is None or area < 0:
                issue("input", ac, f"면적 또는 폭이 미확인·음수입니다 ({kind})")
                used = None
            expected = mapped = replay = None
            can_simulate = False
            if not group:
                if stored not in (None, 0) or state not in ("formula", "literal", "blank"):
                    issue("first_quantity", vc, "시점 앞 물량은 검산 합계에 포함하지 않습니다")
                state = "start"
            else:
                prev = group[-1]
                a = prev["input_used"]
                expected = interval(a, used, pos["distance_m"], digits, mode)
                mapped = interval(a, used, pos["mapped_distance_m"], digits, mode)
                # 비표준 식의 빈 인수(예: AVERAGE)는 0과 같은 의미가 아니다.
                if state == "blank" or ((area is None or prev["area_value"] is None)
                        and state != "formula"):
                    expected = mapped = None
                if state != "formula":
                    issue("quantity_" + state, vc, "구간 수식 또는 숫자 저장값 확인 필요")
                else:
                    cells = [prev["area_cell"], ac, pos["distance_cell"]]
                    absent = _missing(formula, b["sheet"], cells)
                    if absent:
                        issue("adjacency", vc, "직전·현재 입력 또는 거리 참조 누락 " + ", ".join(absent))
                    elif not _direct(formula, *cells, digits, mode):
                        issue("unsupported", vc, "표준 양단면식과 일치하지 않아 수식 확인 필요")
                        if area is None or prev["area_value"] is None:
                            expected = mapped = None
                    else:
                        can_simulate = valid and expected is not None and _delta(expected, stored) == 0
                if _delta(expected, stored) not in (None, 0):
                    raw_distance = _distance_replay(pos["distance_formula"], get)
                    if raw_distance is not None and raw_distance >= 0:
                        replay = interval(a, used, raw_distance, digits, mode)
                    reason = f"검산 {expected}, 저장 {stored} ({item['unit']})"
                    if replay is not None:
                        reason += f". 거리식 재현 {raw_distance!r} m 적용 시 {replay}"
                    issue("quantity", vc, reason)
                if (expected is not None and mapped is not None and valid and expected != mapped):
                    issue("precision", vc, f"저장 거리 적용 {expected}, 측점 차 적용 {mapped} ({item['unit']})")
            group.append(dict(**base, **pos, area_cell=ac, area_value=area, area_state=kind,
                              area_formula=afx, input_used=used, volume_cell=vc, stored=stored,
                              formula=formula, state=state, expected=expected, diff=_delta(expected, stored),
                              mapped_expected=mapped, distance_replay_expected=replay, digits=digits, rounding=mode, can_simulate=can_simulate))
        rows.extend(group)
        if "total" not in item:
            continue
        cell = item["total"]
        state, stored, formula = get(cell)
        included = [r for r in group[1:] if r["stored"] is not None and r["expected"] is not None]
        count = len(group) - 1 - len(included)
        # 공란 구간은 합산 대상에서 제외하여 기입분만 비교한다. 완전한 합계로 인정하지 않는다.
        expected = fsum(r["expected"] for r in included) if included else None
        if expected is not None and "total_digits" in item:
            expected = rounded(expected, item["total_digits"], mode)
        diff = _delta(expected, stored)
        if formula:
            skipped = _missing(formula, b["sheet"], [r["volume_cell"] for r in group[1:]])
            if skipped:
                issue("total_range", cell, "합계 직접 참조 누락 또는 간접 참조 확인 " + ", ".join(skipped[:12]))
        if count:
            issue("partial", cell, f"미확인 구간 {count}개 제외. 대조 가능한 기입분만 합산")
        if diff != 0 or state != "formula":
            issue("total", cell, f"합계 근거 확인. 검산 {expected}, 저장 {stored} ({state})")
        totals.append(dict(**base, cell=cell, stored=stored, formula=formula, expected=expected,
                           diff=diff, missing=count))


def read_ledger(path, project):
    rows, totals, issues, trace = [], [], [], []
    names = dict.fromkeys(b["sheet"] for b in project["blocks"] + project.get("checks", []))
    with ExitStack() as stack:
        books = []
        for cached in (False, True):
            try:
                wb = load_workbook(path, data_only=cached, read_only=True, keep_links=False)
            except (BadZipFile, KeyError, TypeError, IndexError, OSError) as exc:
                raise ValueError("XLSX 시트와 저장 상태를 확인하세요") from exc
            stack.callback(wb.close)
            books.append(wb)
        for name in names:
            if name not in books[0].sheetnames:
                raise ValueError(f"검수 시트를 찾을 수 없습니다. {name}")
            source, cache = (book[name] for book in books)
            if (source.max_column or 0) * (source.max_row or 0) > 3_000_000:
                raise ValueError("검수 시트가 너무 큽니다. 토공 표를 별도 사본으로 지정하세요")
            data = {}

            def issue(code, cell, detail):
                issues.append(dict(code=code, sheet=name, cell=cell, detail=detail))

            def get(cell):
                r, c = coordinate_to_tuple(cell)
                if r > 1048576 or c > 16384:
                    raise ValueError("셀 주소가 범위를 벗어났습니다")
                return data.get(cell, ("blank", None, None))

            for raw, saved in zip(source.rows, cache.rows, strict=True):
                for a, b in zip(raw, saved, strict=True):
                    if a.value is None:
                        continue
                    state, number, formula = data[a.coordinate] = _value(a, b)
                    if state in ("error", "external", "uncached"):
                        issue(state, a.coordinate, {"error": "셀 오류 또는 참조 오류",
                              "external": "외부 또는 구조화 참조 확인", "uncached": "수식 저장값 없음"}[state])
            for i, block in enumerate(project["blocks"]):
                if block["sheet"] == name:
                    _block(i, block, get, issue, rows, totals)
            for check in project.get("checks", []):
                if check["sheet"] != name:
                    continue
                for address in dict.fromkeys([check["cell"], *check.get("trace", [])]):
                    required = check.get("requires", []) if address == check["cell"] else []
                    state, amount, formula = get(address)
                    missed = _missing(formula, name, required)
                    if missed:
                        issue("reference", address, "지정한 직접 참조 누락 " + ", ".join(missed))
                    if amount is None and state not in ("error", "external", "uncached"):
                        issue("trace", address, f"추적 대상 저장값 확인 필요 ({state})")
                    trace.append(dict(sheet=name, cell=address, formula=formula, stored=amount,
                                      requires=required, missing=missed))
    if len({(r["sheet"], r["volume_cell"]) for r in rows}) != len(rows):
        raise ValueError("같은 구간 수량 셀을 여러 블록에 지정했습니다")
    return dict(rows=rows, totals=totals, issues=issues, trace=trace)
