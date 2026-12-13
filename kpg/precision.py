"""동일한 독립 검사점과 실측 횡단을 기준으로 잔차와 토공량 차이를 산출한다."""
from itertools import groupby
from math import fsum, hypot, isclose, sqrt

from designcore.model import Point, Section
from designcore.quantity import calculate

from .config import number
from .design_road import _label
from .trial_points import _indexed, _table


POINT_FIELDS = ("name", "role", "e_m", "n_m", "z_m")
SECTION_FIELDS = ("name", "station_id", "station_m", "face", "offset_m", "e_m", "n_m",
                  "z_m", "design_m", "surface")


def _rows(path, fields):
    rows = []
    for r in _table(path, fields):
        for key in fields:
            if key.endswith("_m"):
                r[key] = float(number(r[key], key))
            else:
                _label(r[key], key)
        rows.append(r)
        if len(rows) > 50000:
            raise ValueError(f"한 표당 5만 점까지 비교합니다. {path.name}")
    if not rows:
        raise ValueError(f"비어 있는 정리표입니다. {path.name}")
    return rows


def points(path):
    rows = _rows(path, POINT_FIELDS)
    if any(r["role"] not in ("check", "gcp", "unused") for r in rows):
        raise ValueError("검사점 check, 조정에 쓴 점 gcp, 미사용 unused를 구분하세요")
    return _indexed(rows, "name")


def metrics(delta):
    if not delta:
        return dict(bias_m=None, rmse_m=None, max_abs_m=None)
    return dict(bias_m=fsum(delta)/len(delta), rmse_m=sqrt(fsum(x*x for x in delta)/len(delta)),
                max_abs_m=max(map(abs, delta)))


def checkpoints(survey, trials):
    """점이 빠진 처리판과 다른 처리판의 RMSE가 서로 다른 표본을 쓰지 않게 한다."""
    target = {key for key, point in survey.items() if point["role"] == "check"}
    if not target:
        raise ValueError("독립 검사점이 없습니다")
    common = target.intersection(*({key for key, p in rows.items() if p["role"] == "check"}
                                   for rows in trials.values()))
    stats, detail = [], []
    for label, rows in trials.items():
        errors = []
        for key in sorted(survey.keys() | rows.keys()):
            ref, obs = survey.get(key), rows.get(key)
            if not ref:
                reason = "원측량표에 없음"
            elif key not in target:
                reason = "독립 검사점 아님"
            elif not obs:
                reason = "처리판 누락"
            elif obs["role"] != "check":
                reason = "처리판에서 조정 또는 미사용"
            elif key not in common:
                reason = "다른 판에서 누락 또는 용도 다름"
            else:
                reason = ""
            de = dn = dz = dh = None
            if not reason:
                de, dn, dz = (obs[v]-ref[v] for v in ("e_m", "n_m", "z_m"))
                dh = hypot(de, dn)
                errors.append((de, dn, dh, dz))
            detail.append(dict(run=label, name=(ref or obs)["name"], survey=ref and ref["role"],
                               actual=obs and obs["role"], de_m=de, dn_m=dn, horizontal_m=dh, dz_m=dz, excluded=reason))
        e, n, h, z = [metrics([v[i] for v in errors]) for i in range(4)]
        stats.append(dict(run=label, independent=len(target), common=len(common), bias_e_m=e["bias_m"],
                          bias_n_m=n["bias_m"], horizontal_rmse_m=h["rmse_m"], horizontal_max_m=h["max_abs_m"],
                          bias_z_m=z["bias_m"], vertical_rmse_m=z["rmse_m"], vertical_max_m=z["max_abs_m"]))
    return stats, detail


def survey_sections(path):
    rows = _rows(path, SECTION_FIELDS)
    _indexed(rows, "name")
    for _, block in groupby(rows, lambda p: (p["station_id"], p["face"])):
        part = list(block)
        if (len(part) < 2 or len({p["station_m"] for p in part}) != 1
                or any(b["offset_m"] <= a["offset_m"] for a, b in zip(part, part[1:]))):
            raise ValueError("대조용 실측 측선은 단면마다 같은 누가거리와 서로 다른 횡거리를 왼쪽부터 입력하세요")
    return rows


def quantity(samples, elevations, *, gaps=False):
    sections = []
    for (station, face), block in groupby(zip(samples, elevations, strict=True),
                                         lambda pair: (pair[0]["station_id"], pair[0]["face"])):
        part = list(block)
        # 빈 지반 단면으로 전달하면 계산기가 해당 단면과 양쪽 구간만 미산정한다.
        ground = () if gaps and any(z is None for _, z in part) else tuple(
            Point(p["offset_m"], z) for p, z in part)
        design = tuple(Point(p["offset_m"], p["design_m"]) for p, _ in part)
        sections.append(Section("대조", station, part[0][0]["station_m"], face, station, ground, design))
    result = calculate(sections, "existing_only")
    if (not any(row.length_m for row in result.rows)
            or any(row.issue and row.section.ground for row in result.rows)
            or (not gaps and result.rows[-1].cumulative_cut_m3 is None)):
        raise ValueError("토공량 대조에 양의 거리와 공통 폭을 가진 횡단이 필요합니다")
    return result.rows


def terrain_result(record, samples, reference, label, method, step, elevations):
    """같은 단면의 같은 좌표만 비교한다. 표고 한 점이라도 없으면 전 구간 총량을 내지 않는다."""
    key = dict(run=label, method=method, cell_m=step)
    groups, stations = {}, {}
    limit = record.get("review_limit_m")
    for p, z in zip(samples, elevations, strict=True):
        dz = None if z is None else z-p["z_m"]
        groups.setdefault(p["surface"], []).append(dz)
        reason = "지면 결측" if z is None else ""
        if dz is not None and limit is not None and (abs(dz) >= limit or isclose(abs(dz), limit, rel_tol=1e-12)):
            reason = "높이차 기준 이상"
        profile = dict(**key, point=p["name"], station=p["station_id"], face=p["face"],
                       offset_m=p["offset_m"], surface=p["surface"], survey_m=p["z_m"],
                       terrain_m=z, dz_m=dz, design_m=p["design_m"], e_m=p["e_m"], n_m=p["n_m"], reason=reason)
        record["profiles"].append(profile)
        stations.setdefault((p["station_id"], p["face"]), []).append(profile)
        if reason and step is not None:
            record["candidates"].append(profile)
    errors = [v for group in groups.values() for v in group if v is not None]
    for name, group in groups.items():
        values = [v for v in group if v is not None]
        record["surfaces"].append(dict(**key, surface=name, valid=len(values), points=len(group), **metrics(values)))
    def delta(value, baseline):
        return None if value is None else value-baseline

    rows = quantity(samples, elevations, gaps=True) if step is not None else reference
    cut, fill = rows[-1].cumulative_cut_m3, rows[-1].cumulative_fill_m3
    dc = delta(cut, reference[-1].cumulative_cut_m3)
    df = delta(fill, reference[-1].cumulative_fill_m3)
    net = None if cut is None else cut-fill
    review = []
    for row, ref in zip(rows, reference, strict=True):
        sec = row.section
        interval = dict(**key, station=sec.station_id, face=sec.face, station_m=sec.station_m,
                        length_m=row.length_m, cut_m2=row.cut_m2, fill_m2=row.fill_m2,
                        delta_cut_m2=delta(row.cut_m2, ref.cut_m2), delta_fill_m2=delta(row.fill_m2, ref.fill_m2),
                        cut_m3=row.cut_m3, fill_m3=row.fill_m3, delta_cut_m3=delta(row.cut_m3, ref.cut_m3),
                        delta_fill_m3=delta(row.fill_m3, ref.fill_m3))
        record["sections"].append(interval)
        if step is None:
            continue
        part = stations[sec.station_id, sec.face]
        missing = [p for p in part if p["dz_m"] is None]
        valid = [p for p in part if p["dz_m"] is not None]
        peak = max(valid, key=lambda p: abs(p["dz_m"]), default=None)
        target = missing[0] if missing else peak
        status = ("단면 결측" if missing else
                  "앞 측점 결측" if row.length_m is not None and row.cut_m3 is None else
                  "높이차 확인" if target["reason"] else "")
        review.append(dict(**key, station=sec.station_id, face=sec.face, station_m=sec.station_m,
                           point=target["point"], offset_m=target["offset_m"], surface=target["surface"],
                           peak_m=abs(peak["dz_m"]) if peak else None, missing=len(missing),
                           candidates=sum(bool(p["reason"]) for p in part), delta_cut_m2=interval["delta_cut_m2"],
                           delta_fill_m2=interval["delta_fill_m2"], delta_cut_m3=interval["delta_cut_m3"],
                           delta_fill_m3=interval["delta_fill_m3"], status=status))
    # 정렬은 검토 목록에만 적용한다. 같은 높이차는 원래 측점·전후 순서를 유지한다.
    review.sort(key=lambda r: (not r["missing"], -r["missing"],
                               -(r["peak_m"] if r["peak_m"] is not None else -1)))
    record["ranking"].extend(review)
    record["terrain"].append(dict(**key, valid=len(errors), points=len(samples), **metrics(errors),
                                  cut_m3=cut, fill_m3=fill, net_m3=net, delta_cut_m3=dc, delta_fill_m3=df,
                                  status="결측 · 총량 보류" if cut is None else "대조값 · 기준 미검토"))
