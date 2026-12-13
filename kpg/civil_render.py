"""도면의 종이 좌표를 인쇄용 PDF와 PNG로 출력한다. 데스크톱의 Qt 앱과 분리한다."""
from concurrent.futures import CancelledError
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile

from .civil_sheets_layout import MAX_PAGES, PAPERS
from .config import InputError


PAPER = {size: key for key, size in PAPERS.items()}
PDF = "civil_sheets.pdf"
SECTION_PDF = "sheets.pdf"
CHECK = "print_check.csv"


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("도면 인쇄 파일 작성을 중단했습니다")


def _sheet(name, width, height, lines, texts, *, section=False):
    pattern = r"sheet-[0-9]{3}" if section else r"(plan|profile|sections)_[0-9]{3}"
    if not isinstance(name, str) or not re.fullmatch(pattern, name):
        raise InputError("도면별 파일 이름을 확인하세요")
    if (width, height) not in PAPER:
        raise InputError(f"{name}의 종이는 A3, A2, A1 가로형만 지원합니다")
    if not lines or not texts:
        raise InputError(f"{name}에 인쇄할 선 또는 문자가 없습니다")
    if any(len(pts) < 2 for _, pts in lines):
        raise InputError(f"{name}의 선마다 꼭짓점이 두 개 이상 있어야 합니다")
    if len(texts) > 10_000 or sum(len(pts)-1 for _, pts in lines) > 100_000:
        raise InputError(f"{name}에 선분 10만 개 또는 문자 1만 개를 초과했습니다. 범위를 나눠 주세요")
    return dict(name=name, width=width, height=height, lines=lines, texts=texts)


def _worker(data, target, cancel):
    # QGuiApplication을 주 스레드에서 한 번만 생성한다. 이미 실행 중인 앱의 글꼴과 이벤트를 건드리지 않는다.
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONIOENCODING": "utf-8"}
    env.pop("PYTHONPATH", None)
    command = [sys.executable, "-B", "-X", "utf8", "-m", "kpg.civil_render_qt", str(target)]
    with subprocess.Popen(command, stdin=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          cwd=Path(__file__).resolve().parents[1], env=env,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as worker:
        try:
            while True:
                _check(cancel)
                try:
                    result, error = worker.communicate(timeout=.15)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if worker.poll() is None:
                worker.kill()
                worker.communicate()
        if worker.returncode or not result.strip().isdigit():
            detail = error.decode("utf-8", errors="replace").strip()[-600:]
            raise InputError("도면을 인쇄 파일로 작성하지 못했습니다. " + detail)
        return int(result.strip())


def render(pages, folder: Path, cancel=None, *, section_weights=None):
    """입력은 DXF와 같은 선·문자 목록이다. 별도 폴더에서 전 페이지가 완성된 후에만 공개한다."""
    _check(cancel)
    pdf = PDF if section_weights is None else SECTION_PDF
    if not folder.is_dir() or folder.is_symlink():
        raise InputError("도면을 저장할 일반 결과 폴더가 필요합니다")
    folder = folder.resolve()
    with TemporaryDirectory(dir=folder, prefix=".print-") as temp:
        stage = Path(temp)
        images = []
        # 한 장씩 직렬화해야 전체 도면 묶음을 메모리에 중복 적재하지 않는다.
        with TemporaryFile(dir=stage) as data:
            data.write(json.dumps(section_weights).encode("utf-8") + b"\n")
            for p in pages:
                _check(cancel)
                if len(images) >= MAX_PAGES:
                    raise InputError(f"인쇄할 도면은 1~{MAX_PAGES}장이어야 합니다")
                try:
                    record = _sheet(p.name, p.width, p.height, p.lines, p.texts,
                                    section=section_weights is not None)
                    line = json.dumps(record, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
                except InputError:
                    raise
                except (TypeError, ValueError, OverflowError) as exc:
                    raise InputError("인쇄 도면에 올바르지 않은 좌표나 문자가 있습니다") from exc
                data.write(line + b"\n")
                images.append(p.name + ".png")
            if not images:
                raise InputError(f"인쇄할 도면은 1~{MAX_PAGES}장이어야 합니다")
            if len(set(images)) != len(images):
                raise InputError("도면의 파일 이름이 중복되었습니다")
            outputs = [pdf, CHECK, *images]
            for key in outputs:
                if (folder/key).exists() or (folder/key).is_symlink():
                    raise InputError(f"기존 도면 결과를 덮어쓸 수 없습니다. {key}")
            data.seek(0)
            count = _worker(data, stage, cancel)
        _check(cancel)
        outputs.extend(f"check_{key}" for key in images if (stage / f"check_{key}").is_file())
        for key in outputs:
            path = stage / key
            if (folder/key).exists() or (folder/key).is_symlink():
                raise InputError(f"기존 도면 결과를 덮어쓸 수 없습니다. {key}")
            if not path.is_file() or path.is_symlink() or not path.stat().st_size:
                raise InputError(f"인쇄 결과가 누락되었습니다. {key}")
        with (stage / pdf).open("rb") as file:
            file.seek(max(0, (stage / pdf).stat().st_size-128))
            if b"%%EOF" not in file.read():
                raise InputError("PDF가 끝까지 저장되지 않았습니다. 저장 공간을 확인하세요")
        for key in outputs:
            (stage / key).rename(folder / key)
    return dict(pdf=pdf, preview=images[0], print_check=CHECK, print_warnings=count)
