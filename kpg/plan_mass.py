"""저장된 현황도 계획과 공종별 계산 사본을 단면별로 대조한다."""
from copy import deepcopy
from dataclasses import dataclass
from math import fsum, isclose
from pathlib import Path

from designcore.road_slopes import positive
from . import road_mass
from .design_document import Document
from .design_task import _publish, _verify_inputs
from .report import write_csv
from .road_mass_example import from_road

TOLERANCE = 1e-6
LAYERS = ("asphalt_m", "base_m", "subbase_m")


def _same(a, b):
    return a is not None and b is not None and isclose(a, b, rel_tol=0, abs_tol=TOLERANCE)


def compare(original, candidate):
    """총량이 우연히 같아도 단면별 형상·물량과 구간 귀속을 확인한다."""
    if not original["quantity_complete"]:
        raise ValueError("계획의 미산정 단면 또는 측선 사이 지형을 확인하세요")
    if len(original["sections"]) != len(candidate["sections"]):
        raise ValueError("계획과 공종별 단면 수가 다릅니다")
    checks = []
    for a, b in zip(original["sections"], candidate["sections"], strict=True):
        tag = f'{a["station_m"]:g} m {a["face"]}'
        for key in ("station_m", "axis_station_m", "face", "e_m", "n_m", "right_e", "right_n"):
            if a[key] != b[key]:
                raise ValueError(f"{tag} 측선 위치·방향 또는 전후 구분 불일치")
        for key in ("surface", "design", "stripped", "ground"):
            if len(a[key]) != len(b[key]) or any(
                    not _same(x, y) for u, v in zip(a[key], b[key]) for x, y in zip(u, v)):
                raise ValueError(f"{tag} 형상 불일치 · {key}")
        record = dict(station_m=a["station_m"], face=a["face"], left_m=a["left_width_m"],
                      right_m=a["right_width_m"], ground_m=a["ground_z_m"], profile_m=a["design_z_m"],
                      left_toe_m=b["design"][0][0], right_toe_m=b["design"][-1][0],
                      waste_m2=b["waste_m2"], waste_m3=b["waste_m3"])
        for key in ("cut_m2", "fill_m2", "cut_m3", "fill_m3"):
            x, y = a[key], b[key]
            if x is None and not checks and key.endswith("_m3"):
                x = 0.
            if not _same(x, y):
                raise ValueError(f"{tag} 계획과 공종별 수량 불일치 · {key}")
            record["plan_"+key], record["mass_"+key] = x, y
        checks.append(record)
    for key in ("cut_m3", "fill_m3"):
        if not _same(original[key], candidate["summaries"][0][key]):
            raise ValueError("계획과 공종별 노선 합계 불일치 · "+key)
    return checks


@dataclass
class Transfer:
    source: Path
    tracked: dict
    project: dict
    original: dict
    result: dict
    checks: list

    def save(self, output, layers=None):
        """층별 배분은 포장 합계를 유지한다. 두께 변경은 사본을 연 뒤 구간 편집에서 한다."""
        _verify_inputs(self.tracked)
        project = deepcopy(self.project)
        for name, values in (layers or {}).items():
            template = project["templates"][name]
            numbers = [positive(x, "포장 층 두께", zero=True) for x in values]
            if len(numbers) != 3 or not isclose(fsum(numbers), template["pavement"]["total_m"],
                                                 abs_tol=1e-10, rel_tol=0):
                raise ValueError(f"{name}의 세 층 두께 합계를 계획 포장 두께와 맞추세요")
            template["pavement"] = dict(zip(LAYERS, numbers))

        def build(folder):
            road_mass.snapshot(project, self.source.parent, folder/"input", self.tracked)
            checks = self.checks
            if layers:
                checks = compare(self.original, road_mass.compute(project, self.source.parent, self.tracked))
            write_csv(folder/"plan-mass.csv", list(checks[0]), checks)
            _verify_inputs(self.tracked)
        folder, _ = _publish(output, "plan-mass", build)
        return folder/"input/project.json"


def prepare(source, expected=None):
    doc = Document(source)
    if expected and doc.tracked[doc.source] != expected:
        raise ValueError("저장한 계획 입력이 변경됐습니다. 계획을 다시 저장하세요")
    data = doc.initial.project
    if doc.site or not all("edges" in t for t in data["templates"].values()):
        raise ValueError("현황도에서 종횡단과 사면 또는 고정 단부를 지정하고 저장하세요")
    project = from_road(data, doc.source, doc.tracked)
    result = road_mass.compute(project, doc.source.parent, doc.tracked)
    checks = compare(doc.baseline, result)
    _verify_inputs(doc.tracked)
    return Transfer(doc.source, doc.tracked, project, doc.baseline, result, checks)
