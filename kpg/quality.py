"""검증된 odx-report에서 관측 대응과 독립 검사점을 검토한다. 마킹을 수정하지 않는다."""
from collections import Counter, defaultdict
import csv
from math import fsum, hypot, isfinite, sqrt
from pathlib import Path
import re
from statistics import median

from .config import InputError, positive
from .odx_report import MARK_FIELDS, PIXEL_TOLERANCE, POINT_FIELDS
from .quality_inputs import (AXES, ERRORS, Inputs, check, external_errors, parse_rows, project_evidence,
                             report)
from .report import write_csv


def _mean(values):
    return fsum(values) / len(values)


def _statistics(rows):
    measured = [r for r in rows if r["error_e_m"] is not None]
    result = dict(points=len(rows), with_error=len(measured))
    for key, field in zip(("e", "n", "h", "horizontal", "3d"), ERRORS):
        values = [r[field] for r in measured]
        value = hypot(*values) / sqrt(len(values)) if values else None
        if value is not None and not isfinite(value):
            raise InputError("오차 통계를 계산할 수 없습니다. 입력 단위와 범위를 확인하세요")
        result[f"rmse_{key}_m"] = value
        if field in AXES:
            result[f"mean_{key}_m"] = _mean(values) if values else None
    result["max_horizontal_m"] = max((r["horizontal_m"] for r in measured), default=None)
    result["max_abs_h_m"] = max((abs(r["error_h_m"]) for r in measured), default=None)
    return result


def _audit_summary(source, recalculated, marks):
    for key, value in recalculated.items():
        saved = source.get(key)
        if saved is None and value is None:
            continue
        if (value is None or type(saved) not in (int, float) or not isfinite(value)
                or abs(value - saved) > .00005001):
            raise InputError(f"점 오차표와 odx-report 집계가 다릅니다. {key}")
    if len(marks) != source.get("marks", 0):
        raise InputError("마킹 잔차표와 odx-report 관측 수가 다릅니다")
    recalculated["marks"] = len(marks)
    for axis in "xy":
        key = f"mean_residual_{axis}_px"
        mean = _mean([m[f"residual_{axis}_px"] for m in marks]) if marks else None
        if marks and abs(mean - source[key]) > .00050001:
            raise InputError("마킹 잔차표와 odx-report 평균이 다릅니다")
        recalculated[key] = mean


def _assessment(p, limits):
    return [axis for axis, error in (("수평", p["horizontal_m"]), ("높이", abs(p["error_h_m"])))
            if limits[axis] is not None and error > limits[axis]]


def _reference(points, errors, limits):
    rows = []
    for p in points:
        if p["role"] != "checkpoint":
            continue
        v = errors[p["point"]]
        row = dict(point=p["point"], **dict(zip(AXES, v)), horizontal_m=hypot(*v[:2]), error_3d_m=hypot(*v))
        for key, x in zip(AXES, v):
            row["odx_" + key] = p[key]
            row["delta_" + key] = x - p[key]
        row.update(odx_horizontal_m=p["horizontal_m"], delta_horizontal_m=row["horizontal_m"] - p["horizontal_m"],
                   delta_abs_h_m=abs(v[2]) - abs(p["error_h_m"]),
                   exceeded=" / ".join(_assessment(row, limits)))
        rows.append(row)
    return rows


def _mark_review(points, marks, evidence, cancel):
    """모든 관측을 보존한다. 검토 후보를 통계에서 자동으로 제외하지 않는다."""
    by_name = {p["point"]: p for p in points}
    matched = {(m["point"], m["image"]): m for m in marks}
    lengths = [hypot(m["residual_x_px"], m["residual_y_px"]) for m in marks]
    center = median(lengths) if lengths else 0.
    mad = median(abs(v - center) for v in lengths) if lengths else 0.
    fence = max(1., center + 3 * 1.4826 * mad) if len(lengths) >= 5 else None
    if evidence:
        for name, images in evidence["imported"].items():
            for image, xy in images.items():
                m = matched.setdefault((name, image), dict(point=name, image=image, role=by_name[name]["role"]))
                m.update(input_px=xy[0], input_py=xy[1])
        if any("input_px" not in m for m in marks):
            raise InputError("점·사진 대응이 gcp_list.txt에 없는 재투영 관측이 있습니다")
    pixels = Counter((m["image"], m.get("input_px", m.get("marked_px")),
                      m.get("input_py", m.get("marked_py"))) for m in matched.values())
    per_point, per_photo = defaultdict(list), defaultdict(list)
    for (name, image), m in matched.items():
        check(cancel)
        issues = []
        x, y = m.get("input_px", m.get("marked_px")), m.get("input_py", m.get("marked_py"))
        if pixels[image, x, y] > 1:
            issues.append("같은 픽셀에 여러 점명")
        if "marked_px" in m:
            v = hypot(m["residual_x_px"], m["residual_y_px"])
            m["residual_px"] = v
            if hypot(m["marked_px"] - x, m["marked_py"] - y) > PIXEL_TOLERANCE:
                issues.append("입력과 통계의 마킹 좌표 차이")
            if v >= 2:
                issues.append("재투영 잔차 2 px 이상")
            elif fence is not None and v > fence:
                issues.append("관측 분포 대비 큰 잔차")
        else:
            issues.append("재투영 통계에 없음")
        m["review"] = " / ".join(issues)
        per_point[name].append(m)
        per_photo[image].append(m)
    return list(matched.values()), per_point, per_photo, fence


def _summarize_marks(rows):
    usable = [r for r in rows if "residual_px" in r]
    lengths = [r["residual_px"] for r in usable]
    return dict(residuals=len(usable), max_px=max(lengths, default=None),
                rms_px=hypot(*lengths)/sqrt(len(lengths)) if usable else None,
                flagged=sum(bool(r["review"]) for r in rows),
                mean_dx_px=_mean([r["residual_x_px"] for r in usable]) if usable else None,
                mean_dy_px=_mean([r["residual_y_px"] for r in usable]) if usable else None)


def _point_review(points, per_point, limits):
    for p in points:
        rows = per_point[p["point"]]
        p.update(_summarize_marks(rows))
        avg = p["mean_residual_px"]
        actual = [r["residual_px"] for r in rows if "residual_px" in r]
        if bool(actual) != (avg is not None) or (actual and abs(_mean(actual) - avg) > .00500001):
            raise InputError(f"마킹 잔차와 점별 평균이 다릅니다. {p['point']}")
        issues = []
        if p["error_e_m"] is None:
            issues.append("점 오차 미산출")
        if (p["used_marks"] or 0) < 3:
            issues.append("사용 관측 3개 미만")
        if p["used_marks"] != p["total_marks"]:
            issues.append("관측 일부 미사용")
        if p["total_marks"] != p["imported_marks"] or p["residuals"] != p["imported_marks"]:
            issues.append("입력·통계·잔차 관측 수 차이")
        p["exceeded"] = ""
        if p["role"] == "checkpoint":
            p["exceeded"] = " / ".join(_assessment(p, limits))
            if p["exceeded"]:
                issues.append(p["exceeded"] + " 오차 초과")
        p["review"] = " / ".join(issues)


def _photo_review(per_photo, evidence, alignment):
    names = evidence["names"] if evidence else set(per_photo)
    aligned = evidence["aligned"] if evidence else None
    rows = []
    for image in sorted(names):
        marks = per_photo[image]
        row = dict(image=image, observations=len(marks),
                   gcp=sum(r["role"] == "gcp" for r in marks),
                   check=sum(r["role"] == "checkpoint" for r in marks),
                   **_summarize_marks(marks))
        issues = []
        detail = ""
        stage = "개별 미확인"
        if aligned is not None:
            stage = "정렬" if image in aligned else "누락"
            if image not in aligned:
                issues.append("재구성 목록에서 누락")
                pattern = re.compile(r"(?<![\w.-])" + re.escape(image) + r"(?![\w.-])")
                log = [m for m in evidence["messages"] if pattern.search(m)]
                detail = " / ".join(log[:3]) or "원인 미기록"
        if row["residuals"] >= 3 and hypot(row["mean_dx_px"], row["mean_dy_px"]) >= .5:
            issues.append("평균 잔차 벡터 0.5 px 이상")
        row.update(alignment=stage, evidence=detail, review=" / ".join(issues))
        rows.append(row)
    alignment.update(missing_images=[r["image"] for r in rows if r["alignment"] == "누락"],
                     evidence=evidence["evidence"] if evidence else "ODX 프로젝트 미지정")
    return rows


def _candidates(points, marks, photos, diagnostics, summary):
    rows = []
    for category, items in (("점", points), ("마킹", marks), ("사진", photos)):
        for item in items:
            if item["review"]:
                rows.append(dict(category=category, point=item.get("point", ""), image=item.get("image", ""),
                                 reason=item["review"], evidence=item.get("evidence", "")))
    for warning in diagnostics:
        rows.append(dict(category="ODX 경고", point=warning["point"], image=warning["image"],
                         reason=warning["code"], evidence=warning["message"]))
    for key, role in (("check", "검사점"), ("gcp", "기준점")):
        group = summary[key]
        x, y = group["mean_residual_x_px"], group["mean_residual_y_px"]
        if group["marks"] >= 3 and hypot(x, y) >= .5:
            rows.append(dict(category="잔차 방향", point="", image="",
                             reason=f"{role} 평균 잔차 벡터 0.5 px 이상",
                             evidence=f"x {x:.3f} px / y {y:.3f} px. 마킹 원점을 확인하세요"))
    return rows


def _table(folder, name, rows, fields, synthetic, cancel):
    def safe():
        for row in rows:
            check(cancel)
            # 파일명·점명·로그가 Excel에서 수식으로 해석되는 것을 막는다.
            result = {k: "'" + v if isinstance(v, str) and v.lstrip().startswith(("=", "+", "-", "@")) else v
                      for k, v in row.items()}
            result["sample"] = "합성 실습용" if synthetic else ""
            yield result
    write_csv(folder / f"quality_{name}.csv", (*fields, "sample"), safe())


def build(source: Path, folder: Path, *, project: Path | None = None, reference: Path | None = None,
          horizontal=None, vertical=None, cancel=None) -> dict:
    """호출자가 준비한 새 빈 폴더에만 작성한다. 허용값은 독립 검사점별 m 단위이다."""
    check(cancel)
    if not folder.is_dir() or folder.is_symlink() or any(folder.iterdir()):
        raise InputError("품질보고서를 저장할 새 빈 폴더가 필요합니다")
    limits = {"수평": None if horizontal is None else positive(horizontal, "수평 허용 오차(m)"),
              "높이": None if vertical is None else positive(vertical, "높이 허용 오차(m)")}
    inputs = Inputs(cancel)
    try:
        data, points, marks, warnings = report(inputs, source)
        evidence = project_evidence(inputs, project, data, points, marks) if project else None
        parse_rows(data, points, marks)
        recon = data["results"]["reconstruction"]
        usable = data["log"]["usable_images"]
        initial, aligned = recon["initial_shots_count"], recon["reconstructed_shots_count"]
        alignment = dict(usable=usable, initial=initial, aligned=aligned, missing=usable - aligned,
                         before_reconstruction=usable - initial, lost_in_reconstruction=initial - aligned)
        options = data["log"]["options"]
        summary = dict(test=data["test"], odx_version=data["log"]["version"], paired=bool(data["log"].get("pair")),
                       synthetic=str(options.get("name")).startswith("KPG_SYNTHETIC_DEMO_"),
                       alignment=alignment, horizontal=limits["수평"], vertical=limits["높이"],
                       project_checked=bool(project), files=inputs.hashes, pdf="quality.pdf", preview="quality.png")
        for role, key in (("gcp", "gcp"), ("checkpoint", "check")):
            stats = _statistics([p for p in points if p["role"] == role])
            _audit_summary(data["results"][key], stats, [m for m in marks if m["role"] == role])
            summary[key] = stats
        marks, by_point, by_image, fence = _mark_review(points, marks, evidence, cancel)
        _point_review(points, by_point, limits)
        photos = _photo_review(by_image, evidence, alignment)
        candidates = _candidates(points, marks, photos, warnings, summary)
        exceeded = sum(bool(p["exceeded"]) for p in points)
        status = ("검사점 없음" if not summary["check"]["points"] else
                  "허용 오차 미지정" if not any(limits.values()) else
                  f"초과 {exceeded}점" if exceeded else
                  "지정 항목 이내" if not all(limits.values()) else "두 항목 이내")
        summary.update(status=status, exceeded=exceeded, candidates=len(candidates),
                       mark_fence_px=fence, marks=sum(p["imported_marks"] for p in points),
                       residuals=sum(p["residuals"] for p in points),
                       flagged_marks=sum(bool(m["review"]) for m in marks))
        comparison = []
        if reference:
            errors, kind = external_errors(inputs, reference, points, project, evidence)
            comparison = _reference(points, errors, limits)
            summary.update(reference=_statistics(comparison), reference_kind=kind)
        inputs.verify()
    except InputError:
        raise
    except (LookupError, ValueError, TypeError, AttributeError, ArithmeticError, csv.Error) as exc:
        raise InputError(f"odx-report 결과와 검수 입력 형식을 확인하세요. {exc}") from exc

    for name, rows, fields in (
        ("points", points, (*POINT_FIELDS, "imported_marks", "residuals", "rms_px", "max_px", "mean_dx_px",
                            "mean_dy_px", "flagged", "exceeded", "review")),
        ("marks", marks, (*MARK_FIELDS, "input_px", "input_py", "residual_px", "review")),
        ("photos", photos, ("image", "alignment", "observations", "gcp", "check", "residuals", "rms_px", "max_px",
                            "mean_dx_px", "mean_dy_px", "flagged", "review", "evidence")),
        ("candidates", candidates, ("category", "point", "image", "reason", "evidence")),
    ):
        _table(folder, name, rows, fields, summary["synthetic"], cancel)
    if comparison:
        _table(folder, "reference", comparison, tuple(comparison[0]), summary["synthetic"], cancel)
    from .quality_pdf import publish
    publish(folder / summary["pdf"], summary, points, marks, photos, candidates, comparison, cancel)
    inputs.verify()
    return summary
