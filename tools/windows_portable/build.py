"""임베디드 CPython과 실행용 wheel에 Git으로 관리하는 모듈·서식·합성 설계 예제를 넣는다."""
from hashlib import file_digest
from importlib.metadata import distributions
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from zipfile import ZIP_DEFLATED, ZipFile


REPO = Path(__file__).resolve().parents[2]
TOOLS = Path(__file__).resolve().parent
EXAMPLES = ("examples/design/design.json", "examples/design/fieldbook.csv",
            "examples/design/design-v2.json", "examples/design/alignment.json",
            "examples/design/road.json", "examples/design/road_alignment.json",
            "examples/design/road_points.csv", "examples/design/road_detail.json",
            "examples/design/road_edit.json", "examples/design/road_edit_alignment.json",
            "examples/design/road_edit_points.csv", "examples/design/site.json", "examples/design/site_points.csv",
            "examples/design/ledger.json", "examples/design/ledger_next.json",
            "examples/design/trial_road.json", "examples/design/trial_site.json",
            "examples/design/trial_alignment.json", "examples/design/trial_points.csv",
            "examples/design/trial_registry.json", "examples/design/trial_protocol.json",
            "examples/design/trial_reference.csv", "examples/design/trial_time.json",
            "examples/design/pipe.json", "examples/design/coverage.json", "examples/design/coverage_points.csv",
            "examples/design/reconcile.json", "examples/design/audit_road.csv", "examples/design/ground.json", "examples/design/ground_survey.csv")
SCHEMAS = ("designcore/schema/design-v1.schema.json", "designcore/schema/design-v2.schema.json",
           "designcore/schema/preflight-v1.schema.json")
REQUIRED = {*EXAMPLES, *SCHEMAS, "designcore/resources/rules.json", "designcore/resources/workbook.json",
            "designcore/resources/ledger.json", "designcore/resources/section_sheet.json",
            "designcore/resources/road_sheets.json",
            "designcore/__init__.py", "kpg/__init__.py", "kpg/__main__.py", "kpg/desktop.py"}


def requirements():
    packages = []
    for file in ("requirements.txt", "requirements-desktop.txt"):
        for line in (REPO / file).read_text(encoding="utf-8").splitlines():
            value = line.partition("#")[0].strip()
            if not value or value == "-r requirements.txt" or re.match(r"^pytest\b", value):
                continue
            if not re.fullmatch(r"[A-Za-z0-9._,\[\]~!=<>-]+", value):
                raise ValueError(f"실행용 패키지 명세를 확인하세요. {value}")
            packages.append(value)
    return packages


def sources():
    """중첩 모듈의 상대 경로를 보존한다. Git 링크, 경로 탈출, Windows 이름 충돌은 거부한다."""
    files = subprocess.check_output(
        ["git", "ls-files", "--stage", "-z", "--", "kpg/*.py", ":(glob)designcore/**/*.py",
         ":(glob)designcore/resources/*.json", *SCHEMAS, *EXAMPLES], cwd=REPO)
    included, folded = set(), set()
    for entry in files.decode("utf-8").split("\0"):
        if not entry:
            continue
        metadata, name = entry.split("\t", 1)
        mode, _, stage = metadata.split()
        path = REPO / name
        allowed = (name in EXAMPLES or name in SCHEMAS
                   or re.fullmatch(r"kpg/[A-Za-z0-9_]+\.py", name)
                   or re.fullmatch(r"designcore/(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*\.py", name, re.ASCII)
                   or re.fullmatch(r"designcore/resources/[A-Za-z0-9_][A-Za-z0-9_.-]*\.json", name))
        if (not allowed or mode not in ("100644", "100755") or stage != "0" or name.casefold() in folded
                or "__pycache__" in name.split("/") or not path.is_file() or path.resolve() != path):
            raise ValueError(f"배포할 모듈 또는 자료를 확인하세요. {name}")
        included.add(name)
        folded.add(name.casefold())
    if missing := REQUIRED - included:
        raise ValueError("배포에 필요한 파일이 빠졌습니다. " + ", ".join(sorted(missing)))
    return sorted(included)


def copy_sources(root):
    if any((root / folder).exists() for folder in ("runtime/kpg", "runtime/designcore", "examples")):
        raise ValueError("기존 패키지 또는 예제가 없는 새 배포 폴더가 필요합니다.")
    for name in sources():
        target = root / name if name in EXAMPLES else root / "runtime" / name
        if target.exists() or target.resolve() != target:
            raise ValueError(f"배포 경로가 이미 사용 중이거나 링크입니다. {name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / name, target)


def command(folder, name, module):
    lines = ["@echo off", "setlocal DisableDelayedExpansion", "set PROJ_NETWORK=OFF",
             f'"%~dp0runtime\\python.exe" -B -X utf8 -m {module} %*', "set result=%errorlevel%"]
    if module == "kpg.desktop":
        lines.append('if not "%result%"=="0" pause')
    lines.append("exit /b %result%")
    (folder / name).write_bytes(("\r\n".join(lines) + "\r\n").encode("ascii"))


def manifest(folder, packages, archive):
    with archive.open("rb") as file:
        sha = file_digest(file, "sha256").hexdigest()
    lines = [f"CPython {os.environ['KPG_CPYTHON_VERSION']} embed-amd64 SHA256 {sha}", "runtime/LICENSE.txt", ""]
    for dist in sorted(distributions(path=[str(packages)]), key=lambda d: d.name.lower()):
        md = dist.metadata
        link = md.get("Home-page") or md.get("Project-URL", "")
        lines.append(f"{dist.name} {dist.version}  {md.get('License-Expression', '')}  {link}")
    (folder / "THIRD-PARTY.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def build(temp):
    root = temp / "portable" / "KPG"
    runtime = root / "runtime"
    packages = runtime / "packages"
    stem = "python%d%d" % sys.version_info[:2]
    if not all((runtime / name).is_file() for name in ("python.exe", "LICENSE.txt", stem + ".zip", stem + "._pth")):
        raise RuntimeError("임베디드 CPython 파일 또는 버전 확인 실패")
    packages.mkdir()
    subprocess.run([sys.executable, "-m", "pip", "--isolated", "install", "--no-compile", "--no-cache-dir",
                    "--only-binary=:all:", "--target", str(packages), *requirements()], check=True)
    # pip이 만드는 도구 실행 파일은 빌드 PC의 python.exe 절대 경로를 참조한다.
    for name in ("bin", "Scripts"):
        scripts = packages / name
        if scripts.is_dir():
            shutil.rmtree(scripts)
    (runtime / (stem + "._pth")).write_text(f"{stem}.zip\n.\npackages\nimport site\n", encoding="ascii")
    copy_sources(root)
    shutil.copyfile(TOOLS / "sitecustomize.py", runtime / "sitecustomize.py")
    shutil.copyfile(REPO / "docs/windows_portable.md", root / "README.txt")
    shutil.copyfile(REPO / "docs/road_mass_drawings.md", root / "도로 도서 안내.txt")
    shutil.copyfile(REPO / "docs/road_mass_time.csv", root / "road_mass_time.csv")
    command(root, "KPG.cmd", "kpg.desktop")
    command(root, "KPG-CLI.cmd", "kpg")
    manifest(root, packages, temp / "python-embed.zip")

    write_archive(root, temp / "KPG-Windows-x64.zip")


def write_archive(root, output):
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=5) as archive:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            key = path.relative_to(root.parent)
            relative = path.relative_to(root)
            if (relative.parts[0].casefold() == "examples" and relative.as_posix() not in EXAMPLES
                    or path.is_symlink() or path.suffix.lower() in (".pyc", ".pyo", ".kpg", ".laz", ".las")
                    or {".git", ".env", "__pycache__", ".pytest_cache", "direct_url.json"}.intersection(key.parts)):
                raise ValueError(f"배포 대상이 아닌 파일이 있습니다. {key}")
            archive.write(path, key)
    print(f"{output.name} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build(Path(os.environ["RUNNER_TEMP"]))
