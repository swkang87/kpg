"""원본은 읽기만 하고 구형 Excel 통합문서만 별도 경로에서 변환한다."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile

from .config import InputError
from .report import sha256


# 기존 LibreOffice 프로필의 신뢰 폴더, 확장 기능, 링크 허용 설정을 물려받지 않는다.
_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
 <item oor:path="/org.openoffice.Office.Common/Security/Scripting">
  <prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>
  <prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop>
  <prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop>
  <prop oor:name="DisableActiveContent" oor:op="fuse"><value>true</value></prop>
 </item>
 <item oor:path="/org.openoffice.Office.Calc/Content/Update">
  <prop oor:name="Link" oor:op="fuse"><value>2</value></prop>
 </item>
 <item oor:path="/org.openoffice.Office.Calc/Filter/Import/VBA">
  <prop oor:name="Load" oor:op="fuse"><value>false</value></prop>
  <prop oor:name="Executable" oor:op="fuse"><value>false</value></prop>
  <prop oor:name="Save" oor:op="fuse"><value>false</value></prop>
 </item>
</oor:items>
"""
_MAX_BYTES = 64 * 1024**2
_VERSION = re.compile(r"LibreOffice(?:Dev)? +\d+\.\d+[\d.a-zA-Z-]*")
_CONVERTED = "XLS 변환 사본입니다. 시트 구성, 수식과 저장값이 바뀔 수 있어 원본 대조가 필요합니다."
_LINKS = "외부 연결 정보가 남아 있습니다. 갱신을 허용하지 말고 참조값의 근거를 대조하세요."


def _office():
    if os.name == "nt":
        # Windows의 현재 폴더에서 이름만 일치하는 실행 파일을 고르지 않는다.
        folders = [Path(os.environ[key]) / "LibreOffice" / "program"
                   for key in ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)") if os.environ.get(key)]
        folders.extend(Path(d.strip('"')) for d in os.get_exec_path())
        for directory in folders:
            if directory.is_absolute():
                for name in ("soffice.com", "soffice.exe"):
                    if (directory / name).is_file():
                        return str(directory / name)
    else:
        for name in ("soffice", "libreoffice"):
            tool = shutil.which(name)
            if tool:
                return str(Path(tool).resolve())
    raise InputError("XLS 변환에 LibreOffice Calc가 필요합니다. 설치 경로 또는 PATH를 확인하거나 XLSX를 선택하세요.")


def _run(command, workspace, timeout):
    options = ({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt"
               else {"start_new_session": True})
    # 프로필뿐 아니라 변환 중 임시 파일도 작업이 끝나면 함께 정리한다.
    env = dict(os.environ, TMPDIR=str(workspace), TMP=str(workspace), TEMP=str(workspace))
    with subprocess.Popen(command, cwd=workspace, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **options) as proc:
        try:
            output, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            # soffice 실행기가 따로 시작한 프로세스가 변환 사본을 계속 쓰지 않도록 한다.
            try:
                if os.name == "nt":
                    kill = Path(os.environ["SystemRoot"]) / "System32" / "taskkill.exe"
                    subprocess.run([str(kill), "/PID", str(proc.pid), "/T", "/F"], timeout=5,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                pass  # 실행기가 이미 끝났거나 자식 일괄 종료를 사용할 수 없는 환경
            finally:
                proc.kill()
                proc.wait()
            raise InputError(f"LibreOffice 실행 제한 시간({timeout}초)을 넘었습니다.") from exc
        if proc.returncode:
            raise InputError("LibreOffice가 정상 종료되지 않았습니다. 설치 상태와 문서의 암호화 여부를 확인하세요.")
        return output


def _check_xlsx(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_BYTES:
        raise InputError("XLSX가 없거나 너무 큽니다. 변환 상태와 파일 크기(64 MiB 이하)를 확인하세요.")
    try:
        with ZipFile(path) as book:
            names = [i.filename.lower() for i in book.infolist()]
            if (len(names) > 5000 or sum(i.file_size for i in book.infolist()) > 256 * 1024**2
                    or len(set(names)) != len(names)):
                raise InputError("XLSX 내부 파일이 중복되거나 압축 해제 한도를 초과했습니다.")
            if ("xl/workbook.xml" not in names or "[content_types].xml" not in names
                    or not any(n.startswith("xl/worksheets/") and n.endswith(".xml") for n in names)):
                raise InputError("XLSX에 필요한 통합문서나 시트가 없습니다.")
            if any(n.endswith("vbaproject.bin") or n.startswith("xl/macrosheets/") for n in names):
                raise InputError("매크로가 없는 XLSX를 선택하세요.")
            return any(n.startswith("xl/externallinks/") or n == "xl/connections.xml" for n in names)
    except BadZipFile as exc:
        raise InputError("XLSX 형식이나 암호화 여부를 확인하세요.") from exc


def _convert(source, folder, record):
    target = folder / "converted.xlsx"
    if target.is_symlink() or target.exists():
        raise InputError("기존 converted.xlsx를 덮어쓸 수 없습니다. 새 출력 폴더를 사용하세요.")
    office = _office()
    with TemporaryDirectory(dir=folder, prefix=".kpg-calc-") as temp:
        work = Path(temp).resolve()
        base = [office, "--headless", "--nologo", "--norestore", "--nodefault", "--nofirststartwizard"]
        version = _run([*base, "-env:UserInstallation=" + (work / "version").as_uri(), "--version"],
                       work, 15)
        matched = _VERSION.search(version.decode("utf-8", errors="replace"))
        if not matched:
            raise InputError("LibreOffice 버전을 확인할 수 없습니다. 설치한 Calc의 실행 파일을 확인하세요.")
        profile = work / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(_PROFILE, encoding="utf-8")
        # 변환기에 원본 경로나 임의 파일명을 넘기지 않는다.
        copy = work / "book.xls"
        shutil.copyfile(source, copy)
        if sha256(copy) != record["source_sha256"]:
            raise InputError("복사 중 원본이 바뀌었습니다.")
        _run([*base, "-env:UserInstallation=" + profile.as_uri(), "--infilter=MS Excel 97",
              "--convert-to", "xlsx:Calc Office Open XML", "--outdir", str(work), str(copy)], work, 180)
        result = work / "book.xlsx"
        links = _check_xlsx(result)  # 출력이 없어도 종료 코드가 0일 수 있다.
        if source.is_symlink() or sha256(source) != record["source_sha256"]:
            raise InputError("변환 중 원본이 바뀌었습니다.")
        record.update(converted=True, converter="LibreOffice", converter_version=matched[0],
                      converted_file=target.name, xlsx_sha256=sha256(result))
        record["warnings"].append(_CONVERTED)
        _publish_copy(result, target, record["xlsx_sha256"])
    return target, links


def _publish_copy(result, target, expected):
    # 상위 실행기가 검증을 마친 폴더만 발행한다. 이미 있는 파일은 건드리지 않는다.
    with result.open("rb") as src:
        dest = target.open("xb")
        try:
            with dest:
                shutil.copyfileobj(src, dest)
            if sha256(target) != expected:
                raise InputError("변환 사본의 지문이 일치하지 않습니다.")
        except BaseException:
            target.unlink(missing_ok=True)
            raise


def _inputs(source, folder):
    if source.is_symlink() or not source.is_file() or source.suffix.lower() not in (".xls", ".xlsx"):
        raise InputError("일반 XLS 또는 XLSX 파일을 선택하세요.")
    if folder.is_symlink() or not folder.is_dir():
        raise InputError("변환 결과를 저장할 일반 폴더를 선택하세요.")
    if not 0 < source.stat().st_size <= _MAX_BYTES:
        raise InputError("원표가 비었거나 64 MiB를 초과했습니다.")
    return sha256(source)


def prepare_xlsx(source: Path, folder: Path) -> tuple[Path, dict]:
    """기존 XLSX 또는 새 변환본 경로와 원본·사본의 검토 정보를 반환한다."""
    try:
        source, folder = Path(source), Path(folder)
        digest = _inputs(source, folder)
        fmt = source.suffix.lower()[1:]
        record = dict(source_format=fmt, source_sha256=digest, xlsx_sha256=digest,
                      converted=False, converter=None, converter_version=None, converted_file=None,
                      warnings=[])
        if fmt == "xls":
            path, links = _convert(source, folder, record)
        else:
            path, links = source, _check_xlsx(source)
        if links:
            record["warnings"].append(_LINKS)
        return path, record
    except OSError as exc:
        raise InputError("원표 읽기 또는 LibreOffice 변환에 실패했습니다. 경로와 사용 권한을 확인하세요.") from exc


def freeze_conversion(source: Path, folder: Path) -> dict:
    """사본 등록은 최초 한 번만 한다. 원래 XLSX는 변환 등록이 필요 없다."""
    source, folder = Path(source), Path(folder)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        meta = folder / "meta.json"
        if meta.is_symlink() or meta.exists():
            raise InputError("기존 변환 기록을 덮어쓸 수 없습니다.")
        path, record = prepare_xlsx(source, folder)
        if record["converted"]:
            try:
                with meta.open("x", encoding="utf-8") as dest:
                    json.dump(record, dest, ensure_ascii=False, indent=2)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
        return record
    except OSError as exc:
        raise InputError("변환 사본과 기록을 등록할 수 없습니다. 새 폴더를 사용하세요.") from exc


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise InputError("변환 기록에 중복 항목이 있습니다.")
    return data


def reuse_xlsx(source: Path, folder: Path, frozen: Path) -> tuple[Path, dict]:
    """원본과 고정 사본을 다시 확인한다. 미확인 사본에 대한 재변환은 하지 않는다."""
    source, folder, frozen = Path(source), Path(folder), Path(frozen)
    if source.suffix.lower() == ".xlsx":
        return prepare_xlsx(source, folder)
    try:
        digest = _inputs(source, folder)
        meta = frozen / "meta.json"
        if (frozen.is_symlink() or meta.is_symlink() or not meta.is_file()
                or meta.stat().st_size > 16384):
            raise InputError("일반 폴더에 등록한 변환 기록이 필요합니다.")
        record = json.loads(meta.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        copy = frozen / "converted.xlsx"
        links = _check_xlsx(copy)
        if (not isinstance(record, dict) or record.get("converted") is not True
                or record.get("source_format") != "xls" or record.get("converter") != "LibreOffice"
                or record.get("converted_file") != copy.name
                or not isinstance(record.get("converter_version"), str)
                or not _VERSION.fullmatch(record["converter_version"])
                or record.get("warnings") != ([_CONVERTED, _LINKS] if links else [_CONVERTED])
                or set(record) != {"source_sha256", "xlsx_sha256", "source_format", "converted",
                                   "converter", "converter_version", "converted_file", "warnings"}):
            raise InputError("등록한 변환 기록의 형식과 필수 항목을 확인하세요.")
        if digest != record["source_sha256"] or sha256(copy) != record["xlsx_sha256"]:
            raise InputError("등록된 원표 또는 변환 사본의 SHA-256 지문이 다릅니다.")
        target = folder / copy.name
        _publish_copy(copy, target, record["xlsx_sha256"])
        return target, record
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InputError("변환 기록과 사본을 읽거나 새 사본을 저장할 수 없습니다.") from exc
