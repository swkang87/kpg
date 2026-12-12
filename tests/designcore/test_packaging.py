"""배포 원본 제한, 중첩 모듈 경로와 압축 해제 후 설계 결과 대조를 합성 자료로 확인한다."""
import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from tools.windows_portable import build, design_smoke


def tracked(name, mode="100644"):
    return f"{mode} {'a'*40} 0\t{name}\0".encode("utf-8")


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # 실제 작업 트리의 인덱스를 건드리지 않고 Git이 추적한 파일 목록을 재현한다.
    project = tmp_path / "소스"
    items = []
    names = sorted(build.REQUIRED | {"designcore/section/__init__.py", "designcore/section/model.py",
                                     "designcore/model.py", "designcore/resources/sample-v1.json"})
    for name in [*names, "examples/design/field.csv", "examples/private.py", "designcore/resources/untracked.json"]:
        path = project / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"synthetic": name}), encoding="utf-8")
        if name in names:
            items.append(tracked(name))

    def git(args, cwd):
        assert cwd == project and args[:4] == ["git", "ls-files", "--stage", "-z"]
        assert ":(glob)designcore/**/*.py" in args and ":(glob)designcore/resources/*.json" in args
        assert {s for s in args if s.startswith("examples/")} == set(build.EXAMPLES)
        return b"".join(items)

    monkeypatch.setattr(build, "REPO", project)
    monkeypatch.setattr(build.subprocess, "check_output", git)
    return project, items, names


def test_portable_contents_and_resources(repo, tmp_path, monkeypatch):
    project, _, names = repo
    root = tmp_path / "준비" / "KPG"
    build.copy_sources(root)
    package = tmp_path / "windows.zip"
    build.write_archive(root, package)
    unpack = tmp_path / "설치 없이 실행"
    with ZipFile(package) as archive:
        assert archive.testzip() is None
        assert sorted(archive.namelist()) == sorted(("KPG/" if name.startswith("examples/") else "KPG/runtime/")
                                                   + name for name in names)
        archive.extractall(unpack)
    root = unpack / "KPG"
    monkeypatch.setattr(design_smoke, "files", lambda module: root / "runtime" / module)
    design_smoke.check_assets(project, root)
    (root / "runtime/designcore/resources/rules.json").write_text("{}", encoding="utf-8")
    with pytest.raises(RuntimeError, match="rules.json"):
        design_smoke.check_assets(project, root)
    (root / "examples/design/private.csv").write_bytes(b"private")
    with pytest.raises(ValueError, match="private.csv"):
        build.write_archive(root, tmp_path / "rejected.zip")


@pytest.mark.parametrize("name", [*build.EXAMPLES, build.SCHEMA,
                                  "designcore/resources/rules.json", "designcore/resources/workbook.json"])
def test_missing_tracked_asset(repo, name):
    _, items, _ = repo
    items.remove(tracked(name))
    with pytest.raises(ValueError, match="빠졌습니다"):
        build.sources()


@pytest.mark.parametrize("name", ["examples/other.py", "designcore/../kpg/desktop.py", "designcore/upper/data.json",
                                  "designcore/__pycache__/model.py", "C:/x.py", "designcore/MODEL.py"])
def test_invalid_paths_and_case_collisions(repo, name):
    project, items, _ = repo
    if name == "designcore/MODEL.py":
        (project / name).touch()
    items.append(tracked(name))
    with pytest.raises(ValueError, match="배포할"):
        build.sources()


def test_git_link_rejected_even_if_checked_out_as_text(repo):
    _, items, _ = repo
    name = build.EXAMPLES[0]
    items[items.index(tracked(name))] = tracked(name, "120000")
    with pytest.raises(ValueError, match="배포할"):
        build.sources()


def test_compare_checks_full_result_and_formulas(tmp_path, monkeypatch):
    openpyxl = pytest.importorskip("openpyxl")
    repo, root = tmp_path / "repo", tmp_path / "압축 푼 곳" / "KPG"
    reference = {"rows": ["0", "10 직전", "10 직후"], "quantity_complete": True,
                 "cut_m3": 20, "fill_m3": 0, "warnings": ["확인"]}
    actual = dict(reference)
    formula = "=1+1"

    def run(args, *, cwd, env, check):
        assert check and args[-6:-1] == ["kpg", "design-run", "--project", "examples/design/design.json", "--output"]
        if cwd == repo:
            assert args[0] == "source" and "-s" in args
            assert list(map(Path, env["PYTHONPATH"].split(os.pathsep))) == [repo, root / "runtime/packages",
                                                                         root / "runtime"]
        else:
            assert cwd == root and args[0] == "portable" and "-I" in args and "PYTHONPATH" not in env
        folder = args[-1] / "design-run-0001"
        folder.mkdir(parents=True)
        record = reference if cwd == repo else actual
        (folder / "result.json").write_text(json.dumps(record), encoding="utf-8")
        book = openpyxl.Workbook()
        book.active["B2"] = "=1+1" if cwd == repo else formula
        book.save(folder / "earthwork.xlsx")

    monkeypatch.setattr(design_smoke.subprocess, "run", run)
    design_smoke.compare(repo, root, tmp_path / "일치", "source", "portable")
    actual["warnings"] = []
    with pytest.raises(RuntimeError, match="다릅니다"):
        design_smoke.compare(repo, root, tmp_path / "경고 변경", "source", "portable")
    actual.update(reference)
    formula = "=1+2"
    with pytest.raises(RuntimeError, match="다릅니다"):
        design_smoke.compare(repo, root, tmp_path / "수식 변경", "source", "portable")
    formula = 2
    with pytest.raises(RuntimeError, match="수식이 없습니다"):
        design_smoke.compare(repo, root, tmp_path / "정적 수치", "source", "portable")
