"""공종별 계산판에서 도면을 만들 때 도형 적분량과 채택 수량의 근거를 분리한다."""
from types import SimpleNamespace

from designcore.revisions import fingerprint
from designcore.section_regions import areas

from . import road_mass
from .report import sha256

BASIS = "철거 반영 지반과 토공선의 도형 적분 · 공종별 채택량 및 관로 공제 별도"
_DETAILS = ("template", "raw_m2", "auto_m2", "manual_m2", "area_m2", "volume_m3", "note", "warnings",
            "length_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3", "waste_m2", "step_m2", "cumulative_m3",
            "deduction", "deducted")
_LOCAL = ("station_id", "station_m", "face", "axis_station_m", "e_m", "n_m", "right_e", "right_n",
          "ground_z_m", "design_z_m", "ground", "stripped", "design", "surface", "formation", "bottom",
          "rock_lines", "step_path", "template", "raw_m2", "area_m2", "manual_m2", "note", "warnings")


def revision(project, sections):
    return "M-" + fingerprint([project, [local_digest(r) for r in sections]])[:12]


def local_digest(row):
    return fingerprint({k: row[k] for k in _LOCAL})


def prepare(source, project):
    tracked = {source: sha256(source)}
    line, result = road_mass._compute(project, source.parent, tracked)
    rows = result["sections"]
    geometry = []
    for row in rows:
        surface = row["surface"]
        details = {k: row[k] for k in _DETAILS}
        details["manual_m2"] = {k: v for k, v in row["manual_m2"].items() if v is not None}
        row.update(left_width_m=-surface[0][0], right_width_m=surface[-1][0],
                   work_items=dict(removal_m2=row["waste_m2"]), ledger=details)
        drawn = dict(row, length_m=row["length_m"] if geometry else None)
        for role, rock in zip(("ripping", "blasting"), row["rock_lines"]):
            drawn[role] = rock
        # 암선이 먼저 끝난 쪽은 계산한 바깥 구간만 복제해 표시한다. 가상 암선은 연장하지 않는다.
        for side, sign in (("left", -1), ("right", 1)):
            if "암선 끝 확인" in row["events"][side]:
                width = row[side+"_width_m"]
                drawn["review_"+side] = [p for p in row["design"] if sign*p[0] >= width]
        cut, fill = areas(row["stripped"], row["design"], allow_vertical_chain=True)
        for kind, area in (("cut", cut), ("fill", fill)):
            key = kind+"_m2"
            drawn[key] = details["geometry_"+key] = area
            drawn[kind+"_m3"] = (geometry[-1][key]+area)*row["length_m"]/2 if geometry else None
        geometry.append(drawn)
    total, = result["summaries"]
    result.update(rows=geometry, input=project, cut_m3=total["cut_m3"], fill_m3=total["fill_m3"],
                  basis=BASIS)
    saved = road_mass.portable_input(project, source.parent, tracked)
    return SimpleNamespace(site=False, tracked=tracked), project, result, revision(saved, rows), line
