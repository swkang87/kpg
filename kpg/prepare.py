"""현장 YAML에서 검증된 A/B 프로젝트와 마킹 미리보기를 만든다."""
import csv
from dataclasses import replace
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace

from pyproj.exceptions import ProjError
import yaml

from .config import Config, InputError, safe_output
from .engine import Cancelled
from .gcp_writer import make_gcp
from .geo_writer import make_geo
from .report import Run, publish
from .verify_ab import verify_ab


class _DesktopRun(Run):
    def __init__(self, root, command, cfg, log):
        super().__init__(root, command, cfg)
        self.log_line = log

    def summary(self, message):
        self.note(message)
        self.log_line(message)

    def record(self, level, code, message, **where):
        super().record(level, code, message, **where)
        if level in ("WARNING", "ERROR"):
            kind = "경고" if level == "WARNING" else "오류"
            name = where.get("image") or where.get("point") or ""
            self.log_line(f"{kind} [{code}] {name} {message}")


def _cancelled(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("비교시험 입력 준비를 중단했습니다")


def _copy_photos(selection, projects, cancel):
    # 선정표의 경로를 그대로 쓰지 않는다. 이번 make-geo가 해시를 확인한 원본만 복사한다.
    root = selection.cfg.file("photos", "dir")
    sources = {p.name: p for p in selection.hashes
               if p.is_relative_to(root) and p.suffix.lower() in (".jpg", ".jpeg")}
    names = (selection.path / "selected_photos.txt").read_text(encoding="utf-8").splitlines()
    if not names or len(set(names)) != len(names) or not set(names) <= sources.keys():
        raise InputError("선정 목록을 원본 사진과 연결할 수 없습니다")
    for project in projects:
        images = project / "images"
        images.mkdir(parents=True)
        for name in names:
            _cancelled(cancel)
            source = sources[name]
            if source.resolve() != source or not source.is_file():
                raise InputError(f"일반 원본 사진 파일이 필요합니다: {source}")
            shutil.copyfile(source, images / name)


def prepare(config: Path, output: Path, *, log=print, cancel=None) -> Path:
    """새 A/B 입력 폴더를 만들고 verify-ab 실행 폴더를 돌려준다."""
    completed = []

    def step(command, action, *, selection=None, processing_dir=None, **options):
        _cancelled(cancel)
        root = safe_output(cfg, command, selection, processing_dir)
        run = _DesktopRun(root, command, cfg, log)
        run.summary(f"{command} 실행 폴더 {run.path}")
        args = SimpleNamespace(selection=selection, processing_dir=processing_dir, **options)
        try:
            with tempfile.TemporaryDirectory(prefix=".work-", dir=run.path) as tmp:
                stage = Path(tmp)
                status = action(cfg, run, stage, args)
                if run.errors:
                    first = next(row for row in run.rows if row["level"] == "ERROR")
                    raise InputError(f"{command} 오류 {run.errors}건 [{first['code']}] {first['message']}")
                run.summary(f"검증 결과 {status}")
                run.verify_inputs()
                if command == "verify-ab":
                    for previous in completed:
                        previous.verify_inputs()
                run.diagnostics()
                _cancelled(cancel)
                publish(run, stage)
        except (OSError, ValueError, csv.Error, ProjError) as exc:
            if not run.errors:
                run.error("cancelled" if isinstance(exc, Cancelled) else "input_error", exc)
            run.diagnostics()
            raise
        completed.append(run)
        return run

    _cancelled(cancel)
    try:
        cfg = Config.load(config)
        output = output.resolve()
        # 두 출력 위치를 각각 원본·설정과 대조하고 서로도 겹치지 않게 한다.
        root = safe_output(cfg, "make-geo", None, output)
        copy_cfg = replace(cfg, data={**cfg.data, "project": {"output_dir": str(output)}})
        safe_output(copy_cfg, "prepare", None, root)
        selection = step("make-geo", make_geo)
        _cancelled(cancel)
        output.mkdir(parents=True, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix="KPG-", dir=output))
        a, b = folder / "A", folder / "B"
        try:
            log(f"선정한 사진을 새 A/B 프로젝트로 복사합니다. {folder}")
            _copy_photos(selection, (a, b), cancel)
            inputs = dict(selection=selection.path, processing_dir=a / "images")
            geo = step("make-geo", make_geo, **inputs)
            gcp = step("make-gcp", make_gcp, preview=True, **inputs)
            for project in (a, b):
                shutil.copyfile(geo.path / "geo.txt", project / "geo.txt")
                shutil.copyfile(gcp.path / "gcp_list.txt", project / "gcp_list.txt")
            verified = step("verify-ab", verify_ab, a=a, b=b, selection=selection.path, gcp_run=gcp.path)
        except Exception:
            # 이번 호출에서 만든 미완성 사본만 정리하고 각 단계의 진단표는 남긴다.
            shutil.rmtree(folder)
            raise
        return verified.path
    except InputError:
        raise
    except (OSError, ValueError, csv.Error, ProjError, yaml.YAMLError) as exc:
        raise InputError(f"비교시험 입력 준비 실패: {exc}") from exc
