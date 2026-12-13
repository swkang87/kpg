"""정밀도 대조표와 실습용 계단·측구 횡단."""
from .design_task import _publish, _save
from .office_report import table
from .precision import POINT_FIELDS, SECTION_FIELDS
from .report import write_csv


def render(book, record, cancel):
    specs = [
        ("statistics", "검사점 비교", "처리판|독립점 수|공통점 수|동 평균차 (m)|북 평균차 (m)|수평 RMSE (m)|수평 최대 (m)|표고 평균차 (m)|표고 RMSE (m)|표고 최대 절댓값 (m)"),
        ("terrain", "지형과 토공량", "처리판|지면 자료|격자 (m)|유효점|전체 점|표고 평균차 (m)|표고 RMSE (m)|최대 절댓값 (m)|절토 (㎥)|성토 (㎥)|순토량(환산계수 미적용) (㎥)|절토 차 (㎥)|성토 차 (㎥)|상태"),
        ("surfaces", "지표별 오차", "처리판|지면 자료|격자 (m)|지표|유효점|전체 점|표고 평균차 (m)|표고 RMSE (m)|최대 절댓값 (m)"),
        ("densities", "점 밀도", "처리판|지면 분류|공통 범위 (㎡)|점 수|지면점 수|점 수/㎡|지면점 수/㎡"),
        ("checkpoints", "점별 잔차", "처리판|점명|원측량 용도|처리 용도|동 차 (m)|북 차 (m)|수평거리 (m)|표고 차 (m)|제외 사유"),
        ("profiles", "횡단 높이", "처리판|지면 자료|격자 (m)|점명|측점|전후|횡거리 (m)|지표|실측고 (m)|지면고 (m)|높이 차 (m)|토공고 (m)"),
        ("sections", "단면과 구간", "처리판|지면 자료|격자 (m)|측점|전후|누가거리 (m)|구간 길이 (m)|절토 (㎡)|성토 (㎡)|절토 차 (㎡)|성토 차 (㎡)|구간 절토 (㎥)|구간 성토 (㎥)"),
        ("inputs", "입력 근거", "상대 경로|SHA-256"),
    ]
    table(book, "대조 조건", "구분|내용", [
        ("확인 상태", "실무 허용값 미검토 · 비교용 수치입니다."),
        *(("보류", msg) for msg in record["holds"]),
        ("좌표계", f"EPSG {record['epsg']} · {record['datum']} · 단위 m"),
        ("차이", "처리값에서 실측값을 뺀 부호입니다. 검사점과 실측 횡단을 따로 평가합니다."),
        ("검사점", "모든 판에서 공통인 독립점만 집계합니다. 조정에 쓴 점과 누락은 점별 잔차를 보세요."),
        ("밀도 범위", str(record["bounds_m"] or "해당 없음")+" · 서·남 포함, 동·북 제외"),
        ("지면", "점군은 지면 분류점의 셀 평균, DTM은 원본 셀값입니다. 빈 칸을 보간하지 않습니다."),
        ("토량", "동일한 입력 측점과 토공고, 양단면평균법. 전환점 삽입·철거 공제·환산은 적용하지 않습니다."),
        ("비교 제한", "횡단 결측은 해당 판의 총량을 보류합니다. 유효점이 다른 결과는 순위를 매기지 마세요."),
    ])
    for key, title, headings in specs:
        if record[key]:
            table(book, title, headings, (r.values() for r in record[key]), cancel=cancel)


def example(folder):
    import numpy as np
    from .office_benchmark import write_las

    folder.mkdir(exist_ok=True)
    x0, y0 = 200000, 600000

    def ground(y):
        return 30 + np.where(y >= 4, .2, -.2) + .2*(y == 5.875) - .4*(y == 2.125)

    config = dict(format="KPG-precision/1", epsg=5187, datum="합성 정표고",
                  checkpoints="survey.csv", sections="sections.csv", resolutions_m=[.25, .5, 1.],
                  bounds_m=[x0, y0, x0+12, y0+8], runs=[])
    points = [dict(name=f"P{i}", role="check" if i else "gcp",
                   e_m=x0+1.5+i*2, n_m=y0+1+i, z_m=30.+i*.1) for i in range(4)]
    write_csv(folder/"survey.csv", POINT_FIELDS, points)
    rows = []
    for station in (0, 5, 10):
        for j in range(25):
            offset = -3.125+j*.25
            y = 4-offset
            surface = {5.875: "경계석", 2.125: "측구"}.get(y, "포장" if y >= 4 else "나지")
            rows.append(dict(name=f"S{station}-{j}", station_id=f"S{station}", station_m=station,
                             face="single", offset_m=offset, e_m=x0+.125+station, n_m=y0+y,
                             z_m=round(float(ground(y)), 3), design_m=30, surface=surface))
    write_csv(folder/"sections.csv", SECTION_FIELDS, rows)
    x, y = np.indices((48, 32)).reshape((2, -1))*.25+.125
    for tag, shift in (("A", 0), ("B", 1)):
        adjusted = [dict(p, e_m=p["e_m"]+.03*shift, n_m=p["n_m"]-.04*shift,
                         z_m=p["z_m"]+.1*shift) for p in points]
        write_csv(folder/f"{tag}.csv", POINT_FIELDS, adjusted)
        write_las(folder/f"{tag}.las", x+x0, y+y0, ground(y)+.1*shift)
        config["runs"].append(dict(name="합성 "+tag, epsg=5187, datum=config["datum"],
                                   points=f"{tag}.csv", cloud=f"{tag}.las", ground_class=2))
    _save(folder/"compare.json", config)
    return folder/"compare.json"


def demo(output, cancel=None, progress=None):
    from .precision_inputs import evaluate

    def build(folder):
        if progress:
            progress("합성 지면과 검사점 두 판을 준비합니다")
        return evaluate(example(folder/"inputs"), folder, cancel, progress)
    return _publish(output, "precision-demo", build)
