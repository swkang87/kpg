"""설계 편집기의 독립 저장 폴더에 원판 대조가 가능한 관보 토적표를 추가한다."""
import os
from pathlib import Path
from shutil import copyfileobj
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from zipfile import BadZipFile

from designcore.revisions import fingerprint
from . import design_ledger, ledger_sources
from .design_audit import _check
from .design_task import _file, _save, _verify_inputs
from .report import sha256

if TYPE_CHECKING:
    from .design_document import Document


def _verify_design(folder, result, name):
    """화면 재계산값에 대응하는 최종 입력과 결과가 저장됐는지 확인한다."""
    inputs, output = folder / "input", folder / "output"
    if any(p.is_symlink() or not p.is_dir() for p in (inputs, output)):
        raise ValueError("새 판의 입력 및 결과 폴더를 확인하세요.")
    path = _file(output / (name + ".json"))
    tracked = {}
    saved, digest = design_ledger._read(path, tracked)
    if fingerprint(saved) != fingerprint(result):
        raise ValueError("저장한 설계와 토적표 대상 계산 결과가 다릅니다.")
    project, source_hash = design_ledger._read(inputs / (name + ".json"), tracked)
    if source_hash != result["source_sha256"][name] or project != result["input"]:
        raise ValueError("저장한 설계 입력과 계산 결과의 지문이 다릅니다.")
    for key in ("alignment", "terrain", "reference", "pavement_boundary"):
        if key in project:
            ref = _file(inputs / project[key]["path"])
            tracked[ref] = sha256(ref)
            if ref.parent != inputs.resolve() or tracked[ref] != result["source_sha256"][key]:
                raise ValueError("저장한 설계의 참조 파일 지문이 다릅니다.")
    return digest, tracked


def _scope(record):
    rows = record["rows"] if "rows" in record else record["sections"]
    if len(rows) > 100_000:
        return "통합 토적표의 단면 수 한도(10만 행)를 넘었습니다."
    usable = set()
    groups = {}
    for row in rows:
        key = row.get("block_id", "도로")
        start = groups.setdefault(key, row["station_m"])
        # 서로 다른 측점의 거리 누락은 발행 보류로 덮지 않고 변환기에서 검산한다.
        if row["station_m"] != start or row["length_m"] not in (None, 0):
            usable.add(key)
    if not groups or groups.keys() != usable:
        return "양의 길이 구간이 없는 노선 또는 블록이 있습니다."
    return None


def _quantities(report, record):
    rows = record["rows"] if "rows" in record else record["sections"]
    for a, b in zip(rows, report["rows"], strict=True):
        if (a["station_m"], a["face"]) != (b["station_m"], b["face"]):
            raise ValueError("토적표와 원설계의 측점 또는 전후 구분이 다릅니다.")
        for key in ("cut_m3", "fill_m3"):
            _check(b["amounts"][key], a[key], "토적표 구간량")
    source = record if "cut_m3" in record else (record["summaries"] or [{}])[0]
    for key in ("cut_m3", "fill_m3"):
        _check(report["totals"][key], source.get(key), "토적표 합계")


def _workbook(path, report):
    from openpyxl import load_workbook

    try:
        book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    except (BadZipFile, KeyError) as exc:
        raise ValueError("저장한 토적표를 열 수 없습니다.") from exc
    try:
        if "총괄표" not in book or ("변경 비교" in book.sheetnames) != bool(report["changes"]):
            raise ValueError("토적표 총괄표와 변경 비교 시트를 확인하세요.")
        for row, key in zip((4, 5), ("cut_m3", "fill_m3")):
            amount = book["총괄표"].cell(row, 3).value
            _check(None if amount == "미산정" else amount, report["totals"][key], "엑셀 총괄표 구간합")
    finally:
        book.close()


def _notes(project, warnings):
    notes = project["source_issues"]
    for warning in warnings:
        index = warning["index"]
        where = "전체"
        if type(index) is int and 0 <= index < len(project["sections"]):
            row = project["sections"][index]
            face = {"single": "일반", "before": "직전", "after": "직후"}[row["face"]]
            where = f"{row['alignment_id']} / {row['station_id']} / {face}"
        notes.append(f"편집 검토 [{warning['code']}] {where} · {warning['message']}")


def _copy(source, destination):
    with source.open("rb") as incoming, destination.open("xb") as target:
        copyfileobj(incoming, target)
    digest = sha256(destination)
    if digest != sha256(source):
        raise ValueError("토적표를 복사하는 동안 파일이 변경되었습니다.")
    return digest


def export(folder: Path, document: "Document", result: dict, note: str, warnings: list[dict]) -> dict:
    """Document.save의 임시 작업 폴더에서 실행한다. 검증 실패 시 상위 저장을 중단한다."""
    _verify_inputs(document.tracked)
    name = "site" if document.site else "road"
    digest, tracked = _verify_design(folder, result, name)
    base = document.initial.project["revision"]
    original = document.tracked[document.source]
    summary = dict(path=None, status="review", issue_count=1, design_sha256=digest,
                   source_sha256=getattr(document, "original_source_sha256", original),
                   baseline_input_sha256=original,
                   original_revision=base, revision=result["input"]["revision"], previous_path=None)
    if reason := _scope(result):
        return dict(summary, reason="토적표 발행 보류. " + reason)

    baseline_reason = _scope(document.baseline)
    site_review = None
    if document.site:
        from designcore.site_parts import compare
        site_review = compare(None if baseline_reason else document.baseline, result)
    project = ledger_sources.convert(result)
    if note.strip():
        project["change_note"] = note
    _notes(project, warnings)
    output = folder / "output"
    if any(os.path.lexists(output / file) for file in
           ("ledger.xlsx", "ledger.json", "ledger_project.json", "ledger_previous.json")):
        raise ValueError("기존 토적표를 덮어쓸 수 없습니다. 새 판으로 저장하세요.")
    with TemporaryDirectory(prefix="kpg-ledger-") as scratch:
        temp = Path(scratch)
        previous = None
        if project["revision"] != base:
            project.setdefault("base_revision", base)
            if baseline_reason:
                project["source_issues"].append("원판과의 토적표 비교 보류. " + baseline_reason)
            elif site_review and not site_review["aligned"]:
                project["source_issues"].append("기선·좌표 기준 변경으로 원판과의 토적표 비교 보류")
            else:
                old_folder, old = design_ledger.run(document.source, temp)
                if old["input_sha256"] != original or old["project"]["revision"] != base:
                    raise ValueError("원판을 다시 계산한 결과가 편집을 시작한 판과 다릅니다.")
                _quantities(old, document.baseline)
                previous = old_folder / "ledger.json"

        normal = temp / "ledger_project.json"
        _save(normal, project)
        extra = {"site_review": site_review} if site_review else {}
        generated, report = design_ledger.run(normal, temp, previous, **extra)
        ledger = generated / "ledger.json"
        verified, _ = design_ledger._previous(ledger, {})
        if (verified != report or report["input_sha256"] != sha256(normal)
                or report["previous_sha256"] != (sha256(previous) if previous else None)):
            raise ValueError("저장한 토적표와 설계 입력 또는 기준판의 지문이 다릅니다.")
        _quantities(report, result)
        book = generated / "ledger.xlsx"
        _workbook(book, report)
        artifacts = {"ledger_project.json": normal, "ledger.json": ledger, "ledger.xlsx": book}
        if previous:
            artifacts["ledger_previous.json"] = previous
            summary["previous_path"] = "output/ledger_previous.json"
        _verify_inputs(document.tracked)
        _verify_inputs(tracked)
        summary["files"] = {file: _copy(src, output / file) for file, src in artifacts.items()}

    summary.update(path="output/ledger.xlsx", status=report["status"], issue_count=len(report["issues"]),
                   json_path="output/ledger.json", project_path="output/ledger_project.json",
                   changed_rows=sum(r["stale"] for r in (report["changes"] or {}).get("rows", [])))
    return summary
