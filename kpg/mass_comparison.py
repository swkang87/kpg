"""발행된 두 판의 같은 측선에서만 형상과 채택 수량을 대조한다."""
from designcore.road_materials import ITEMS
from .sheet_compare import Trace


def number(value, *, signed=False):
    if value is None:
        return "미확인"
    if value == 0:
        return "0"
    if abs(value) < 1e-6:
        return format(value, "+.4g" if signed else ".4g")
    return format(value, "+,.6f" if signed else ",.6f").rstrip("0").rstrip(".")


def pair(a, b):
    return number(b) if a == b else number(a)+" → "+number(b)


def delta(a, b):
    return "—" if a is None or b is None else number(b-a, signed=True)


def traces(station):
    old = station.get("previous")
    if not old:
        return ()
    result = []
    for role, name in (("design", "토공선"), ("ground", "원지반"), ("stripped", "철거 후 지반")):
        if role == "stripped" and not any(role in r for r in (old, station)):
            continue
        fallback = "ground" if role == "stripped" else role
        a, b = (r.get(role, r.get(fallback)) for r in (old, station))
        if a and b:
            a, b = tuple(map(tuple, a)), tuple(map(tuple, b))
            result.append(Trace(role, name, a, b, a != b))
    return tuple(result)


def _manual(ledger, key):
    if "manual_m2" not in ledger:
        return "미확인"
    value = ledger["manual_m2"].get(key)
    return "자동" if value is None else number(value)


def materials(station):
    """미확인과 자동, 명시적 수동 0을 구분한다."""
    old = station.get("previous", {})
    past, now = old.get("ledger", {}), station["ledger"]
    for key, label in ITEMS.items():
        def values(field):
            a = past.get(field, {}).get(key)
            b = now[field][key]
            return pair(a, b)
        manual = _manual(past, key), _manual(now, key)
        joint = old.get("cut_m3") is not None
        amount = values("volume_m3") if joint else "— → "+number(now["volume_m3"][key])
        yield (label, values("raw_m2"), values("auto_m2"),
               manual[0] if manual[0] == manual[1] else " → ".join(manual), values("area_m2"), amount)


def _deduction(row):
    d = row.get("ledger", {})
    if "deducted" not in d:
        return None
    return d["deducted"]["amount_m3"] if d["deducted"] else 0.


def quantities(station, previous):
    old = station.get("previous", {})
    joint = old.get("cut_m3") is not None and previous is not None
    for key, name in (("cut", "절토"), ("fill", "성토")):
        m2, m3 = key+"_m2", key+"_m3"
        if previous:
            yield "앞 단면 "+name+" ㎡", previous.get("previous", {}).get(m2) if joint else None, previous[m2]
        yield "이 단면 "+name+" ㎡", old.get(m2), station[m2]
        yield "앞 구간 "+name+" ㎥", old.get(m3) if joint else None, station[m3]
    yield "구간 공제 ㎥", _deduction(old) if joint else None, _deduction(station)
    yield "환산 누계 ㎥", old.get("cumulative_m3"), station["cumulative_m3"]


def findings(station, previous):
    """확인 가능한 사실만 표시한다. 원인 추론이나 재적산은 하지 않는다."""
    old = station.get("previous")
    if not old:
        return ["같은 측선의 당초 자료가 없습니다. 변경판만 확인하세요."]
    a, b = old.get("ledger"), station["ledger"]
    notes = []
    if not a:
        notes.append("당초 공종 상세 미확인")
    else:
        for key, name in ITEMS.items():
            if a["auto_m2"][key] != b["auto_m2"][key] and b["manual_m2"].get(key) is not None:
                notes.append(f'{name} 자동 {pair(a["auto_m2"][key], b["auto_m2"][key])}㎡'
                             f' · 수동 {number(b["manual_m2"][key])}㎡ 채택')
            if a["raw_m2"][key] != b["raw_m2"][key] and b["raw_m2"][key] != b["auto_m2"][key]:
                notes.append(f'{name} 산출 {number(b["raw_m2"][key])} → 반올림 {number(b["auto_m2"][key])}㎡')
    if not previous:
        notes.append("시점 · 앞 구간 없음")
    elif old["cut_m3"] is None:
        notes.append("앞 구간 불일치 · 구간 증감 제외")
    else:
        if not station["length_m"]:
            notes.append("직전~직후 0 m")
        prev = previous.get("previous", {})
        if any(k in prev and prev[k] != previous[k] for k in ("cut_m2", "fill_m2")):
            notes.append(f'앞 단면 {previous["sheet_label"]} 채택 면적 변경')
        if _deduction(old) is not None and _deduction(old) != _deduction(station):
            notes.append(f'공제 {pair(_deduction(old), _deduction(station))}㎥')
        if (station.get("delta_cumulative_m3") and a and a.get("volume_m3") == b["volume_m3"]
                and a["area_m2"] == b["area_m2"] and old["design"] == station["design"]):
            notes.append("도형·채택 면적·구간량 동일 · 환산 누계 차이")
    if old["design"] == station["design"]:
        notes.append("토공선 동일")
    return notes or ["토공선 변경"]


def structures(row):
    if "events" not in row:
        return "미확인"
    names = {"U":"U형", "L":"L형", "wall":"옹벽", "ditch":"측구", "curb":"경계석", "배수 구조물":"배수"}
    return ", ".join(side+" "+names[event] for key, side in (("left","좌"), ("right","우"))
                     for event in row["events"][key] if event in names) or "없음"


def style_rows(report, station):
    def settings(style):
        if not style:
            return {}
        return {"용지 · 가로 / 세로": f'{style["paper"]}   1/{style["scale_x"]}  /  1/{style["scale_y"]}',
                "문자 · 소수 자릿수": f'{style["text_mm"]} mm · {style["decimals"]}자리',
                "글꼴": style["font"],
                **{name: f'{style["layers"][role]["name"]} · {style["layers"][role]["lineweight"]/100:g} mm'
                   for role, name in (("design", "토공선"), ("ground", "원지반"),
                                      ("stripped", "철거 후"), ("text", "문자"), ("axis", "중심선"))}}
    a, b = (settings(report.get(key)) for key in ("previous_style", "section_style"))
    yield "적용 구조물", structures(station.get("previous", {})), structures(station)
    for key in b:
        yield key, a.get(key, "미확인"), b[key]
