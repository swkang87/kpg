"""검증된 종횡단 결과에서 검토 후보를 만들고 명시적으로 승인한 점만 별도 내보낸다."""
from dataclasses import dataclass, field
from math import dist, isfinite
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import InputError, positive
from .evidence import fingerprint, seal, verify_result
from .field_tasks import TASKS, execute
from .report import write_csv
from .road_features_model import LABELS, check, detect, read_sections, split, table, xy

_REVIEW = ("source_sha256", "options_sha256", "id", "station", "side", "kind", "offset_m",
           "elevation_m", "decision", "new_offset_m", "new_elevation_m")
_POINT = ("id", "station", "station_m", "side", "kind", "offset_m", "elevation_m",
          "easting_m", "northing_m", "reason", "decision", "segment")
_SUMMARY = ("station", "station_m", "samples", "candidates", "approved", "corrected", "excluded", "pending")
_XYZ = ("easting_m", "northing_m", "elevation_m")


class MissingSource(InputError):
    """기록된 도면 폴더를 찾지 못했을 때 다른 위치의 동일 자료를 지정할 수 있다."""


@dataclass
class Session:
    source: Path
    source_sha256: str
    options: dict
    profiles: dict
    sections: dict
    gap: float
    rows: list
    crs: str
    edits: dict = field(default_factory=dict)
    folder: Path | None = None
    _digest: str = ""


def _inspect(source, options, cancel):
    specs = TASKS["road-features"].options
    if options.keys() - specs.keys():
        raise InputError("도로 지형지물 설정을 확인하세요")
    params = {k: spec.validate(options.get(k, spec.default)) for k, spec in specs.items()}
    record, sections, profiles = read_sections(source, cancel)
    info = record["summary"]
    settings = info.get("sections", {})
    if not isinstance(settings, dict):
        raise InputError("횡단 설정을 확인하세요")
    step = positive(settings.get("step_m", .05), "횡단 칸 간격")
    max_gap = positive(settings.get("max_gap_m", .5), "횡단 최대 연결 거리")
    # 원래 단면의 결측 구간과 약 두 칸씩 떨어진 빈 구간에 걸친 형상 추정은 하지 않는다.
    gap = min(params["gap"], max_gap, round(1.8*step, 9))
    rows = detect(sections, profiles, params, gap, cancel)
    if len(rows) > 50_000:
        raise InputError("후보가 5만 점을 넘습니다. 도면 구간을 나누세요")
    data = {name: [(p["offset_m"], p["elevation_m"]) for p in pts] for name, pts in profiles.items()}
    return Session(Path(source).resolve(), record["record_sha256"], params, data,
                   {s["station"]: s for s in sections}, gap, rows, info["crs"])


def validate_edit(session, row, edit):
    """정정은 같은 쪽의 연속 표본 범위에 있는 이웃 위치로만 허용한다."""
    if not isinstance(edit, dict):
        raise InputError("검토 결정을 확인하세요")
    action = edit.get("decision")
    if action in ("approve", "exclude") and set(edit) == {"decision"}:
        return
    if action != "correct" or set(edit) != {"decision", "offset_m", "elevation_m"}:
        raise InputError("검토 결정과 정정값 두 칸을 확인하세요")
    off, z = edit["offset_m"], edit["elevation_m"]
    if (any(type(v) not in (int, float) or not isfinite(v) for v in (off, z))
            or off*row["offset_m"] <= 0 or abs(off-row["offset_m"]) > 1.000000001
            or abs(z-row["elevation_m"]) > 1.000000001):
        raise InputError("정정값은 원래 쪽에서 거리와 표고 각각 1 m 이내여야 합니다")
    if off == row["offset_m"] and z == row["elevation_m"]:
        raise InputError("변경된 값이 없습니다. 원래 위치를 유지하려면 승인을 선택하세요")
    for run in split(session.profiles[row["station"]], session.gap):
        if run[0][0] <= row["offset_m"] <= run[-1][0] and run[0][0] <= off <= run[-1][0]:
            return
    raise InputError("측점의 연속된 지반선 안에서만 정정할 수 있습니다")


def _base(session, row, options_hash):
    return dict(source_sha256=session.source_sha256, options_sha256=options_hash,
                **{k: row[k] for k in _REVIEW[2:8]})


def _review_rows(session, edits):
    if not isinstance(edits, dict) or set(edits) - {p["id"] for p in session.rows}:
        raise InputError("검토표에 없는 후보를 지정했습니다")
    digest = fingerprint(session.options)
    for row in session.rows:
        result = _base(session, row, digest)
        if row["id"] in edits:
            edit = edits[row["id"]]
            validate_edit(session, row, edit)
            result.update(decision=edit["decision"], new_offset_m=edit.get("offset_m"),
                          new_elevation_m=edit.get("elevation_m"))
        yield result


def _read_review(session, path, cancel):
    required = {p["id"]: p for p in session.rows}
    digest = fingerprint(session.options)
    edits = {}
    for raw in table(path, _REVIEW, 50_000, cancel):
        row = required.pop(raw["id"], None)
        if row is None:
            raise InputError(f"승인표에 모르는 후보 또는 중복 후보가 있습니다. {raw['id']}")
        original = _base(session, row, digest)
        try:
            if any((float(raw[k]) if k in ("offset_m", "elevation_m") else raw[k]) != val
                   for k, val in original.items()):
                raise InputError("승인표의 도면, 조건 또는 원래 후보 정보가 다릅니다")
            action = raw["decision"]
            edit = {"decision": action}
            for k in ("offset_m", "elevation_m"):
                if raw["new_"+k]:
                    edit[k] = float(raw["new_"+k])
            if action or len(edit) > 1:
                validate_edit(session, row, edit)
                edits[row["id"]] = edit
        except InputError:
            raise
        except ValueError as exc:
            raise InputError(f"승인표의 거리·표고 또는 결정을 확인하세요. {row['id']} {exc}") from exc
    if required:
        raise InputError("승인표에 빠진 후보가 있습니다. 보류할 행은 결정 칸을 비워 두세요")
    return edits


def _points(session, reviewed):
    """후보와 승인 선분을 따로 계산한다. 중간 측점이 없거나 연결 한도를 넘으면 선분을 끊는다."""
    points, last, levels = [], {}, {}
    order = {name: i for i, name in enumerate(session.profiles)}
    span, shift = (session.options[k] for k in ("span", "shift"))
    for row in session.rows:
        p = dict(row, decision="candidate")
        name, side, kind = p["station"], p["side"], p["kind"]
        if reviewed:
            edit = session.edits.get(p["id"])
            if not edit or edit["decision"] == "exclude":
                continue
            p.update(edit)
            if edit["decision"] == "correct" and p["offset_m"] != row["offset_m"]:
                e, n = xy(session.sections[name], p["offset_m"])
                p.update(easting_m=round(e, 6), northing_m=round(n, 6))
            if kind in ("curb_top", "curb_bottom"):
                z = levels.setdefault((name, side), {})
                z[kind] = p["elevation_m"]
                if len(z) == 2 and z["curb_top"] <= z["curb_bottom"]:
                    raise InputError(f"경계석 상단이 하단보다 높아야 합니다. {name} / {side}")
        prev = last.get((side, kind))
        segment = ("A-" if reviewed else "C-") + p["id"]
        if (prev and order[name] == order[prev["station"]]+1
                and p["station_m"]-prev["station_m"] <= span+1e-9
                and abs(p["offset_m"]-prev["offset_m"]) <= shift+1e-9):
            length = dist([p[k] for k in _XYZ], [prev[k] for k in _XYZ])
            if 0 < length <= span+1e-9:
                segment = prev["segment"]
        p["segment"] = segment
        last[side, kind] = p
        points.append(p)
    return points


def _stats(session, approved_rows):
    sections = {name: dict(station=name, station_m=s["station_m"], samples=len(session.profiles[name]),
                           candidates=0, approved=0, corrected=0, excluded=0, pending=0)
                for name, s in session.sections.items()}
    for p in session.rows:
        s = sections[p["station"]]
        s["candidates"] += 1
        choice = session.edits.get(p["id"], {}).get("decision")
        if choice in ("approve", "correct"):
            s["approved"] += 1
            s["corrected"] += int(choice == "correct")
        else:
            s["excluded" if choice else "pending"] += 1
    stats = {k: sum(s[k] for s in sections.values()) for k in _SUMMARY[2:]}
    stats.update(source_sha256=session.source_sha256, crs=session.crs, stations=len(sections), gap_m=session.gap,
                 approved_links=len(approved_rows)-len({p["segment"] for p in approved_rows}),
                 preview="feature_approved.png" if approved_rows else "feature_candidates.png",
                 assessment=f"후보 {len(session.rows)}점 중 승인 {len(approved_rows)}점, 보류 {stats['pending']}점")
    return stats, list(sections.values())


def build(source: Path, folder: Path, *, review=None, cancel=None, **options):
    from .road_features_output import draw
    if not folder.is_dir() or any(folder.iterdir()) or folder.resolve().is_relative_to(source.resolve()):
        raise InputError("입력 도면 밖의 빈 결과 폴더가 필요합니다")
    session = _inspect(source, options, cancel)
    if review is not None:
        session.edits = _read_review(session, review, cancel)
    candidates = _points(session, False)
    chosen = _points(session, True)
    stats, rows = _stats(session, chosen)
    write_csv(folder/"feature_review.csv", _REVIEW, _review_rows(session, session.edits))
    write_csv(folder/"feature_summary.csv", _SUMMARY, rows)
    for kind, points in (("candidates", candidates), ("approved", chosen)):
        if kind == "approved" and not points:
            continue
        check(cancel)
        path = folder/("feature_"+kind)
        write_csv(path.with_suffix(".csv"), _POINT, points)
        draw(path, session, points, kind == "approved", cancel)
    stats["candidates_links"] = len(candidates)-len({p["segment"] for p in candidates})
    if verify_result(source, cancel).get("record_sha256") != session.source_sha256:
        raise InputError("작업 도중 종횡단 도면 결과가 변경되었습니다")
    return stats


def open_result(folder: Path, cancel=None, *, source: Path | None = None) -> Session:
    folder = Path(folder)
    record = verify_result(folder, cancel)
    artifacts = record.get("artifacts", {})
    if (record["command"] != "road-features" or "feature_review.csv" not in artifacts
            or record["options"].keys() != TASKS["road-features"].options.keys()):
        raise InputError("도로 지형지물 검토 결과 폴더를 선택하세요")
    if source is None:
        origin = record["inputs"].get("source")
        if not isinstance(origin, dict) or not isinstance(origin.get("path"), str) or not origin["path"]:
            raise InputError("원래 종횡단 도면의 경로가 없습니다")
        source = Path(origin["path"])
    if not source.is_dir():
        raise MissingSource("원래 종횡단 도면 결과 폴더를 다시 지정하세요")
    session = _inspect(source, record["options"], cancel)
    if session.source_sha256 != record["summary"].get("source_sha256"):
        raise InputError("검토에 사용한 종횡단 도면과 다른 자료입니다")
    session.edits = _read_review(session, folder/"feature_review.csv", cancel)
    selected = _points(session, True)
    stats, _ = _stats(session, selected)
    if any(record["summary"].get(k) != v for k, v in stats.items()):
        raise InputError("승인표와 결과 요약이 일치하지 않습니다")
    for key, rows in (("candidates", _points(session, False)), ("approved", selected)):
        name = f"feature_{key}.csv"
        if key == "approved" and not rows and name not in artifacts:
            continue
        if name not in artifacts:
            raise InputError(f"검증된 결과표가 필요합니다. {name}")
        data = table(folder/name, _POINT, 50_000, cancel)
        if (any(next(data, None) != {k: str(p[k]) for k in _POINT} for p in rows)
                or next(data, None) is not None):
            raise InputError(f"도면과 승인표에서 다시 계산한 점이 다릅니다. {name}")
    session.folder, session._digest = folder.resolve(), record["record_sha256"]
    return session


def approved(folder: Path, source: Path, cancel=None) -> list[dict]:
    rows = _points(open_result(folder, cancel, source=source), True)
    if not rows:
        raise InputError("승인된 지형지물이 없습니다. 검토 후 승인 결과를 선택하세요")
    return rows


def rebuild(session, parent_folder, edits, cancel=None) -> Path:
    check(cancel)
    current = open_result(session.folder, cancel, source=session.source)
    if current._digest != session._digest:
        raise InputError("편집 중 원래 검토 결과가 변경되었습니다")
    root = Path(parent_folder).resolve()
    if root.is_relative_to(current.folder) or root.is_relative_to(current.source):
        raise InputError("원래 도면과 이전 검토 결과 밖의 폴더를 선택하세요")
    root.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=root, prefix=".kpg-road-") as tmp:
        path = Path(tmp)/"feature_review.csv"
        write_csv(path, _REVIEW, _review_rows(current, edits))
        folder = execute("road-features", tmp, inputs={"source": current.source, "review": path},
                         options=current.options, cancel=cancel)
        target = root/folder.name
        before = verify_result(current.folder, cancel)
        after = verify_result(folder, cancel)
        if (before.get("record_sha256") != current._digest
                or after["summary"]["source_sha256"] != current.source_sha256):
            raise InputError("편집 중 도면 또는 이전 검토 결과가 변경되었습니다")
        # 생성물의 승인표는 숫자 표기까지 정규화되어 있으므로 최종 사본을 입력으로 기록한다.
        after["inputs"]["review"] = dict(path=str(target/path.name), sha256=after["artifacts"][path.name])
        after["parent_record_sha256"] = current._digest
        after.pop("record_sha256")
        (folder/"task.json").unlink()
        seal(folder, after, cancel)
        check(cancel)
        if target.exists():
            raise InputError("같은 이름의 결과 폴더가 이미 있습니다")
        folder.rename(target)
    return target
