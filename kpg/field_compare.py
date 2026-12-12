"""현장 결과 두 벌을 읽는다. 변경에서 기준을 빼며, 비교 범위가 다른 차이는 비운다."""
from concurrent.futures import CancelledError
import csv
from hashlib import sha256
import json
from math import hypot, isclose, isfinite, sqrt
from pathlib import Path
import re

import numpy as np
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pyproj import CRS
from pyproj.exceptions import CRSError
import rasterio
from rasterio.errors import RasterioError

from .cad_preview import _korean_font
from .config import InputError, number
from .earthwork_report import _sheet, _text
from .report import write_csv


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError


def _assert(ok, message):
    if not ok:
        raise InputError(message)


def _num(value):
    return float(number(value, "비교표 수치"))


def _pair(a, b, reason=""):
    _assert(all(v is None or type(v) in (int, float) and isfinite(v) for v in (a, b)), "비교 수치를 확인하세요")
    delta = None
    if a is None or b is None:
        reason = reason or "미산정"
    elif not reason:
        _assert(isfinite(b-a), "비교 수치 범위를 확인하세요")
        delta = b - a
    return dict(source=a, reference=b, delta=delta, reason=reason)


def _stamp(path):
    st = path.lstat()
    return st.st_size, st.st_mtime_ns, st.st_ino, st.st_ctime_ns


class _Comparison:
    def __init__(self, folders, cancel):
        from .evidence import verify_result
        from .field_tasks import TASKS

        _assert(folders[0].resolve() != folders[1].resolve(), "서로 다른 결과 폴더 두 개를 선택하세요")
        self.folders = folders
        self.cancel = cancel
        tracked = {"task.json", "dsm.tif", "dtm.tif", "difference.tif", "quality_points.csv",
                   "height_review.csv", "measured_compare.csv"}
        self.stamps = {p: _stamp(p) for folder in folders for p in folder.iterdir() if p.name in tracked}
        self.tasks = [verify_result(p, cancel=cancel) for p in folders]
        self.command = self.tasks[0]["command"]
        _assert(self.command in JOBS and self.command == self.tasks[1]["command"],
                "지형, 품질보고서, 토공량, 종횡단 중 같은 작업의 결과 두 개가 필요합니다")
        self.a, self.b = (t["summary"] for t in self.tasks)
        self.metrics, self.conditions, self.details, self.warnings = [], [], [], []
        self.common = self.missing = 0
        self.synthetic = self.command == "quality-report" and any(s["synthetic"] for s in (self.a, self.b))
        self.meta = [dict(key="결과 폴더", source=folders[0].name, reference=folders[1].name)]
        for key in ("utc", "version", "record_sha256"):
            self.meta.append(dict(key=key, source=self.tasks[0].get(key), reference=self.tasks[1].get(key)))
        if any("artifacts" not in t for t in self.tasks):
            self.warn("이전 결과에는 생성 당시 산출물 해시가 없습니다")
        for task, directory in zip(self.tasks, folders):
            if "artifacts" in task:
                for path in self.stamps:
                    if path.parent == directory and path.name != "task.json":
                        _assert(path.name in task["artifacts"], f"등록되지 않은 비교 입력입니다. {path.name}")
        for key, option in TASKS[self.command].options.items():
            for task in self.tasks:
                value = option.validate(task["options"][key])
                if self.command != "cad-sheets":
                    _assert(value == task["summary"][key], "실행 조건과 결과가 다릅니다")
            self.condition(key, option.label, *(t["options"][key] for t in self.tasks))
        for key in sorted(set.union(*(set(t["inputs"]) for t in self.tasks))):
            self.condition("sha256." + key, key + " 입력 SHA-256",
                           *(t["inputs"].get(key, {}).get("sha256") for t in self.tasks))
        if self.command != "quality-report":
            self.condition("crs", "수평 좌표계", self.a["crs"], self.b["crs"])
            x, y = (CRS(s["crs"]) for s in (self.a, self.b))
            _assert(x.is_projected and x.equals(y, ignore_axis_order=True)
                    and all(axis.unit_conversion_factor == 1 for axis in x.axis_info),
                    "미터 단위가 아니거나 수평 좌표계가 다릅니다")

    def warn(self, reason):
        if reason and reason not in self.warnings:
            self.warnings.append(reason)
        return reason

    def condition(self, key, label, a, b):
        def scalar(value):
            if isinstance(value, (dict, list)):
                return json.dumps(value, ensure_ascii=False, sort_keys=True)
            return value
        a, b = scalar(a), scalar(b)
        self.conditions.append(dict(key=key, label=label, source=a, reference=b, changed="변경" if a != b else ""))

    def metric(self, key, label, unit, reason="", *, groups=None):
        x, y = groups or (self.a, self.b)
        self.metrics.append(dict(key=key, label=label, unit=unit, **_pair(x[key], y[key], reason)))

    def detail(self, name, role, label, a, b, reason):
        self.details.append(dict(point=name, role=role, label=label, **_pair(a, b, reason)))


def _file(path):
    _assert(path.is_file() and not path.is_symlink(), f"결과 원본 파일이 필요합니다. {path.name}")
    return path


def _grid(folder, s, name, cancel):
    """칸 수만 같은 서로 다른 범위를 구분하도록 일정한 순서로 유효 마스크를 대조한다."""
    earth = name == "difference"
    digest = sha256()
    valid = 0
    cut = fill = 0.
    path = _file(folder / (name + ".tif"))
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR", GDAL_PAM_ENABLED="NO", GTIFF_REPORT_COMPD_CS=True), \
            rasterio.open(path, driver="GTiff") as grid:
        t = grid.transform
        _assert(grid.count == 1 and grid.units == ("m",) and grid.scales == (1.,) and grid.offsets == (0.,)
                and (grid.width, grid.height) == (s["width"], s["height"])
                and grid.crs and CRS(grid.crs).equals(CRS(s["crs"]), ignore_axis_order=True)
                and t.b == t.d == 0 and t.a > 0 and t.e < 0, f"{name}의 좌표계 또는 크기가 기록과 다릅니다")
        if earth:
            _assert(grid.tags().get("sign") == "source - reference"
                    and (t.c, t.f, t.a, -t.e) == (s["west"], s["north"], s["dx"], s["dy"])
                    and grid.tags().get("vertical_datum") == s["datum"], "토공량의 표고 기준 또는 격자 위치가 다릅니다")
        else:
            _assert(t.a == -t.e == s["resolution"], "지형 격자 간격이 기록과 다릅니다")
        for r in range(0, grid.height, 512):
            for c in range(0, grid.width, 512):
                _check(cancel)
                values = grid.read(1, window=((r, min(r+512, grid.height)), (c, min(c+512, grid.width))),
                                   masked=True, out_dtype="float64").filled(np.nan)
                keep = np.isfinite(values)
                digest.update(np.packbits(keep))
                valid += int(keep.sum())
                if earth:
                    z = values[keep]
                    cut += float(z[z > 0].sum())
                    fill -= float(z[z < 0].sum())
        count = s["valid_cells" if earth else name+"_cells"]
        missing = s["missing_cells" if earth else name+"_nodata_cells"]
        _assert(valid == count and count + missing == grid.width * grid.height, "유효·결측 칸 수가 기록과 다릅니다")
        if earth:
            area = -t.a * t.e
            for key, value in (("cut", cut*area), ("fill", fill*area), ("net", (cut-fill)*area),
                               ("covered_area", valid*area)):
                _assert(isclose(s[key], value, abs_tol=1e-6), "차이도와 토공량 집계가 다릅니다")
        else:
            _assert(count == s[name+"_observed_cells"] + s[name+"_filled_cells"] and
                    isclose(s[name+"_area_m2"], count*t.a**2), "지형 격자 집계가 다릅니다")
        return (t.c, t.f, t.a, -t.e, grid.width, grid.height), digest.digest()


def _grids(c):
    earth = c.command == "earthwork"
    grids = {}
    for name in (("difference",) if earth else ("dtm", "dsm")):
        grids[name] = [_grid(p, s, name, c.cancel) for p, s in zip(c.folders, (c.a, c.b))]
    main = next(iter(grids.values()))
    for i, key in enumerate(("서쪽 경계 E", "북쪽 경계 N", "동서 간격", "남북 간격", "열 수", "행 수")):
        c.condition(f"grid.{i}", key, main[0][0][i], main[1][0][i])
    reason = "" if main[0][0] == main[1][0] else c.warn("격자 위치·간격 또는 범위가 달라 수치를 분리했습니다")
    if not earth:
        for i in range(2):
            _assert(grids["dsm"][i][0] == grids["dtm"][i][0], "DSM과 DTM의 격자가 다릅니다")
        for key, label, unit in (
                ("dtm_observed_cells", "지면 관측", "칸"), ("dtm_filled_cells", "지면 보간", "칸"),
                ("dtm_nodata_cells", "지면 결측", "칸"), ("dtm_area_m2", "지면 유효 면적", "m²"),
                ("dsm_observed_cells", "표면 관측", "칸"), ("dsm_filled_cells", "표면 보간", "칸"),
                ("dsm_nodata_cells", "표면 결측", "칸"), ("dsm_area_m2", "표면 유효 면적", "m²"),
                ("ground_points", "지면 점", "점"), ("points", "원본 점", "점"), ("slope_cells", "경사 유효", "칸"),
                ("contours", "등고선", "개"), ("tin_faces", "삼각형", "개"), ("tin_area_m2", "삼각망 면적", "m²")):
            c.metric(key, label, unit, reason)
        if not reason and any(x != y for x, y in grids.values()):
            c.warn("결측 위치가 다릅니다. 칸 수와 면적의 변화만 확인하세요")
        return
    _assert(c.a["datum"] == c.b["datum"] and c.a["datum"], "토공량의 표고 기준이 다릅니다")
    for key, label, unit in (("covered_area", "유효 면적", "m²"), ("missing_cells", "결측", "칸"),
                             ("source_missing", "기존 결측", "칸"), ("reference_missing", "계획 결측", "칸"),
                             ("comparable_area", "단면 비교 면적", "m²")):
        c.metric(key, label, unit, reason)
    if not reason and main[0][1] != main[1][1]:
        reason = c.warn("결측 위치가 달라 물량 차이를 계산하지 않았습니다")
    section = reason
    if not section and any(c.a[k] != c.b[k] for k in ("axis", "spacing", "comparable_area")):
        section = c.warn("진행 축·간격 또는 비교 면적이 달라 단면 물량을 분리했습니다")
    for prefix, method in (("", "전체 격자"), ("section_", "평균 단면"), ("comparable_", "단면 범위 격자")):
        for key, title in (("cut", "절토"), ("fill", "성토"), ("net", "순량")):
            c.metric(prefix + key, method + " " + title, "m³", section if prefix else reason)


def _rows(folder, name, cancel):
    result = {}
    with _file(folder / (name + ".csv")).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, strict=True)
        fields = reader.fieldnames or []
        _assert("point" in fields and len(set(fields)) == len(fields), f"{name} 표 머리글 오류")
        for row in reader:
            _check(cancel)
            key = row["point"]
            _assert(None not in row and None not in row.values() and key.strip() == key and key.isprintable()
                    and key and key not in result, f"{name} 열 수 또는 중복·빈 점명을 확인하세요")
            result[key] = row
    return result


def _rmse(values, expected):
    if not values:
        _assert(expected is None, "미산정 점의 RMSE가 있습니다")
    else:
        _assert(isclose(hypot(*values)/sqrt(len(values)), expected, abs_tol=1e-10), "점별 오차와 RMSE가 다릅니다")


def _quality_points(folder, s, cancel):
    points = _rows(folder, "quality_points", cancel)
    for name, p in points.items():
        role = "checkpoint" if name.casefold().startswith("chk-") else "gcp"
        _assert(role == p["role"], f"점 역할이 다릅니다. {name}")
        for key in ("error_e_m", "error_n_m", "error_h_m", "horizontal_m"):
            p[key] = _num(p[key]) if p[key] else None
        if p["horizontal_m"] is not None:
            _assert(p["error_h_m"] is not None and p["horizontal_m"] >= 0 and
                    abs(hypot(p["error_e_m"], p["error_n_m"]) - p["horizontal_m"]) <= .00014,
                    f"수평 오차를 확인하세요. {name}")
        else:
            _assert(role == "gcp" and all(p[k] is None for k in ("error_e_m", "error_n_m", "error_h_m")),
                    f"점 오차가 누락되었습니다. {name}")
    for role, key in (("checkpoint", "check"), ("gcp", "gcp")):
        rows = [p for p in points.values() if p["role"] == role]
        measured = [p for p in rows if p["horizontal_m"] is not None]
        _assert((len(rows), len(measured)) == (s[key]["points"], s[key]["with_error"]), "역할별 점 수가 다릅니다")
        _rmse([p["horizontal_m"] for p in measured], s[key]["rmse_horizontal_m"])
        _rmse([p["error_h_m"] for p in measured], s[key]["rmse_h_m"])
        if measured:
            for axis in "enh":
                _assert(isclose(sum(p[f"error_{axis}_m"] for p in measured) / len(measured),
                                s[key][f"mean_{axis}_m"], abs_tol=1e-10), "점 오차 평균이 다릅니다")
    return points


def _quality(c):
    a, b = c.a, c.b
    _assert(a["synthetic"] == b["synthetic"], "합성 예제를 다른 자료와 비교할 수 없습니다")
    for key in ("test", "odx_version", "paired", "project_checked"):
        c.condition(key, key, a[key], b[key])
    files = a["files"], b["files"]
    for key in ("gcp_list.txt", "geo.txt", "odx_report.json"):
        c.condition(key, key + " SHA-256", *(f.get(key) for f in files))
    left, right = (_quality_points(p, s, c.cancel) for p, s in zip(c.folders, (a, b)))
    # 좌표·역할·마킹을 담은 GCP 파일 또는 동일 원본 보고서의 재검수임이 확인되는 경우만 뺀다.
    key = "gcp_list.txt" if all("gcp_list.txt" in f for f in files) else "odx_report.json"
    same = files[0].get(key) == files[1].get(key) and re.fullmatch("[a-f0-9]{64}", files[0].get(key, ""))
    reason = "" if same else c.warn("같은 측량 좌표와 마킹인지 확인할 수 없어 오차를 분리했습니다")
    if set(left) != set(right):
        reason = c.warn("점 목록이 달라 오차를 분리했습니다")
    for name in sorted(left.keys() | right.keys()):
        _check(c.cancel)
        x, y = left.get(name, {}), right.get(name, {})
        if (x or y)["role"] != "checkpoint":
            continue
        why = "기준에 없음" if not x else "변경에 없음" if not y else reason
        for key, label in (("horizontal_m", "수평"), ("error_h_m", "높이"),
                           ("error_e_m", "동"), ("error_n_m", "북")):
            c.detail(name, "검사점", label, x.get(key), y.get(key), why)
        c.common += int(not why)
        c.missing += int(not x or not y)
    for key, label in (("points", "검사점 수"), ("rmse_horizontal_m", "검사점 수평 RMSE"),
                       ("rmse_h_m", "검사점 높이 RMSE"), ("mean_h_m", "검사점 높이 평균")):
        c.metric(key, label, "점" if key == "points" else "m", reason, groups=(a["check"], b["check"]))
    threshold = "" if c.tasks[0]["options"] == c.tasks[1]["options"] else "허용값 다름"
    if not a["check"]["points"] or not b["check"]["points"]:
        threshold = c.warn("검사점이 없는 결과에서는 정확도를 평가할 수 없습니다")
    exceeded = [dict(exceeded=s["exceeded"] if (s["horizontal"] or s["vertical"]) and s["check"]["points"] else None)
                for s in (a, b)]
    c.metric("exceeded", "초과 검사점", "점", reason or threshold, groups=exceeded)
    if files[0].get("geo.txt") != files[1].get("geo.txt") or a["alignment"]["usable"] != b["alignment"]["usable"]:
        reason = c.warn("사진 위치 입력 또는 사용 수가 달라 사진·관측 수를 분리했습니다")
    for key, label in (("usable", "사용 사진"), ("aligned", "정렬 사진"), ("missing", "정렬 누락")):
        c.metric(key, label, "장", reason, groups=(a["alignment"], b["alignment"]))
    for key, label in (("marks", "입력 마킹"), ("flagged_marks", "검토 마킹"), ("candidates", "검토 후보")):
        c.metric(key, label, "개", reason)


def _measured(folder, s, cancel):
    if not s["measured"]:
        _assert(s["compared"] == s["missing"] == 0 and s["rmse_m"] is None, "실측점 집계가 다릅니다")
        _assert(not (folder / "height_review.csv").exists() and not (folder / "measured_compare.csv").exists(),
                "실측점 수가 결과와 다릅니다")
        return {}
    rows = _rows(folder, "height_review", cancel)
    positions = _rows(folder, "measured_compare", cancel)
    _assert(len(rows) == s["measured"] and rows.keys() == positions.keys(), "실측점 이름과 개수가 다릅니다")
    values = []
    for name, p in rows.items():
        xy = positions[name]
        h = _num(p["measured_h_m"])
        p["position"] = (_num(xy["easting_m"]), _num(xy["northing_m"]), h)
        _assert(round(h, 3) == _num(xy["measured_h_m"]) and p["station"] == xy["station"],
                f"실측 표고 또는 측점이 다릅니다. {name}")
        if p["dh_m"]:
            v = _num(p["dh_m"])
            _assert(isclose(_num(p["cloud_h_m"]) - h, v, abs_tol=1e-10)
                    and round(v, 3) == _num(xy["dh_m"]), f"실측 편차가 다릅니다. {name}")
            values.append(v)
            p["dh_m"] = v
        else:
            _assert(not xy["dh_m"] and not p["cloud_h_m"], f"실측 결측이 다릅니다. {name}")
            p["dh_m"] = None
    _assert(len(values) == s["compared"] and len(rows)-len(values) == s["missing"], "실측 유효점 수가 다릅니다")
    _rmse(values, s["rmse_m"])
    return rows


def _cad(c):
    for key in ("sections", "drawing"):
        for item in sorted(c.a[key].keys() | c.b[key].keys()):
            c.condition(key+"."+item, item, c.a[key].get(item), c.b[key].get(item))
    vertical = [s["vertical_reference"] for s in (c.a, c.b)]
    c.condition("vertical_reference", "표고 기준", *vertical)
    left, right = (_measured(p, s, c.cancel) for p, s in zip(c.folders, (c.a, c.b)))
    reason = ""
    if (not all(vertical) or vertical[0] != vertical[1]
            or vertical[0].strip().casefold() in ("", "미지정", "미확인", "없음", "unknown", "none", "n/a", "-")):
        reason = c.warn("표고 기준이 다르거나 미지정이어서 편차를 분리했습니다")
    for name in sorted(left.keys() | right.keys()):
        _check(c.cancel)
        x, y = left.get(name, {}), right.get(name, {})
        why = ""
        if not x or not y:
            why = "기준에 없음" if not x else "변경에 없음"
        elif x["position"] != y["position"]:
            why = "실측 좌표 또는 높이 다름"
        elif x["dh_m"] is None or y["dh_m"] is None:
            why = "실측 편차 미산정"
        c.detail(name, "실측점", "높이 편차", x.get("dh_m"), y.get("dh_m"), why or reason)
        c.common += int(not (why or reason))
        c.missing += int(bool(why))
    if c.missing:
        reason = c.warn("실측점·좌표 또는 결측이 달라 전체 편차를 분리했습니다")
    for key, label in (("measured", "전체 실측점"), ("compared", "유효 실측점"), ("missing", "미산정 실측점"),
                       ("stations", "측점"), ("drawn", "작도한 횡단"), ("warnings", "경고")):
        c.metric(key, label, "개")
    c.metric("rmse_m", "실측 편차 RMSE", "m", reason)
    changed = c.tasks[0]["options"]["tolerance"] != c.tasks[1]["options"]["tolerance"]
    c.metric("exceeded", "초과 실측점", "점", reason or ("검토 기준 다름" if changed else ""))


JOBS = {"terrain": _grids, "earthwork": _grids, "quality-report": _quality, "cad-sheets": _cad}



def _preview(c, path, stats):
    from .field_tasks import TASKS
    face = _korean_font()
    _assert(face, "결과 비교 미리보기에 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")
    image = Image.new("RGB", (1200, 1130), "white")
    draw = ImageDraw.Draw(image)
    fonts = {size: ImageFont.truetype(face[0], size, index=face[1]) for size in (22, 25, 34)}
    ink, teal, rust = "#16364c", "#007769", "#a63b1e"

    def text(x, y, value, *, size=25, color=ink, right=False, width=1050):
        if type(value) is float:
            value = f"{value:,.4f}"
        elif type(value) is int:
            value = f"{value:,}"
        display = str(value) if value is not None else "—"
        font = fonts[size]
        if font.getlength(display) > width:
            display = display[:60]
            while font.getlength(display + "…") > width:
                display = display[:-1]
            display += "…"
        draw.text((x, y), display, font=font, fill=color, anchor="rm" if right else "lm")

    draw.rectangle((0, 0, 1200, 14), fill=teal)
    text(57, 76, "KPG    /    현장 결과 비교", size=22, color=teal)
    text(1140, 76, "합성 실습용" if c.synthetic else stats["assessment"], size=22, color=rust, right=True)
    text(57, 135, TASKS[c.command].title, size=34)
    text(57, 194, f"변경 - 기준    /    조건 변경 {stats['conditions_changed']}건    /    빈 차이는 비교 제외 또는 미산정", size=22)
    draw.rectangle((56, 241, 1144, 304), fill=ink)
    for x, label in zip((78, 636, 876, 1120), ("항목", "기준", "변경", "차이")):
        text(x, 271, label, color="white", size=22, right=x > 78)
    for i, m in enumerate(c.metrics[:10]):
        y = 337 + i*61
        if i % 2 == 0:
            draw.rectangle((56, y-29, 1144, y+30), fill="#eaf3f4")
        text(78, y, f"{m['label']} ({m['unit']})", size=22, width=332)
        for x, key in zip((636, 876, 1120), ("source", "reference", "delta")):
            text(x, y, m[key], right=True, width=213, color=teal if key == "delta" else ink)
    notes = c.warnings[::-1][:2] or ["전체 항목과 입력 조건은 compare.xlsx에서 확인하세요."]
    for i, note in enumerate(notes):
        text(57, 962+40*i, note, size=22, color=rust if c.warnings else ink)
    text(57, 1072, "표시값은 소수 넷째 자리로 반올림했습니다. 결과 차이만으로 현장 정확도를 판정할 수 없습니다.", size=22)
    image.save(path)


def _save(c, folder):
    from .field_tasks import TASKS
    changes = sum(bool(r["changed"]) for r in c.conditions)
    status = f"조건 변경 {changes}건"
    if c.details:
        status += f" · 대조 가능 {c.common}점"
    if c.warnings:
        status += f" · 확인 사항 {len(c.warnings)}건"
    stats = dict(command=c.command, metrics=len(c.metrics), common_points=c.common, missing_points=c.missing,
                 conditions_changed=changes,
                 warnings=c.warnings, preview="compare.png", synthetic=c.synthetic,
                 assessment=("합성 실습용 · " if c.synthetic else "") + status)
    guide = [dict(key="작업", source=TASKS[c.command].title, reference="합성 실습용" if c.synthetic else ""),
             dict(key="차이 방향", source="변경 - 기준", reference="빈 차이는 미산정 또는 비교 제외"),
             *c.meta, *[dict(key="확인 사항", source=r, reference="") for r in c.warnings]]
    tables = [
        ("요약", "compare", c.metrics, ("항목 ID", "항목", "단위", "기준", "변경", "차이 (변경 - 기준)", "비교 제외 사유"),
         (27, 26, 11, 22, 22, 23, 65)),
        ("조건", "compare_conditions", c.conditions, ("조건 ID", "항목", "기준", "변경", "변경 여부"), (32, 30, 70, 70, 15)),
        ("검토 안내", "compare_notes", guide, ("구분", "기준 · 내용", "변경 · 비고"), (21, 78, 65))]
    if c.details:
        tables.append(("점별 대조", "compare_points", c.details,
                       ("점명", "구분", "항목 (m)", "기준", "변경", "차이 (변경 - 기준)", "비교 제외 사유"),
                       (27, 15, 20, 22, 22, 23, 65)))
    _check(c.cancel)
    _preview(c, folder / "compare.png", stats)
    for _, filename, rows, _, _ in tables:
        _assert(len(rows) < 1_048_576, "비교표가 Excel 행 수 한도를 넘습니다")
        for r in rows:
            _check(c.cancel)
            for key, value in r.items():
                _assert(value is None or type(value) in (int, float, bool) or
                        (isinstance(value, str) and len(value) < 32767 and value.isprintable()), "표 항목을 확인하세요")
                r[key] = _text(value)
        write_csv(folder / (filename + ".csv"), tuple(rows[0]), rows)
    book = Workbook(write_only=True)
    for title, _, rows, labels, widths in tables:
        sheet = _sheet(book, title, labels, widths, len(rows))
        for row in rows:
            if c.cancel is not None and c.cancel.is_set():
                break
            sheet.append(list(row.values()))
    book.save(folder / "compare.xlsx")
    _check(c.cancel)
    return stats


def build(source: Path, folder: Path, *, reference: Path, cancel=None) -> dict:
    _check(cancel)
    _assert(folder.is_dir() and not folder.is_symlink() and not any(folder.iterdir()), "새 빈 결과 폴더가 필요합니다")
    try:
        c = _Comparison((source, reference), cancel)
        JOBS[c.command](c)
        summary = _save(c, folder)
        _assert(all(_stamp(p) == previous for p, previous in c.stamps.items()), "비교 도중 결과가 변경되었습니다")
        return summary
    except InputError:
        raise
    except (KeyError, TypeError, ValueError, OSError, AttributeError, ArithmeticError, csv.Error, RasterioError,
            CRSError) as exc:
        raise InputError(f"두 결과 폴더의 실행 기록과 산출물을 확인하세요. {exc}") from exc
