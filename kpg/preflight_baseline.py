"""비공개 검수 기준을 단계별로 고정하고 두 번의 독립 실행을 대조한다."""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from . import __version__
from .config import InputError
from .report import sha256 as file_sha256


def _file(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise InputError("기준 파일이 없거나 일반 파일이 아닙니다")
    path = path.resolve()
    return dict(path=str(path), sha256=file_sha256(path), size=path.stat().st_size)


def _paths(private, name):
    folder = private.parent / "baseline"
    return folder / f"{name}.json", folder / f"{name}.sha256"


def _require_new(private, *names):
    if any(os.path.lexists(p) for name in names for p in _paths(private, name)):
        raise InputError("이미 등록된 기준입니다. 새 검증 폴더를 사용하세요")


def _publish(private, name, **items):
    """마지막에 지문을 기록한다. 불완전한 기록은 재사용하거나 교체하지 않는다."""
    path, checksum = _paths(private, name)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise InputError("기준 폴더를 링크로 지정할 수 없습니다")
    data = dict(format=f"KPG-preflight-{name}/1",
                created=datetime.now(timezone.utc).isoformat(), version=__version__, **items)
    raw = (json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode()
    digest = sha256(raw).hexdigest()
    for target, content in [(path, raw), (checksum, (digest + "\n").encode())]:
        with target.open("xb") as stream:
            stream.write(content)
        target.chmod(0o400)
    return digest


def _read(private, name):
    path, checksum = _paths(private, name)
    if path.parent.is_symlink() or any(p.is_symlink() or not p.is_file() for p in (path, checksum)):
        raise InputError(f"{name} 기준 파일 또는 지문이 없습니다")
    raw = path.read_bytes()
    digest = sha256(raw).hexdigest()
    if checksum.read_bytes() != (digest + "\n").encode():
        raise InputError(f"{name} 기준 파일 지문이 다릅니다")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("format") != f"KPG-preflight-{name}/1":
        raise InputError("지원하지 않는 기준 형식입니다")
    return digest, data


def freeze(private: Path, originals, references):
    """검수 전 원본과 종전 대조표를 바이트 그대로 읽어 지문만 보관한다."""
    _require_new(private, "inputs", "projects", "results")
    sources = [_file(p) for p in originals]
    tables = [_file(p) for p in references]
    if not sources or not tables or len({f["path"] for f in sources + tables}) != len(sources + tables):
        raise InputError("원본과 대조표를 각각 중복 없이 지정하세요")
    return _publish(private, "inputs", originals=sources, references=tables)


def _projects(private):
    return [private / f"{i:02d}.json" for i in range(1, 11)]


def _linked(project, item):
    source = _file(project.parent / item["source"])
    if "source_sha256" in item and item["source_sha256"] != source["sha256"]:
        raise InputError(f"{project.stem}번 설정의 입력 지문이 실제 파일과 다릅니다")
    return source


def _snapshot(private):
    digest, inputs = _read(private, "inputs")
    for group in ("originals", "references"):
        for index, item in enumerate(inputs[group], 1):
            if _file(Path(item["path"])) != item:
                raise InputError(f"{group} {index}번 파일이 바뀌었습니다")
    allowed = {item["sha256"] for item in inputs["originals"]}
    projects = []
    for project in _projects(private):
        config = _file(project)
        data = json.loads(project.read_text(encoding="utf-8-sig"))
        try:
            source = _linked(project, data)
            cad = [_linked(project, d) for d in data.get("cad", [])]
            frozen = {}
            if "frozen" in data:
                folder = private / data["frozen"]
                if folder.is_symlink() or not folder.is_dir():
                    raise InputError(f"{project.stem}번 변환 기준 폴더를 확인하세요")
                frozen = {name: _file(folder / name) for name in ("converted.xlsx", "meta.json")}
        except (TypeError, KeyError, AttributeError) as exc:
            raise InputError(f"{project.stem}번 프로젝트의 원표와 도면 설정을 확인하세요") from exc
        if source["sha256"] not in allowed:
            raise InputError(f"{project.stem}번 원표가 최초 원본과 일치하지 않습니다")
        projects.append(dict(config=config, source=source, cad=cad, frozen=frozen))
    if len({p["source"]["sha256"] for p in projects}) != len(projects):
        raise InputError("프로젝트 사이에 원표가 중복됩니다")
    return dict(inputs_sha256=digest, projects=projects)


def register(private: Path):
    _require_new(private, "projects", "results")
    return _publish(private, "projects", **_snapshot(private))


def verify(private: Path):
    digest, fixed = _read(private, "projects")
    current = _snapshot(private)
    if current["inputs_sha256"] != fixed["inputs_sha256"]:
        raise InputError("최초 원본 기준이 바뀌었습니다")
    if current["projects"] != fixed["projects"]:
        raise InputError("프로젝트 설정 또는 연결된 입력이 바뀌었습니다")
    if any(os.path.lexists(p) for p in _paths(private, "results")):
        _results(private, digest)
    return digest


def _digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True,
                     allow_nan=False, separators=(",", ":")).encode()
    return sha256(raw).hexdigest()


def _results(private, digest):
    saved = _read(private, "results")[1]
    if saved["projects_sha256"] != digest:
        raise InputError("저장된 결과의 프로젝트 기준이 다릅니다")
    reports = saved["reports"]
    if (len(reports) != len(_projects(private))
            or any(_digest(item["report"]) != item["report_sha256"] for item in reports)):
        raise InputError("저장된 보고서가 누락되거나 바뀌었습니다")
    return reports


def _fingerprint(report, project):
    """변환본의 ZIP 내부 시각만 달라져도 바뀌는 지문 한 개만 비교에서 뺀다."""
    source = dict(report["source"])
    if source["source_sha256"] != project["source"]["sha256"]:
        raise InputError("검수 보고서의 원표 지문이 등록 기준과 다릅니다")
    converted = source.pop("xlsx_sha256")
    if project.get("frozen") and converted != project["frozen"]["converted.xlsx"]["sha256"]:
        raise InputError("검수 보고서가 고정한 변환본과 다릅니다")
    clean = dict(report, source=source)
    if not isinstance(clean.get("issues"), list):
        raise InputError("보고서의 보류 사유 목록이 없습니다")
    return dict(report_sha256=_digest(clean), report=clean), converted


def _compare(first, second, label, numbers):
    if len(first) != len(second):
        raise InputError("결과 개수가 다릅니다")
    for i in numbers:
        before, after = first[i - 1], second[i - 1]
        if before["report"]["issues"] != after["report"]["issues"]:
            raise InputError(f"{label} {i:02d}번 보류 사유가 다릅니다")
        if before["report_sha256"] != after["report_sha256"]:
            raise InputError(f"{label} {i:02d}번 검수 결과가 다릅니다")


def _run_one(path, parent, project):
    from .preflight import run

    parent.mkdir()
    folder, report = run(path, parent)
    if not folder.resolve().is_relative_to(parent.resolve()):
        raise InputError("검수 출력이 독립된 결과 폴더 밖에 있습니다")
    try:
        with ZipFile(folder / "report.xlsx") as book:
            if "xl/workbook.xml" not in book.namelist() or book.testzip() is not None:
                raise InputError("검수 결과 통합문서가 손상됐습니다")
    except (OSError, BadZipFile) as exc:
        raise InputError("검수 결과 통합문서가 없거나 손상됐습니다") from exc
    disk = json.loads((folder / "report.json").read_text(encoding="utf-8-sig"))
    if _digest(disk) != _digest(report):
        raise InputError("저장된 보고서와 반환된 검수 결과가 다릅니다")
    if disk["project_sha256"] != project["config"]["sha256"]:
        raise InputError("검수 결과의 프로젝트 설정 지문이 다릅니다")
    if [c["source_sha256"] for c in disk["cad"]] != [c["sha256"] for c in project["cad"]]:
        raise InputError("검수 대상 도면이 누락되거나 바뀌었습니다")
    if any(c["outlines"] for c in disk["cad"]):
        from PIL import Image
        with Image.open(folder / "overlay.png", formats=["PNG"]) as image:
            image.verify()
    return _fingerprint(disk, project)


def _check_version(private, reports, version):
    if (not version or _read(private, "results")[1]["version"] != version
            or any(item["report"]["version"] != version for item in reports)):
        raise InputError("등록 버전이 다릅니다. 이전 판과 대조하려면 --from-version에 해당 버전을 명시하세요.")


def rerun(private: Path, *, record=False, number=None, from_version=None):
    """입력과 기준을 매회 확인하고 별도의 작업 폴더에서 원표를 다시 검수한다."""
    paths = _projects(private)
    if number is not None and (record or not 1 <= number <= len(paths)):
        raise InputError("최초 등록은 전 건, 개별 검증은 01~10번만 가능합니다")
    numbers = range(1, len(paths) + 1) if number is None else [number]
    if record:
        if from_version is not None:
            raise InputError("등록 시 이전 판 대조를 지정할 수 없습니다")
        _require_new(private, "results")
    digest = verify(private)
    fixed = _read(private, "projects")[1]
    if not record:
        saved = _results(private, digest)
        if from_version is not None:
            _check_version(private, saved, from_version)
            # 대조용 메모리 사본에서만 version 필드를 현재 버전으로 바꾼다.
            for entry in saved:
                entry["report"]["version"] = __version__
                entry["report_sha256"] = _digest(entry["report"])
    passes, conversions = [], []
    for _ in range(2):
        reports, hashes = [None] * len(paths), []
        with TemporaryDirectory(prefix="check-", dir=private.parent) as work:
            for i in numbers:
                path = paths[i - 1]
                result, converted = _run_one(path, Path(work) / path.stem, fixed["projects"][i - 1])
                reports[i - 1] = result
                hashes.append(converted)
        if verify(private) != digest:
            raise InputError("재실행 도중 기준이 바뀌었습니다")
        passes.append(reports)
        conversions.append(hashes)
    _compare(*passes, "두 실행 사이", numbers)
    if record:
        return _publish(private, "results", projects_sha256=digest, reports=passes[0],
                        converted_sha256=conversions)
    _compare(saved, passes[0], "등록 결과 대비", numbers)
    return _digest(passes[0])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("freeze", "register", "verify", "record", "check"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--private", required=True, type=Path)
        if name == "freeze":
            cmd.add_argument("--original", nargs="+", type=Path, required=True)
            cmd.add_argument("--reference", nargs="+", type=Path, required=True)
        if name == "check":
            cmd.add_argument("--from-version")
    args = parser.parse_args(argv)
    try:
        private = args.private.absolute()
        if args.command == "freeze":
            digest = freeze(private, args.original, args.reference)
        elif args.command == "register":
            digest = register(private)
        elif args.command == "verify":
            digest = verify(private)
        else:
            digest = rerun(private, record=args.command == "record",
                           from_version=getattr(args, "from_version", None))
    except InputError as exc:
        encoding = sys.stdout.encoding or "utf-8"
        print(f"기준 검증 실패 - {exc}".encode(encoding, "replace").decode(encoding))
        return 1
    except (OSError, ValueError, TypeError, KeyError):
        print("기준 검증 실패 - 파일 형식, 경로, 접근 권한을 확인하세요")
        return 1
    print(f"{args.command} 완료  SHA-256 {digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
