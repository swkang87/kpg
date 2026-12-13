"""개발판과 Windows 압축 해제판의 비공개 검수 실행을 수집하고 종료 조건을 판정한다."""
import argparse
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
from tempfile import TemporaryDirectory

from . import __version__, preflight_baseline as base
from .config import InputError
from .report import sha256


_LIMIT = Decimal("0.000001")
_VOLUME = {"stored", "expected", "diff", "mapped_expected", "distance_replay_expected"}
_SHA = re.compile("[a-f0-9]{64}")


def _require(condition, message):
    if not condition:
        raise InputError(message)


def _same(before, after, label):
    """체적만 절대오차를 허용한다. 보류 사유와 공란, 배열 순서는 그대로 보존한다."""
    def compare(a, b, path):
        if type(a) is dict and type(b) is dict and a.keys() == b.keys():
            for k in a:
                compare(a[k], b[k], (*path, k))
            return
        if type(a) is list and type(b) is list and len(a) == len(b):
            for i, pair in enumerate(zip(a, b)):
                compare(*pair, (*path, i))
            return
        if type(a) is type(b) and a == b:
            return
        if type(a) in (float, int) and type(b) in (float, int):
            if ((len(path) == 3 and path[0] in ("rows", "totals") and path[2] in _VOLUME
                 and before[path[0]][path[1]]["unit"] == "m3")
                    or (len(path) == 3 and path[0] == "cad" and path[2] == "delta_m3")
                    or (len(path) == 5 and path[0] == "cad" and path[2] == "impacts"
                        and path[4] in ("before", "after", "delta"))):
                if abs(Decimal(str(a)) - Decimal(str(b))) <= _LIMIT:
                    return
        where = "보류 사유" if "issues" in path else "검수 결과"
        raise InputError(f"{label} {where} 차이 ({'.'.join(map(str, path))})")

    # 실행 프로그램의 버전은 별도로 기록하고 두 배포 대상 간에 일치하도록 검사한다.
    compare({k: v for k, v in before.items() if k != "version"},
            {k: v for k, v in after.items() if k != "version"}, ())


def _artifacts(inputs, projects):
    yield from inputs["originals"]
    yield from inputs["references"]
    for p in projects:
        yield p["source"]
        yield from p["cad"]
        yield from p["frozen"].values()


def _path(private, item):
    # 이동 사본은 등록 파일 안의 절대경로를 따라가지 않는다.
    _require(_SHA.fullmatch(item["sha256"]), "입력 지문 형식이 잘못됐습니다.")
    payload = private.parent / "payload"
    return payload / item["sha256"] if payload.is_dir() else Path(item["path"])


def _verify_file(path, item):
    _require(not path.is_symlink() and path.is_file() and path.stat().st_size == item["size"]
             and sha256(path) == item["sha256"], "등록한 입력이 누락되거나 지문이 다릅니다.")


def _baseline(private):
    _require(not private.is_symlink() and private.is_dir(), "비공개 프로젝트 폴더를 확인하세요.")
    inputs_id, inputs = base._read(private, "inputs")
    projects_id, fixed = base._read(private, "projects")
    results_id, saved = base._read(private, "results")
    projects = fixed["projects"]
    reports = base._results(private, projects_id)
    _require(fixed["inputs_sha256"] == inputs_id and len(projects) == len(reports) == 10
             and len({p["source"]["sha256"] for p in projects}) == 10
             and {p["source"]["sha256"] for p in projects} <= {f["sha256"] for f in inputs["originals"]}
             and inputs["references"], "열 건의 서로 다른 원표와 등록 근거가 필요합니다.")
    conversions = saved["converted_sha256"]
    _require(len(conversions) == 2 and all(len(row) == 10 for row in conversions),
             "기준판의 두 차례 변환 지문이 필요합니다.")
    for project, first, second in zip(projects, *conversions, strict=True):
        expected = project["frozen"].get("converted.xlsx")
        if Path(project["source"]["path"]).suffix.lower() == ".xlsx":
            expected = project["source"]
        _require(_SHA.fullmatch(first) and _SHA.fullmatch(second)
                 and (expected is None or first == second == expected["sha256"]),
                 "기준판의 XLSX 지문이 다릅니다.")
    if "revision" in saved:
        revision = saved["revision"]
        _require(_SHA.fullmatch(revision["previous"]) and revision["reason"].strip()
                 and revision["reviewer"].strip(), "기준 변경 기록을 확인하세요.")
    payload = private.parent / "payload"
    _require(not payload.is_symlink(), "입력 사본 폴더에 링크를 사용할 수 없습니다.")
    if payload.is_dir():
        for f in _artifacts(inputs, projects):
            _verify_file(_path(private, f), f)
    else:
        _require(base.verify(private) == projects_id, "기준 지문이 다릅니다.")
    for path, project, entry in zip(base._projects(private), projects, reports, strict=True):
        _verify_file(path, project["config"])
        report = entry["report"]
        _require(report["format"] == "KPG-preflight-result/1" and report["version"] == saved["version"]
                 and report["project_sha256"] == project["config"]["sha256"]
                 and report["source"]["source_sha256"] == project["source"]["sha256"]
                 and report["rows"] and isinstance(report["issues"], list)
                 and report["issue_count"] == len(report["issues"])
                 and report["status"] == ("review" if report["issues"] else "ready"),
                 f"{path.stem}번 등록 결과 또는 보류 사유를 확인하세요.")
    return results_id, inputs, projects, reports


def _stage(private, workspace, projects):
    """두 환경에서 같은 입력 이름을 쓰고 경로를 제외한 등록 설정은 그대로 유지한다."""
    for path, project in zip(base._projects(private), projects, strict=True):
        folder = workspace / path.stem
        folder.mkdir()
        spec = json.loads(path.read_text(encoding="utf-8-sig"))
        suffix = Path(spec["source"]).suffix.lower()
        _require(suffix in (".xls", ".xlsx"), "지원하지 않는 원표 형식입니다.")
        spec["source"] = "source" + suffix
        pairs = [(spec["source"], project["source"])]
        for i, (cad, item) in enumerate(zip(spec.get("cad", []), project["cad"], strict=True)):
            cad["source"] = f"cad-{i}.dxf"
            pairs.append((cad["source"], item))
        if "frozen" in spec:
            spec["frozen"] = "frozen"
            (folder / "frozen").mkdir()
            for name in ("converted.xlsx", "meta.json"):
                pairs.append(("frozen/" + name, project["frozen"][name]))
        for name, item in pairs:
            shutil.copyfile(_path(private, item), folder / name)
            _verify_file(folder / name, item)
        config = folder / path.name
        config.write_bytes(json.dumps(spec, ensure_ascii=False, sort_keys=True, allow_nan=False).encode())
        yield config, dict(project, config=base._file(config))


@contextmanager
def _new(private, destination):
    destination = destination.absolute()
    root = private.parent.resolve()
    _require(not os.path.lexists(destination) and not any(
        destination.resolve().is_relative_to(x.resolve()) for x in
        (private, root / "baseline", root / "payload", root / "frozen")),
        "기준판과 겹치지 않는 새 출력 폴더를 선택하세요.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent, prefix=".validation-") as temp:
        work = Path(temp) / "new"
        work.mkdir(mode=0o700)
        yield work
        _require(not os.path.lexists(destination), "출력 폴더가 이미 존재합니다.")
        work.rename(destination)


def _copy(private, destination, baseline, *, results):
    _, inputs, projects, _ = baseline
    (destination / "payload").mkdir()
    target = destination / "private"
    target.mkdir()
    (destination / "baseline").mkdir()
    for name in ("inputs", "projects", "results") if results else ("inputs", "projects"):
        for a, b in zip(base._paths(private, name), base._paths(target, name)):
            shutil.copyfile(a, b)
            b.chmod(0o400)
    for a in base._projects(private):
        shutil.copyfile(a, target / a.name)
    for item in _artifacts(inputs, projects):
        out = _path(target, item)
        if not out.exists():
            shutil.copyfile(_path(private, item), out)
            _verify_file(out, item)
    return target


def transfer(private, output):
    baseline = _baseline(private)
    with _new(private, output) as work:
        target = _copy(private, work, baseline, results=True)
        _require(_baseline(target)[0] == baseline[0], "이동 사본 지문이 다릅니다.")
    return baseline[0]


def _runtime():
    exe = Path(sys.executable).resolve()
    code = Path(__file__).resolve().parent
    runtime = exe.parent
    launcher = runtime.parent / "KPG-CLI.cmd"
    embedded = (os.name == "nt" and sys.platform == "win32" and sys.flags.isolated
                and runtime.name.lower() == "runtime" and exe.name.lower() == "python.exe"
                and code == runtime / "kpg" and launcher.is_file()
                and (runtime / f"python{sys.version_info.major}{sys.version_info.minor}._pth").is_file())
    # 압축 해제한 실행판의 실행기와 개발 실행기는 다른 파일이다. 소스는 줄바꿈만 통일한다.
    files = [*code.glob("preflight*.py"), code / "__init__.py", code / "design_task.py",
             code.parent / "designcore/project.py", code.parent / "designcore/work_items.py",
             code.parent / "designcore/schema/preflight-v1.schema.json"]
    hashes = {p.name: hashlib.sha256(p.read_bytes().replace(b"\r\n", b"\n")).hexdigest() for p in files}
    from .geometry_runtime import versions
    return dict(geometry=versions(), kind="windows" if embedded else "development", os=os.name, platform=sys.platform,
                executable_sha256=sha256(exe), launcher_sha256=sha256(launcher) if embedded else None,
                code_sha256=base._digest(hashes), version=__version__, python=sys.version.split()[0])


def _run(private, root, baseline, *, revising=False):
    _, _, projects, expected = baseline
    rounds, hashes = [], []
    with TemporaryDirectory(prefix="kpg-stage-") as scratch:
        paths = list(_stage(private, Path(scratch), projects))
        for attempt in (1, 2):
            output = root / str(attempt)
            output.mkdir()
            reports, converted = [], []
            for i, (config, project) in enumerate(paths):
                item, digest = base._run_one(config, output / config.stem, project)
                current = item["report"]
                _require(current["version"] == __version__, "실행 중 보고서 버전이 바뀌었습니다.")
                # _run_one에서 경로 치환본의 지문까지 확인한 뒤 원래 설정에 대응한다.
                current["project_sha256"] = projects[i]["config"]["sha256"]
                item["report_sha256"] = base._digest(current)
                if not revising:
                    _same(expected[i]["report"], current, f"{config.stem}번 등록 결과 대비")
                if rounds:
                    _same(rounds[0][i]["report"], current, f"{config.stem}번 반복 실행")
                reports.append(item)
                converted.append(digest)
            rounds.append(reports)
            hashes.append(converted)
    _require(_baseline(private)[0] == baseline[0], "실행 중 등록 기준이 변경됐습니다.")
    return rounds, hashes


def revise(private, output, reason, reviewer):
    _require(reason.strip() and reviewer.strip(), "기준 변경 사유와 검토자를 입력하세요.")
    baseline = _baseline(private)
    with _new(private, output) as work:
        with TemporaryDirectory(prefix="kpg-revise-") as scratch:
            rounds, hashes = _run(private, Path(scratch), baseline, revising=True)
        target = _copy(private, work, baseline, results=False)
        digest = base._publish(target, "results", projects_sha256=base._read(private, "projects")[0],
                               reports=rounds[0], converted_sha256=hashes,
                               revision=dict(previous=baseline[0], reviewer=reviewer.strip(),
                                             reason=reason.strip()))
        _require(_baseline(target)[0] == digest, "새 기준판 지문이 다릅니다.")
    return digest


def _checked(private, from_version):
    baseline = _baseline(private)
    base._check_version(private, baseline[3], __version__ if from_version is None else from_version)
    return baseline


def _inspect(root, private, baseline):
    """수집 결과의 선언 대신 실제 두 묶음의 문서와 설정 지문을 다시 읽는다."""
    attempts, reports = [], []
    with TemporaryDirectory(prefix="kpg-verify-") as temp:
        cases = list(_stage(private, Path(temp), baseline[2]))
        for attempt in (1, 2):
            folder = root / str(attempt)
            _require(not folder.is_symlink() and {p.name for p in folder.iterdir()} ==
                     {name.stem for name, _ in cases}, "회차별 열 건의 실행 결과가 필요합니다.")
            current = []
            for i, (path, project) in enumerate(cases):
                run = folder / path.stem
                entries = list(run.iterdir())
                _require(not run.is_symlink() and len(entries) == 1 and not entries[0].is_symlink()
                         and entries[0].is_dir(), "실행 결과가 누락되거나 중복됐습니다.")
                files = {f.name: base._file(f)["sha256"] for f in entries[0].iterdir()}
                _require({"report.xlsx", "report.json"} <= files.keys(), "보고서가 누락됐습니다.")
                raw = json.loads((entries[0] / "report.json").read_bytes())
                item, converted = base._fingerprint(raw, project)
                report = item["report"]
                _require(report["version"] == __version__ and report["project_sha256"] == project["config"]["sha256"],
                         "실행 결과의 버전 또는 실행 설정 지문이 다릅니다.")
                if report["source"]["converted"]:
                    _require(files.get("converted.xlsx") == converted, "변환 사본의 지문이 다릅니다.")
                else:
                    _require(converted == project["source"]["sha256"], "XLSX 지문이 다릅니다.")
                if any(c["outlines"] for c in report["cad"]):
                    _require("overlay.png" in files, "검수 그림이 누락됐습니다.")
                report["project_sha256"] = baseline[2][i]["config"]["sha256"]
                _same(baseline[3][i]["report"], report, f"{path.stem}번 등록 결과 대비")
                if reports:
                    _same(reports[0][i], report, f"{path.stem}번 반복 실행")
                current.append(report)
                attempts.append(dict(attempt=attempt, case=path.stem, status="completed",
                                     issues=report["issue_count"], files=files))
            reports.append(current)
    return attempts, reports


def collect(private, output, *, from_version=None, target=None):
    runtime = _runtime()
    _require(target in (None, runtime["kind"]), "요청한 실행 환경이 아닙니다. 압축 해제판의 runtime 실행기를 확인하세요.")
    baseline = _checked(private, from_version)
    with _new(private, output) as work:
        _run(private, work, baseline)
        attempts, _ = _inspect(work, private, baseline)
        _require(runtime == _runtime(), "실행 중 프로그램이 변경됐습니다.")
        record = dict(format="KPG-preflight-execution/1", created=datetime.now(timezone.utc).isoformat(),
                      baseline_sha256=baseline[0], from_version=from_version or __version__,
                      runtime=runtime, skipped=0, failed=0, completed=20, attempts=attempts)
        data = json.dumps(record, ensure_ascii=False, allow_nan=False, indent=2).encode()
        (work / "run.json").write_bytes(data)
        (work / "run.sha256").write_bytes((hashlib.sha256(data).hexdigest() + "\n").encode())
    return record


def _evidence(path, kind, private, baseline, from_version):
    record, checksum = path / "run.json", path / "run.sha256"
    _require(not any(p.is_symlink() for p in (path, record, checksum))
             and record.is_file() and checksum.is_file(), "수집 기록 또는 지문이 없습니다.")
    data = record.read_bytes()
    _require(checksum.read_bytes() == (hashlib.sha256(data).hexdigest() + "\n").encode(),
             "수집 기록의 지문이 다릅니다.")
    info = json.loads(data)
    _require(info["format"] == "KPG-preflight-execution/1" and info["baseline_sha256"] == baseline[0]
             and info["from_version"] == (from_version or __version__), "수집 기록의 기준판이 다릅니다.")
    runtime = info["runtime"]
    _require(runtime["kind"] == kind and runtime["version"] == __version__
             and runtime["code_sha256"] == _runtime()["code_sha256"]
             and _SHA.fullmatch(runtime["executable_sha256"]), "실행 환경 또는 프로그램 판본이 다릅니다.")
    if kind == "windows":
        _require(runtime["os"] == "nt" and runtime["platform"] == "win32"
                 and _SHA.fullmatch(runtime["launcher_sha256"]), "Windows 압축 해제판 실행 기록이 필요합니다.")
    _require(all(type(info[k]) is int for k in ("completed", "skipped", "failed"))
             and info["completed"] == 20 and info["skipped"] == info["failed"] == 0,
             "건너뜀·실패 없이 열 건을 두 번씩 실행해야 합니다.")
    attempts, reports = _inspect(path, private, baseline)
    _require(len(attempts) == 20 and base._digest(info["attempts"]) == base._digest(attempts),
             "실행 상태 또는 개별 결과의 지문이 다릅니다.")
    return reports


def finish(private, development, windows, *, from_version=None):
    baseline = _checked(private, from_version)
    _require(development.resolve() != windows.resolve(), "개발판과 Windows 압축 해제판의 별도 기록이 필요합니다.")
    dev = _evidence(development, "development", private, baseline, from_version)
    win = _evidence(windows, "windows", private, baseline, from_version)
    for first in dev:
        for second in win:
            for i, (a, b) in enumerate(zip(first, second, strict=True), 1):
                _same(a, b, f"개발판과 Windows {i:02d}번")
    _require(_baseline(private)[0] == baseline[0], "종료 판정 중 기준 파일이 바뀌었습니다.")
    return baseline[0]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("transfer", "revise", "collect", "finish"):
        sub = commands.add_parser(command)
        sub.add_argument("--private", default=os.getenv("KPG_PREFLIGHT_PRIVATE", ""))
        if command == "finish":
            sub.add_argument("--development", type=Path, required=True)
            sub.add_argument("--windows", type=Path, required=True)
        else:
            sub.add_argument("--output", type=Path, required=True)
        if command in ("collect", "finish"):
            sub.add_argument("--from-version")
        if command == "collect":
            sub.add_argument("--target", choices=["development", "windows"])
        if command == "revise":
            sub.add_argument("--reason", required=True)
            sub.add_argument("--reviewer", required=True)
    args = parser.parse_args(argv)
    try:
        _require(args.private.strip(), "--private 또는 KPG_PREFLIGHT_PRIVATE에 등록 폴더를 지정하세요.")
        private = Path(args.private).absolute()
        if args.command == "collect":
            data = collect(private, args.output, from_version=args.from_version, target=args.target)
            print(f"{data['runtime']['kind']} 검수 수집 완료  10건 x 2회. 종료 판정은 finish에서 확인하세요.")
        else:
            if args.command == "finish":
                digest = finish(private, args.development, args.windows, from_version=args.from_version)
                print("두 실행 환경의 회귀 종료 조건 충족. 검수 보류 사유와 납품 승인 여부는 별도입니다.")
            elif args.command == "transfer":
                digest = transfer(private, args.output)
            else:
                digest = revise(private, args.output, args.reason, args.reviewer)
            print(f"{args.command} 기준 SHA-256 {digest}")
    except InputError as exc:
        print(f"회귀 판정 실패 - {exc}".encode(sys.stdout.encoding or "utf-8", "replace").decode(sys.stdout.encoding or "utf-8"))
        return 1
    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
        print("회귀 판정 실패 - 기준 파일, 실행 기록, 경로 및 접근 권한을 확인하세요.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
