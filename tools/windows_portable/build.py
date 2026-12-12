"""검증한 임베디드 CPython에 실행용 wheel과 추적 중인 KPG 모듈만 넣는다."""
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
    files = subprocess.check_output(["git", "ls-files", "-z", "--", "kpg/*.py"], cwd=REPO)
    for name in files.decode("utf-8").split("\0"):
        if name:
            if not re.fullmatch(r"kpg/[A-Za-z0-9_]+\.py", name) or (REPO / name).is_symlink():
                raise ValueError(f"포함할 모듈을 확인하세요. {name}")
            yield REPO / name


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
    (runtime / "kpg").mkdir()
    for file in sources():
        shutil.copyfile(file, runtime / "kpg" / file.name)
    shutil.copyfile(TOOLS / "sitecustomize.py", runtime / "sitecustomize.py")
    shutil.copyfile(REPO / "docs/windows_portable.md", root / "README.txt")
    command(root, "KPG.cmd", "kpg.desktop")
    command(root, "KPG-CLI.cmd", "kpg")
    manifest(root, packages, temp / "python-embed.zip")

    output = temp / "KPG-Windows-x64.zip"
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=5) as archive:
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            key = path.relative_to(root.parent)
            if (path.is_symlink() or path.suffix.lower() in (".pyc", ".pyo", ".kpg", ".laz", ".las")
                    or {".git", ".env", "__pycache__", ".pytest_cache", "direct_url.json"}.intersection(key.parts)):
                raise ValueError(f"배포 대상이 아닌 파일이 있습니다. {key}")
            archive.write(path, key)
    print(f"{output.name} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build(Path(os.environ["RUNNER_TEMP"]))
