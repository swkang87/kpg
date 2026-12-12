"""관로 검산표. 수량은 계산 모듈에서만 만들고 이곳에서는 표시만 한다."""
from .design_workbook import _FACE
from .reconcile_workbook import write_review_sheets

_METHOD = {"section": "단면 점유", "length": "실연장"}
_KIND = {"pipe": "관체", "foundation": "기초", "sand": "모래", "structure": "구조물",
         "manhole": "맨홀", "other": "기타"}
_MATERIAL = {"soil": "토사", "ripping": "리핑암", "blasting": "발파암"}
_OVERLAP = {"included": "절토에 포함", "partial": "일부 중첩", "separate": "별도", "unknown": "미확인"}


def _summary(r):
    yield "전체 대조", "공제 전", "㎥", r["gross_m3"], "같은 산정 범위에서 두 방식을 대조합니다."
    yield "전체 대조", "원표 저장량", "㎥", r["ledger_m3"], "원표 수량은 검산 대상입니다."
    for key, label in _METHOD.items():
        yield label, "공제량", "㎥", r[key+"_deduction_m3"], None
        yield label, "되메우기", "㎥", r[key+"_net_m3"], None
        yield label, "원표 대비 증감", "㎥", r[key+"_diff_m3"], "공제 후 수량에서 원표 저장량을 뺀 값입니다."
    yield "전체 대조", "선택 방식", None, _METHOD.get(r["method"], "미선정"), r["evidence"]
    yield "전체 대조", "선택 후 되메우기", "㎥", r["net_m3"], "방식과 근거가 확인되지 않으면 비워 둡니다."
    yield "전체 대조", "선택 후 증감", "㎥", r["diff_m3"], r["note"]
    if r["error_bound_m3"] is not None:
        yield "검산", "원 근사 오차 상한", "㎥", r["error_bound_m3"], f'{r["error_bound_m3"]:.6g} ㎥ (단면 방식)'
    if r["balance"]:
        yield "토공 정산", "환산 및 중첩", None, r["balance"]["status"], "발생토와 중첩, 재료별 수급 시트를 함께 확인하세요."
    for key, label in (("issues", "보류"), ("warnings", "확인")):
        for message in r[key]:
            yield "검토 사항", label, None, None, message
    yield "입력 기록", "KPG 버전", None, r["version"], None
    yield "입력 기록", "설정 SHA-256", None, None, r["project_sha256"]
    if r["ledger"]:
        yield "입력 기록", "원표 SHA-256", None, None, r["ledger"]["source_sha256"]
        yield "입력 기록", "검수 결과 SHA-256", None, None, r["ledger"]["report_sha256"]


def _length(r):
    for s in r["pipes"]:
        yield (s["id"], "관체", s["outer_diameter_m"], s["actual_length_m"], s["excluded_length_m"],
               s["effective_length_m"], s["deduction_m3"], s.get("source"))
    for s in r["extras"]:
        yield (s["id"], _KIND.get(s["kind"], s["kind"]), None, None, None, None,
               s["deduction_m3"], s.get("source"))


def _balance(b):
    items = [(_MATERIAL[m["material_class"]], m) for m in b["materials"]] + [("합계", b["totals"])]
    yield ("발생토와 중첩", "철거 폐기물을 제외한 자연상태 체적입니다. 발생량은 본체 절토와 터파기를 더하고 중첩량을 뺀 값입니다.",
           ["재료", "포함 관계", "절토 (㎥)", "터파기 (㎥)", "중첩 (㎥)", "발생량 (㎥)", "재사용 가능 (㎥)", "검토 상태"], 1,
           ((name, _OVERLAP.get(m.get("overlap")), m["cut_m3"], m["excavation_m3"], m["overlap_m3"],
             m["generated_bank_m3"], m["reusable_bank_m3"], m.get("status", b["status"])) for name, m in items))
    yield ("재료별 수급", "다짐 체적을 C로 나눠 자연상태로 환산하고, 자연상태 체적에 L을 곱해 느슨한 체적으로 환산합니다. 재료 간 상계는 하지 않습니다.",
           ["재료", "다짐계수 C", "팽창계수 L", "되메우기 다짐 (㎥)", "기타 성토 다짐 (㎥)", "필요 자연 (㎥)", "재사용 자연 (㎥)",
            "잉여 자연 (㎥)", "반입 자연 (㎥)", "잉여 느슨한 (㎥)", "반입 느슨한 (㎥)"], 1,
           ((name, m.get("C"), m.get("L"), m["backfill_m3"], m["other_fill_m3"], m["required_bank_m3"],
             m["reuse_bank_m3"], m["surplus_bank_m3"], m["import_bank_m3"], m["surplus_loose_m3"],
             m["import_loose_m3"]) for name, m in items))


def _tables(r):
    yield ("검산 요약", "두 공제 방식은 대안입니다. 합산하지 마세요. 빈칸은 미산정 또는 미적용이며 숫자 0과 다릅니다.",
           ["구분", ("검산 항목", 23), ("단위", 10), ("값", 22), ("근거와 검토 사항", 76)], 2, _summary(r))
    if r["ledger"]:
        yield ("원표 근거", "시점으로 들어오는 구간은 제외합니다. 저장 수식은 문자로 보존하며 계산하지 않습니다.",
               ["측점 (m)", "구분", ("시트", 25), "원표 행", "거리 셀", "원표 거리 (m)", "체적 셀",
                "저장량 (㎥)", "저장 상태", ("원표 수식", 55), ("거리 수식", 38)], 2,
               ((s["station_m"], _FACE[s["face"]], s.get("sheet"), s["row"], s.get("distance_cell"),
                 s["distance_m"], s.get("volume_cell"), s["stored"], s.get("state"), s.get("formula"), s.get("distance_formula"))
                for s in r["ledger"]["rows"]))
    if r["sections"]:
        yield ("단면 검산", "체적은 직전 행부터 이 행까지의 양단면 평균량입니다. 증감은 단면 공제 후 수량과 원표 저장량의 차이입니다.",
               ["측점 (m)", "구분", "간격 (m)", "공제 전 (㎡)", "공제 (㎡)", "공제 후 (㎡)", "중복 제외 (㎡)",
                "공제 전 (㎥)", "공제 (㎥)", "공제 후 (㎥)", "원표 대비 증감 (㎥)", ("단면 근거", 46)], 2,
               ((s["station_m"], _FACE[s["face"]], s["distance_m"], s["gross_m2"], s["deduction_m2"], s["net_m2"],
                 s["overlap_m2"], s["gross_m3"], s["deduction_m3"], s["net_m3"], s.get("ledger_delta_m3"), s["source"])
                for s in r["sections"]))
        yield ("점유 명세", "경계 내 면적은 대상별 값입니다. 겹침을 제외한 실제 공제량은 단면 검산에서 확인하세요.",
               ["측점 (m)", "구분", ("식별자", 27), "종류", "외경 (m)", "전체 (㎡)", "경계 내 (㎡)"], 2,
               ((s["station_m"], _FACE[s["face"]], o["id"], _KIND.get(o["kind"], o["kind"]),
                 o.get("outer_diameter_m"), o["area_m2"], o["inside_m2"]) for s in r["sections"] for o in s["objects"]))
    if r["pipes"] or r["extras"]:
        yield ("실연장 공제", "관 체적은 외경 기준입니다. 별도 공제량은 관체와 서로 겹치지 않는 순체적인지 확인하세요.",
               [("식별자", 27), "종류", "외경 (m)", "실연장 (m)", "제외 길이 (m)", "유효 길이 (m)", "공제 (㎥)",
                ("산정 근거", 52)], 2, _length(r))
    if r["balance"]:
        yield from _balance(r["balance"])


def write(path, result):
    state = "검토 필요" if result["status"] == "review" else "계산"
    write_review_sheets(path, f"{result['alignment_id']}    /    관로 공제    /    {state}", _tables(result))
