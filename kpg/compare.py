"""여러 점군(PIX4Dmatic, ODX A, ODX B 등)의 cross-sections 결과를 한 도면과 한 표로 모은다.

같은 중심선·측점·실측 자료로 점군마다 cross-sections를 실행한 뒤, 그 실행 폴더들을 이름을 붙여 넘긴다.
첫 번째로 넘긴 실행이 지반선 비교의 기준이다. 점군은 다시 읽지 않고 각 실행의 CSV만 읽는다.
"""
import csv
import io
from math import ceil, floor
import re

from .config import InputError, number, positive
from .report import write_csv
from .sections import Probe, Section, Sheet, draw_sections, interpolate, rms, simplify, split_runs

LABEL = re.compile(r"[A-Za-z0-9_]{1,16}")
COLORS = (3, 4, 30, 5, 200, 150)          # 초록, 하늘, 주황, 파랑, 보라, 청록 (실측 6 자홍, 글자 2 노랑과 겹치지 않게)
GEOMETRY = ("station_m", "center_easting_m", "center_northing_m", "azimuth_right_deg", "left_m", "right_m")
DIFF_FIELDS = ("station", "run", "reference", "bins", "mean_m", "std_m", "rmse_m", "p95_abs_m", "max_abs_m", "max_at_offset_m")
SUMMARY_FIELDS = ("run", "folder", "sections", "measured_points", "mean_dh_m", "std_dh_m", "rmse_dh_m", "max_abs_dh_m",
                  "steps", "rmse_step_diff_m", "max_abs_step_diff_m", "reference", "profile_bins", "profile_mean_m",
                  "profile_std_m", "profile_rmse_m", "profile_p95_abs_m", "profile_max_abs_m")


def parse_runs(values):
    runs = []
    for value in values or []:
        label, sep, folder = value.partition("=")
        if not sep or not LABEL.fullmatch(label) or not folder:
            raise InputError(f"--run은 이름=폴더 형식이고 이름은 영문·숫자·밑줄 16자 이내여야 합니다: {value!r}")
        if label.casefold() in {name.casefold() for name, _ in runs}:
            raise InputError(f"--run 이름이 겹칩니다: {label}")
        runs.append((label, folder))
    if len(runs) < 2:
        raise InputError("비교할 실행을 --run 이름=폴더 형식으로 두 개 이상 지정하세요")
    if len(runs) > len(COLORS):
        raise InputError(f"한 번에 비교할 수 있는 실행은 {len(COLORS)}개까지입니다")
    return runs


def rows_of(run, path):
    return list(csv.DictReader(io.StringIO(run.read(path), newline="")))


def as_float(value):
    return None if value in ("", None) else float(value)


def load(run, label, folder):
    """성공한 cross-sections 실행 폴더 하나를 읽는다."""
    needed = [folder / name for name in ("section_summary.csv", "section_profile.csv")]
    if not all(path.is_file() for path in needed):
        raise InputError(f"{label}: 성공한 cross-sections 실행 폴더가 아닙니다(section_profile.csv 없음): {folder}")
    summary = rows_of(run, needed[0])
    if not summary or not set(GEOMETRY) <= summary[0].keys():
        raise InputError(f"{label}: section_summary.csv에 횡단 위치 열이 없습니다. 지금 버전의 cross-sections로 다시 실행하세요")
    profile = {}
    for row in rows_of(run, needed[1]):
        profile.setdefault(row["station"], []).append((float(row["offset_m"]), float(row["elevation_m"]), int(row["points"])))
    measured = steps = None
    if (folder / "measured_compare.csv").is_file():
        measured = {row["point"]: row for row in rows_of(run, folder / "measured_compare.csv")}
        steps = {(row["station"], row["left_point"], row["right_point"]): row
                 for row in rows_of(run, folder / "measured_steps.csv")}
    return dict(label=label, folder=folder, summary=summary, profile=profile, measured=measured, steps=steps)


def stats(values):
    """차이 목록의 평균, 표준편차, RMSE, 95% 절대값, 최대 절대값."""
    if not values:
        return {}
    mean = sum(values) / len(values)
    ordered = sorted(abs(v) for v in values)
    return dict(mean=round(mean, 3), std=round(rms([v - mean for v in values]), 3), rmse=round(rms(values), 3),
                p95=round(ordered[min(len(ordered) - 1, ceil(0.95 * len(ordered)) - 1)], 3), max=round(ordered[-1], 3))


def compare_sections(cfg, run, stage, args):
    group = cfg.section("sections")
    max_gap = positive(group.get("max_gap_m", 0.5), "sections.max_gap_m")
    tolerance = float(number(group.get("simplify_m", 0.01), "sections.simplify_m"))
    loaded = [load(run, label, folder) for label, folder in args.run]
    first = loaded[0]
    reference = first["label"]

    # 모든 실행이 같은 위치의 같은 횡단이어야 비교가 된다.
    for other in loaded[1:]:
        if [r["station"] for r in other["summary"]] != [r["station"] for r in first["summary"]]:
            run.error("sections_differ", f"{other['label']}의 측점 목록이 {reference}와 다릅니다. 같은 중심선·간격으로 다시 실행하세요")
            continue
        for a, b in zip(first["summary"], other["summary"]):
            moved = [key for key in GEOMETRY if abs(float(a[key]) - float(b[key])) > 0.002]
            if moved:
                run.error("sections_differ", f"{other['label']}의 횡단 위치·폭이 {reference}와 다릅니다 ({', '.join(moved)})",
                          point=a["station"])
    with_measured = [d for d in loaded if d["measured"] is not None]
    for other in with_measured[1:]:
        base = with_measured[0]
        # 점명과 높이만 보면, 좌표가 다른 실측 파일(다른 날 측량, 다른 좌표계)을 같은 자료로 잘못 본다. 위치까지 맞춘다.
        same = other["measured"].keys() == base["measured"].keys() and all(
            other["measured"][name]["station"] == row["station"]
            and all(abs(float(other["measured"][name][key]) - float(row[key])) <= 0.002
                    for key in ("measured_h_m", "offset_m", "easting_m", "northing_m"))
            for name, row in base["measured"].items())
        if not same:
            run.error("measured_differ", f"{other['label']}와 {base['label']}의 실측 자료가 다릅니다. 같은 실측 파일로 다시 실행하세요")
    if run.errors:
        return
    for d in loaded:
        if d["measured"] is None and with_measured:
            run.warn("measured_missing", "이 실행에는 실측 대조가 없어 실측 비교에서 뺍니다", point=d["label"])

    grounds = [(f"KPG_GROUND_{d['label']}", color) for d, color in zip(loaded, COLORS)]
    lines = {d["label"]: {name: split_runs(profile, max_gap) for name, profile in d["profile"].items()} for d in loaded}
    measured = with_measured[0]["measured"] if with_measured else {}
    sheets, diff_rows, all_diffs = [], [], {d["label"]: [] for d in loaded[1:]}
    for row in first["summary"]:
        name = row["station"]
        present = [d for d in loaded if name in d["profile"]]
        for d in loaded:
            if d not in present:
                run.warn("profile_missing", f"{d['label']}에는 이 횡단의 지반선이 없습니다", point=name)
        if not present:
            continue
        own = sorted((Probe(point, 0.0, 0.0, float(m["measured_h_m"]), offset=float(m["offset_m"]))
                      for point, m in measured.items() if m["station"] == name), key=lambda p: p.offset)
        heights = [z for d in present for _, z, _ in d["profile"][name]] + [p.h for p in own]
        section = Section(name, float(row["station_m"]), (float(row["center_easting_m"]), float(row["center_northing_m"])),
                          (0.0, 1.0), float(row["left_m"]), float(row["right_m"]))
        center_from = lines[present[0]["label"]][name]
        sheets.append(Sheet(section, [(f"KPG_GROUND_{d['label']}", [simplify(r, tolerance) for r in lines[d["label"]][name]])
                                      for d in present],
                            float(floor(min(heights) - 1.0)), float(ceil(max(heights) + 0.5)), interpolate(center_from, 0.0),
                            None, own))
        # 지반선끼리의 높이 차(다른 실행 - 기준)를 같은 거리에서 구한다.
        if name not in first["profile"]:
            continue
        for d in loaded[1:]:
            pairs = [(o, z - base) for o, z, _ in d["profile"].get(name, ())
                     if (base := interpolate(lines[reference][name], o)) is not None]
            if not pairs:
                continue
            values = [v for _, v in pairs]
            all_diffs[d["label"]] += values
            worst = max(pairs, key=lambda item: abs(item[1]))
            found = stats(values)
            diff_rows.append(dict(station=name, run=d["label"], reference=reference, bins=len(values), mean_m=found["mean"],
                                  std_m=found["std"], rmse_m=found["rmse"], p95_abs_m=found["p95"], max_abs_m=found["max"],
                                  max_at_offset_m=round(worst[0], 3)))
    if not sheets:
        raise InputError("지반선이 있는 횡단이 없습니다")
    for label, values in all_diffs.items():
        found = stats(values)
        if found:
            diff_rows.append(dict(station="전체", run=label, reference=reference, bins=len(values), mean_m=found["mean"],
                                  std_m=found["std"], rmse_m=found["rmse"], p95_abs_m=found["p95"], max_abs_m=found["max"]))
    write_csv(stage / "profile_diff.csv", DIFF_FIELDS, diff_rows)
    draw_sections(sheets, group, stage / "sections_compare.dxf", False, grounds)

    # 실측 대조: 모든 실행에서 높이를 구한 실측점과 단차만으로 요약해 같은 조건으로 비교한다.
    labels = [d["label"] for d in with_measured]
    points = [name for name in measured if all(d["measured"][name]["dh_m"] != "" for d in with_measured)]
    if with_measured:
        write_csv(stage / "measured_by_run.csv",
                  ("point", "station", "offset_m", "measured_h_m", *(f"dh_{k}_m" for k in labels), *(f"basis_{k}" for k in labels)),
                  [dict(point=name, station=m["station"], offset_m=m["offset_m"], measured_h_m=m["measured_h_m"],
                        **{f"dh_{d['label']}_m": d["measured"][name]["dh_m"] for d in with_measured},
                        **{f"basis_{d['label']}": d["measured"][name]["basis"] for d in with_measured})
                   for name, m in measured.items()])
        keys = [key for key in with_measured[0]["steps"] if all(key in d["steps"] for d in with_measured)]
        write_csv(stage / "steps_by_run.csv",
                  ("station", "left_point", "right_point", "offset_m", "width_m", "measured_step_m",
                   *(f"cloud_step_{k}_m" for k in labels), *(f"diff_{k}_m" for k in labels)),
                  [dict(with_measured[0]["steps"][key],
                        **{f"cloud_step_{d['label']}_m": d["steps"][key]["cloud_step_m"] for d in with_measured},
                        **{f"diff_{d['label']}_m": d["steps"][key]["diff_m"] for d in with_measured}) for key in keys])
    summary = []
    for d in loaded:
        label = d["label"]
        row = dict(run=label, folder=str(d["folder"]), sections=len(d["profile"]))
        text = [f"{label}:"]
        if d in with_measured:
            found = stats([float(d["measured"][name]["dh_m"]) for name in points])
            row["measured_points"] = len(points)
            if found:
                row.update(mean_dh_m=found["mean"], std_dh_m=found["std"], rmse_dh_m=found["rmse"], max_abs_dh_m=found["max"])
                text.append(f"실측 {len(points)}점 높이 차 평균 {found['mean']:+.3f} m, 표준편차 {found['std']} m, "
                            f"RMSE {found['rmse']} m, 최대 {found['max']} m;")
            found = stats([float(d["steps"][key]["diff_m"]) for key in keys])
            row["steps"] = len(keys)
            if found:
                row.update(rmse_step_diff_m=found["rmse"], max_abs_step_diff_m=found["max"])
                text.append(f"단차 {len(keys)}곳 차이 RMSE {found['rmse']} m, 최대 {found['max']} m;")
        found = stats(all_diffs.get(label, []))
        if found:
            row.update(reference=reference, profile_bins=len(all_diffs[label]), profile_mean_m=found["mean"],
                       profile_std_m=found["std"], profile_rmse_m=found["rmse"], profile_p95_abs_m=found["p95"],
                       profile_max_abs_m=found["max"])
            text.append(f"{reference} 지반선과의 차 평균 {found['mean']:+.3f} m, RMSE {found['rmse']} m, 95% {found['p95']} m")
        elif label == reference:
            text.append("지반선 비교의 기준")
        summary.append(row)
        run.summary(" ".join(text))
    write_csv(stage / "compare_summary.csv", SUMMARY_FIELDS, summary)
    return f"횡단 비교 DXF·CSV ({', '.join(d['label'] for d in loaded)})"
