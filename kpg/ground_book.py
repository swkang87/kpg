"""구간 검산 엑셀과 원정밀도 JSON. 설계와 발행 도서에는 기록하지 않는다."""
from . import office_report
from .design_task import _publish
from .road_link import outside


def _render(book, data, sources, cancel):
    def table(title, names, rows, editable=()):
        return office_report.table(book, title, names, rows, editable=editable, cancel=cancel)

    items = data["sections"]
    totals = data["totals"]
    start, end = items[0]["label"], items[-1]["label"]
    history = sources.get("history")
    table("검토 요약", "항목|내용", [
        ("선택 범위", f"{start} ~ {end} / {len(items)}단면"),
        ("실측 공통점", data["count"]),
        ("실측 사용 이력", "지정한 관측 이력과 대조" if history else "이력 미연결 · 예비 검토"),
        ("과업 기준", "미검토 / 같은 시기와 표고 기준을 별도 확인"),
        ("삼각망 절토 (㎥)", totals["tin_cut_m3"]), ("현황 절토 (㎥)", totals["dxf_cut_m3"]),
        ("삼각망 성토 (㎥)", totals["tin_fill_m3"]), ("현황 성토 (㎥)", totals["dxf_fill_m3"]),
        ("구간 기준", "시작 행은 앞 구간을 제외. 미산정 구간이 있으면 해당 합계 공란"),
        ("폭 기준", "표고는 공통점, 토량은 각 지면에서 구한 설계 전폭"),
        ("오차 부호", "계산 - 실측. 단차는 우측 - 좌측"),
        ("도서", "검토용. 설계 수량과 도면에 자동 적용하지 않음")])
    table("측선별", "측선|동 E (m)|북 N (m)|공통 폭 (m)|망 결측 (m)|현황 결측 (m)|공통점|망 최대 절대차 (m)|현황 최대 절대차 (m)|확인할 항목",
          ([i["label"], i["e_m"], i["n_m"], i["common_m"], i["tin_gap_m"], i["dxf_gap_m"],
            i["count"], i["tin_max_m"], i["dxf_max_m"], i["note"]] for i in items))
    table("구간 토량", "시작|끝|길이 (m)|망 절토 (㎥)|현황 절토 (㎥)|망 성토 (㎥)|현황 성토 (㎥)|망 좌단 (m)|망 우단 (m)|현황 좌단 (m)|현황 우단 (m)|확인할 항목",
          ([a["label"], b["label"], b["length_m"], b["tin_cut_m3"], b["dxf_cut_m3"],
            b["tin_fill_m3"], b["dxf_fill_m3"], b["tin_start_m"], b["tin_end_m"],
            b["dxf_start_m"], b["dxf_end_m"], b["note"]] for a, b in zip(items, items[1:])))
    table("지표별", "지표|측선 위 점|공통점|망 결측 점|현황 결측 점|보류 점|망 중앙값 (m)|현황 중앙값 (m)|망 평균 절대오차 (m)|현황 평균 절대오차 (m)",
          ([r["surface"], r["total"], r["count"], r["tin_missing"], r["dxf_missing"], r["held"],
            r.get("tin_median_m"), r.get("dxf_median_m"), r.get("tin_mae_m"), r.get("dxf_mae_m")]
           for r in data["surfaces"]))
    table("실측 대조", "측선|점명|최초 관측 ID|지표|횡거리 (m)|실측고 (m)|망 (m)|현황 (m)|망 잔차 (m)|현황 잔차 (m)|단차 짝|실측 단차 (m)|망 단차 (m)|현황 단차 (m)|집계",
          ([i["label"], p["id"], p["observation_id"], p["surface"], p["offset_m"], p["survey_m"],
            p["tin_m"], p["dxf_m"], p["tin_error_m"], p["dxf_error_m"], p["step_id"],
            p.get("survey_step_m"), p.get("tin_step_m"), p.get("dxf_step_m"),
            p.get("hold") or ("공통" if p["common"] else "결측")] for i in items for p in i["samples"]))
    table("지반 근거", "측선|시작 횡거리 (m)|끝 횡거리 (m)|지반 근거",
          ([i["label"], a, b, kind] for i in items for a, b, kind in i["bands"]))
    table("제외점", "점명|용도|사유", [*sources.get("excluded", ()),
          *((name, "section", "선택 측선 밖") for name in data["outside"])])
    table("입력 기록", "항목|기록", [(k, v) for k, v in sources.items() if k != "excluded"])

    # 같은 지반의 결과를 직접 기입할 때만 차이를 표시한다. 0은 유효한 측량값이다.
    sheet = table("RP 동일 지반", "측선|확인 조건|공종|단위|KPG 삼각망|RP 입력|KPG - RP|차이 근거",
                  ([i["label"], None, title, unit, i["tin_"+key], None, None, None]
                   for i in items for key, title, unit in (("cut_m2", "절토", "㎡"), ("fill_m2", "성토", "㎡"),
                                                          ("cut_m3", "구간 절토", "㎥"), ("fill_m3", "구간 성토", "㎥"))),
                  editable=(1, 5, 7))
    office_report.choices(sheet, "B", ["동일 지반·계획·공제", "미확인", "조건 다름"])
    for n in range(2, sheet.max_row+1):
        cell = sheet.cell(n, 7, f'=IF(AND(B{n}="동일 지반·계획·공제",COUNT(E{n}:F{n})=2),E{n}-F{n},"")')
        cell.number_format = "0.000000"


def publish(parent, data, sources, *, protected=(), verify=None, cancel=None):
    outside(parent, *protected)

    def build(folder):
        if verify:
            verify()
        record = dict(format="KPG-ground-review/1", sources=sources, **data)
        office_report.export(folder, "ground_review", record,
                             lambda book: _render(book, data, sources, cancel), cancel)
        if verify:
            verify()
    return _publish(parent, "ground-review", build)[0]
