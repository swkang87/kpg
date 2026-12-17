"""공종별 계산판의 채택값을 RP5에서 관찰한 순서로 내보낸다."""
import csv
from math import isfinite
from pathlib import Path

from .design_task import _publish, _save
from .report import sha256, write_csv
from .road_link import outside
from .road_plot import caption

# 화면 열 순서와 실제물량 번호는 다르다. RP의 세부 발파 공법에 KPG 발파암 합계를 배분하지 않는다.
ITEMS = (
    (1, "토사절토"), (2, "리핑암"), (201, "암파쇄굴착공법"), (202, "정밀진동제어발파"),
    (53, "암석절취(착암기)"), (203, "진동제어(소규모)"), (204, "진동제어(중규모)"),
    (205, "일반발파"), (206, "대규모발파"), (6, "노상"), (7, "노체"), (8, "비다짐성토"),
    (15, "벌개제근"), (9, "답표토(절토)"), (10, "답표토(노상)"), (11, "답표토(노체)"),
    (12, "답외표토(절토)"), (13, "답외표토(노상)"), (14, "답외표토(노체)"),
    (17, "노반준비공 도로"), (18, "노반준비공 절토"), (19, "거적(성토)"), (20, "거적(절토)"),
    (54, "녹지대떼"), (21, "면고르기(리핑)"), (22, "면고르기(발파)"), (55, "암절개면(리핑)"),
    (56, "암절개면(발파)"), (25, "층따기 노상"), (26, "층따기 노체"), (27, "측구터파기(토사)"),
    (28, "측구터파기(리핑)"), (29, "측구터파기(발파)"), (16, "되메우기"), (30, "측구 뚝쌓기"),
    (43, "침하토"), (44, "SAND MAT"), (57, "과재쌓기"),
)
MAPPED = {1: "soil", 2: "ripping", 6: "subgrade", 7: "embankment"}
FIELDS = ("측점(STA.)", *(f"{i}.{name}" for i, (_, name) in enumerate(ITEMS, 1)))


def quantity_rows(rows):
    result = [["실제물량 번호", *(str(code) for code, _ in ITEMS)]]
    seen = set()
    for row in rows:
        name = caption(row)
        if name in seen:
            raise ValueError("중복 표기된 측점의 거리와 직전·직후를 확인하세요.")
        seen.add(name)
        values = [name]
        for code, _ in ITEMS:
            if code not in MAPPED:
                values.append("")
                continue
            area = row["area_m2"].get(MAPPED[code])
            if area is None or not isfinite(area) or area < 0:
                raise ValueError(f"{name}의 {MAPPED[code]} 채택 면적을 확인하세요.")
            values.append(f"{area:.6f}")
        result.append(values)
    if not seen:
        raise ValueError("출력할 측점이 없습니다.")
    return result


def publish(view, parent, filename):
    from .road_mass import reopen
    from .road_publication import stem
    if not view.ready():
        raise ValueError("조정 중인 값이 있습니다.")
    parent = Path(parent)
    outside(parent, view.saved_folder)
    name = stem(filename[:-4] if filename.lower().endswith(".csv") else filename)+".csv"
    view.verify_source()
    rows = quantity_rows(view.record["sections"])

    def build(folder):
        actual = reopen(view.saved_folder)
        if rows != quantity_rows(actual["sections"]):
            raise ValueError("저장판과 화면의 채택 면적이 다릅니다.")
        output = folder/name
        write_csv(output, FIELDS, (dict(zip(FIELDS, r, strict=True)) for r in rows))
        with output.open(encoding="utf-8-sig", newline="") as stream:
            if list(csv.reader(stream)) != [list(FIELDS), *rows]:
                raise ValueError("공종별 CSV의 열 또는 채택값이 다릅니다.")
        _save(folder/"quantity.json", dict(revision=view.saved_report["revision"],
              source_sha256=view.saved_digest, file=name, sha256=sha256(output),
              rows=len(rows)-1, mapped=list(MAPPED), unit="㎡", blank="미대응",
              scope="저장판 전 구간 채택 면적 · 대조용 · RP 재입력 미검증"))
        view.verify_source()
        return name
    return _publish(parent, "road-quantity", build)
