"""비공개 관로와 피복률 검산의 최초 등록과 두 번의 재실행을 분리한다."""
import argparse
import csv
from decimal import Decimal
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from . import __version__, preflight_baseline as base
from .config import InputError
from .report import sha256


_CASES = ("pipe", "coverage")
_INPUTS = "design-inputs"
_RESULTS = "design-results"
_TABLES = ("summary", "rows", "intervals", "checks", "survey", "statistics")


def _require(value, message):
    if not value:
        raise InputError(message)


def _points(project):
    return project.parent / json.loads(project.read_bytes())["points"]


def _ledger(project):
    link = json.loads(project.read_bytes()).get("ledger")
    return project.parent / link["file"] if link is not None else None


def _snapshot(private):
    _require(private.is_dir() and not private.is_symlink(), "비공개 입력 경로를 확인하세요.")
    groups = {}
    for name in _CASES:
        root = private / name
        _require(root.is_dir() and not root.is_symlink(), f"{name} 입력 폴더가 없습니다.")
        files = {}
        for folder, dirs, names in os.walk(root, onerror=_unreadable):
            _require(not any((Path(folder) / d).is_symlink() for d in dirs), "입력 폴더 링크는 허용하지 않습니다.")
            for item in sorted(names):
                f = Path(folder) / item
                files[f.relative_to(root).as_posix()] = base._file(f)["sha256"]
        _require("project.json" in files, f"{name} 설정이 없습니다.")
        groups[name] = {"files": files}
        if name == "coverage":
            groups[name]["points_sha256"] = base._file(_points(root / "project.json"))["sha256"]
        elif (report := _ledger(root / "project.json")) is not None:
            groups[name]["ledger_sha256"] = base._file(report)["sha256"]
    return groups


def _unreadable(exc):
    raise exc


def freeze(private):
    """기존 지문 파일 형식과 배타적 쓰기를 사용하며 이름은 기존 열 건과 분리한다."""
    base._require_new(private / "pipe", _INPUTS, _RESULTS)
    return base._publish(private / "pipe", _INPUTS, inputs=_snapshot(private))


def _inputs(private):
    digest, data = base._read(private / "pipe", _INPUTS)
    _require(data["inputs"] == _snapshot(private), "관로 또는 피복률의 원본과 등록 근거가 달라졌습니다.")
    return digest


def _run(name, path, output):
    if name == "pipe":
        from .design_pipe import run
    else:
        from .design_coverage import run
    return run(path, output)


def _validate(name, report, project, version):
    _require(report["format"] == f"KPG-{name}-result/1"
             and report["status"] in ("calculated", "review")
             and isinstance(report["issues" if name == "pipe" else "messages"], list),
             f"{name} 판정이나 사유가 없습니다.")
    _require(report["version"] == version
             and report["project_sha256"] == sha256(project),
             f"{name} 실행 판본 또는 설정이 다릅니다.")
    if name == "pipe":
        _require({"warnings", "sections", "pipes", "extras", "gross_m3", "section_deduction_m3",
                  "section_net_m3", "length_deduction_m3", "length_net_m3", "deduction_m3",
                  "net_m3", "ledger_m3", "diff_m3", "balance"} <= report.keys(), "관로 결과 항목이 없습니다.")
        link = _ledger(project)
        _require(report.get("ledger") is None if link is None else
                 report["ledger"]["report_sha256"] == sha256(link), "관로 원표 검수 지문이 다릅니다.")
        review = report["issues"] or report["warnings"]
    else:
        _require(report["points_sha256"] == sha256(_points(project)) and report["point_count"] > 0
                 and all(isinstance(report[k], list) for k in _TABLES)
                 and report["rows"] and report["summary"]
                 and all(r["status"] in ("hold", "review", "covered") and
                         (r["status"] == "covered" or r["reason"]) for r in report["rows"]),
                 "피복률 입력 지문 또는 측점별 상태와 사유가 없습니다.")
        review = report["messages"]
    _require(report["status"] == ("review" if review else "calculated"), "판정과 검토 사유가 다릅니다.")


def _outputs(name, folder, report):
    if name == "pipe":
        with ZipFile(folder / "pipe.xlsx") as book:
            _require("xl/workbook.xml" in book.namelist() and book.testzip() is None,
                     "결과 통합문서가 손상됐습니다.")
        return
    from PIL import Image
    with Image.open(folder / "coverage.png", formats=["PNG"]) as image:
        image.verify()
    for key in _TABLES:
        file = folder / (("coverage" if key == "rows" else key) + ".csv")
        with file.open(encoding="utf-8-sig", newline="") as stream:
            table = csv.reader(stream)
            _require(next(table, None) and sum(1 for _ in table) == len(report[key]),
                     "피복률 검산표 행이 누락됐습니다.")


def _one(private, name, output):
    project = private / name / "project.json"
    output.mkdir()
    folder, result = _run(name, project, output)
    _require(not folder.is_symlink() and folder.is_dir() and folder.parent.resolve() == output.resolve()
             and list(output.iterdir()) == [folder], "독립된 실행 폴더에 결과 한 건이 필요합니다.")
    files = {f.name: base._file(f)["sha256"] for f in folder.iterdir()}
    actual = json.loads((folder / (name + ".json")).read_bytes())
    fingerprint = base._digest(actual)
    _require(fingerprint == base._digest(result), "파일과 반환 결과가 다릅니다.")
    _validate(name, actual, project, __version__)
    _outputs(name, folder, actual)
    return dict(report=actual, report_sha256=fingerprint, files=files)


def record(private):
    base._require_new(private / "pipe", _RESULTS)
    inputs = _inputs(private)
    with TemporaryDirectory(prefix="design-register-") as temp:
        cases = {name: _one(private, name, Path(temp) / name) for name in _CASES}
    _require(inputs == _inputs(private), "실행 중 입력이 바뀌었습니다.")
    return base._publish(private / "pipe", _RESULTS, inputs_sha256=inputs, cases=cases)


def _baseline(private, version):
    inputs = _inputs(private)
    digest, data = base._read(private / "pipe", _RESULTS)
    cases = data["cases"]
    _require(isinstance(version, str) and version.strip() and data["version"] == version
             and data["inputs_sha256"] == inputs
             and set(cases) == set(_CASES), "등록 판본, 입력 또는 검산 사례가 다릅니다.")
    for name, item in cases.items():
        _require(base._digest(item["report"]) == item["report_sha256"], "기준 결과 지문이 다릅니다.")
        _validate(name, item["report"], private / name / "project.json", version)
    return digest, cases


def _changes(a, b, path=()):
    """JSON 경로를 남긴다. 단위가 명시된 체적에만 절대오차를 허용한다."""
    if isinstance(a, dict) and isinstance(b, dict):
        for key in sorted(a.keys() | b.keys()):
            if key not in a or key not in b:
                yield dict(path=path + (key,), reason="추가" if key in b else "누락")
            else:
                yield from _changes(a[key], b[key], path + (key,))
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            yield dict(path=path, reason="개수", before=len(a), after=len(b))
        for i, (left, right) in enumerate(zip(a, b)):
            yield from _changes(left, right, path + (i,))
    elif type(a) is not type(b) or a != b:
        if (path and str(path[-1]).endswith("_m3") and not {"issues", "warnings"}.intersection(path)
                and type(a) in (int, float) and type(b) in (int, float)
                and abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("0.000001")):
            return
        yield dict(path=path, reason="변경", before=a, after=b)


def _differences(expected, actual, *, cross_version=False):
    changes = list(_changes(expected["report"], actual["report"]))
    if cross_version:
        # 등록판과 실행판의 최상위 버전은 이미 각각 검증했다. 중첩된 판본은 비교한다.
        changes = [item for item in changes if item["path"] != ("version",)]
    if expected["files"].keys() != actual["files"].keys():
        changes.append(dict(path=["files"], reason="산출물 목록 변경"))
    for key, fingerprint in expected["files"].items():
        if key.endswith(".csv") and actual["files"].get(key) != fingerprint:
            changes.append(dict(path=["files", key], reason="검산표 변경"))
    return changes


def check(private, output, *, case=None, from_version=None):
    """두 번 모두 독립 실행하고 실패한 회차와 예상된 보류를 구별한다."""
    from .geometry_runtime import versions
    version = __version__ if from_version is None else from_version
    digest, expected = _baseline(private, version)
    cases = _CASES if case is None else (case,)
    _require(case is None or case in _CASES, "허용되지 않은 사례입니다.")
    _require(not output.is_symlink(), "실행 출력에 링크를 사용할 수 없습니다.")
    output = output.resolve()
    _require(not any(output.is_relative_to((private / p).resolve()) for p in (*_CASES, "baseline")),
             "입력이나 기준판 내부에는 결과를 쓸 수 없습니다.")
    output.mkdir(mode=0o700, parents=True)
    attempts, first = [], {}
    for attempt in (1, 2):
        for name in cases:
            row = dict(case=name, attempt=attempt, state="failed")
            attempts.append(row)
            try:
                actual = _one(private, name, output / f"{name}-{attempt}")
                row.update(files=actual["files"], report_sha256=actual["report_sha256"],
                           status=actual["report"]["status"],
                           differences=_differences(expected[name], actual, cross_version=version != __version__))
                if attempt == 1:
                    first[name] = actual
                elif name in first:
                    row["repeat_differences"] = _differences(first[name], actual)
                row["state"] = "changed" if row["differences"] or row.get("repeat_differences") else "matched"
            except Exception as exc:
                # 비공개 실행 폴더에만 원인을 남기고 다음 독립 검산도 시도한다.
                row.update(error=type(exc).__name__, detail=str(exc))
    try:
        unchanged = _baseline(private, version)[0] == digest
    except (OSError, ValueError, TypeError, LookupError):
        unchanged = False
    matched = sum(row["state"] == "matched" for row in attempts)
    passed = unchanged and matched == len(attempts) == 2 * len(cases)
    summary = dict(format="KPG-design-regression/1", version=__version__, from_version=version, baseline_sha256=digest,
                   unchanged=unchanged, passed=passed, matched=matched, attempts=attempts, runtime=versions())
    (output / "check.json").write_bytes(json.dumps(summary, ensure_ascii=False, allow_nan=False, indent=2).encode())
    _require(passed, "입력 변경, 실행 실패 또는 결과 차이가 있습니다. check.json을 확인하세요.")
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("freeze", "record", "check"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--private", default=os.environ.get("KPG_DESIGN_PRIVATE", ""))
        if name == "check":
            cmd.add_argument("--output", required=True, type=Path)
            cmd.add_argument("--from-version", default=os.environ.get("KPG_DESIGN_FROM_VERSION"),
                             help="이전 결과와 대조할 때 등록한 프로그램 버전을 지정합니다.")
    args = parser.parse_args(argv)
    try:
        _require(args.private.strip(), "--private 또는 KPG_DESIGN_PRIVATE에 등록 폴더를 지정하세요.")
        private = Path(args.private).absolute()
        if args.command == "check":
            summary = check(private, args.output, from_version=args.from_version)
            print(f"등록판 {summary['from_version']} / 실행판 {summary['version']}")
            for row in summary["attempts"]:
                print(f"{row['case']} {row['attempt']}회 일치 ({row['status']})")
            print("추가 검산 2건의 반복 실행 일치. 기존 10건과 Windows 종료 판정은 별도입니다.")
        else:
            digest = freeze(private) if args.command == "freeze" else record(private)
            print(f"{args.command} 등록 완료  SHA-256 {digest}")
    except Exception as exc:
        print(f"추가 검산 실패 ({type(exc).__name__}). 비공개 경로, 등록 기준과 실행 기록을 확인하세요.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
