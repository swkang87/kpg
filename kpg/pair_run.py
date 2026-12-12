"""검증된 입력으로 두 ODX 처리를 순서대로 실행하고 독립 검사점을 대조한다."""
from concurrent.futures import CancelledError
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

import yaml

from . import __version__, engine, field_tasks
from .cloud_index import hash_file
from .config import Config, InputError
from .evidence import read_record
from .odx_report import EXPECTED_VERSION, odx_report
from .photo_identity import check_names, validate_identity
from .prepare import _DesktopRun
from .report import sha256


FIXED = dict(quality="high", ground=True, resolution=5., concurrency=4)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _inputs(source, output):
    if source.is_file():
        if source.name != "ab_manifest.json" or source.is_symlink():
            raise InputError("verify-ab 실행 폴더 또는 그 안의 ab_manifest.json을 선택하세요")
        source = source.parent
    manifest = read_record(engine._regular(source / "ab_manifest.json"))
    if manifest != engine._manifest(source):
        raise InputError("verify-ab 확인 기록이 변경되었습니다")
    validate_identity(manifest["images"])
    if set(manifest["files"]) != set(engine.INPUT_FILES):
        raise InputError("verify-ab의 GCP·geo 파일 목록을 확인하세요")
    images = {side: engine._images(manifest, side) for side in ("A", "B")}
    if images["A"] == images["B"]:
        raise InputError("A와 B는 별개의 프로젝트여야 합니다")
    if output.resolve() != Path(os.path.abspath(output)):
        raise InputError("링크가 아닌 결과 폴더를 선택하세요")
    for path in (source, Path(manifest["selection"]), Path(manifest["gcp_run"]),
                 images["A"].parent, images["B"].parent):
        if output.resolve().is_relative_to(path.resolve()):
            raise InputError(f"입력 안에 실행 결과를 저장할 수 없습니다. {path}")
    return source.resolve(), images, manifest


def _report(cfg, root, side, project, other, verified, log, cancel):
    run = _DesktopRun(root, "odx-report", cfg, log)
    args = SimpleNamespace(project=project, pair=other, verified=verified)
    try:
        status = odx_report(cfg, run, run.path, args)
        if run.errors:
            row = next(r for r in run.rows if r["level"] == "ERROR")
            raise InputError(f"{side} 검증 오류 {run.errors}건 [{row['code']}] {row['message']}")
        data = json.loads((run.path / "odx_report.json").read_text(encoding="utf-8"))
        if data["test"] != side or data["log"]["pair"]["project"] != str(other):
            raise InputError(f"시험 {side}의 실제 처리 조건이나 짝이 다릅니다")
        if data["log"]["version"] != EXPECTED_VERSION or data["log"]["pc_classify"] is not True:
            raise InputError(f"시험 {side}의 ODX 버전 또는 지면 분류가 고정 조건과 다릅니다")
        run.verify_inputs()
        engine._check_cancel(cancel)
    except BaseException as exc:
        if not run.errors:
            run.error("report_failed", exc)
        raise
    finally:
        run.diagnostics()
    warnings = sum(row["level"] == "WARNING" for row in run.rows)
    run.summary(f"성공: {status} (경고 {warnings}건)")
    return run.path


def run_pair(source: Path, output: Path, *, horizontal=None, vertical=None, cancel=None, log=print) -> Path:
    """새 결과 폴더를 반환한다. 중단되면 마지막 실행 단계와 이미 완성한 결과를 남긴다."""
    engine._check_cancel(cancel)
    limits = dict(horizontal=horizontal, vertical=vertical)
    for key, value in limits.items():
        field_tasks.TASKS["quality-report"].options[key].validate(value)
    verified, images, manifest = _inputs(source, output)
    record = verified / "ab_manifest.json"
    digest = sha256(record)
    output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    root = Path(tempfile.mkdtemp(prefix=f"pair-run-{now:%Y%m%d-%H%M%S}-", dir=output.resolve()))
    summary = dict(projects={}, reports={}, quality={}, comparison=None, counts=manifest["counts"], checks={})
    task = dict(format="KPG-result-1", command="pair-run", version=__version__, utc=now.isoformat(),
                inputs=dict(source=dict(path=str(record), sha256=digest)), options={**FIXED, **limits},
                status="running", history=[], summary=summary)

    def save():
        temp = root / "task.json.tmp"
        temp.write_text(json.dumps(task, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(root / "task.json")

    def check():
        engine._check_cancel(cancel)
        if sha256(engine._regular(record)) != digest:
            raise InputError("실행 도중 verify-ab 확인 기록이 변경되었습니다")

    @contextmanager
    def step(name):
        current = dict(stage=name, status="running", started=_now())
        task["history"].append(current)
        save()
        try:
            log(f"비교시험 {name}")
            check()
            yield
            check()
            current["status"] = "success"
        except BaseException as exc:
            stopped = isinstance(exc, (engine.Cancelled, CancelledError, KeyboardInterrupt))
            task["status"] = current["status"] = "cancelled" if stopped else "failed"
            task["error"] = str(exc) or type(exc).__name__
            if isinstance(exc, CancelledError):
                raise engine.Cancelled("A/B 비교시험을 중단했습니다") from exc
            raise
        finally:
            current["ended"] = _now()
            if task["status"] != "running":
                task["ended"] = current["ended"]
            save()

    def relative(path):
        return path.relative_to(root).as_posix()

    log(f"비교시험 실행 폴더 {root}")
    with step("verify-ab"):
        if engine._manifest(verified) != manifest:
            raise InputError("verify-ab 확인 기록이 변경되었습니다")
        for side, folder in images.items():
            engine.verified_photos(verified, side, preview=True)
            photos = engine.photo_files(folder)
            check_names(photos, manifest["images"])
            if set(folder.iterdir()) != set(photos):
                raise InputError(f"시험 {side}의 images 폴더에는 선정한 JPG만 두세요")
        settings = dict(expected_version=EXPECTED_VERSION, expected_pc_quality="high",
                        expected_feature_quality="high", max_lost_photos=0, bias_warn_m=.5)
        path = root / "odx.yaml"
        path.write_text(yaml.safe_dump(dict(odx=settings, project=dict(output_dir="checks"))), encoding="utf-8")
        cfg = Config.load(path)

    projects, reports, quality = {}, {}, {}
    for side, folder in images.items():
        with step(f"process {side}"):
            projects[side] = engine.process(folder, root / side, verified=verified, side=side, **FIXED,
                                            expected_identity=manifest["images"], log=log, cancel=cancel)
            summary["projects"][side] = relative(projects[side])
    for side, other in (("A", "B"), ("B", "A")):
        with step(f"odx-report {side}"):
            # ODX 실행 뒤에도 사본의 원본 바이트가 동일한지 확인한다.
            photos = engine.photo_files(projects[side] / "images")
            check_names(photos, manifest["images"])
            for photo in photos:
                if hash_file(photo, cancel) != manifest["images"][photo.name]:
                    raise InputError(f"처리 후 시험 {side}의 사진이 변경되었습니다. {photo.name}")
            reports[side] = _report(cfg, root / side, side, projects[side], projects[other], verified, log, cancel)
            summary["reports"][side] = relative(reports[side])
    for side in ("A", "B"):
        with step(f"quality-report {side}"):
            quality[side] = field_tasks.execute("quality-report", root / side, cancel=cancel, options=limits,
                                                inputs=dict(source=reports[side], project=projects[side]))
            summary["quality"][side] = relative(quality[side])
            stats = read_record(quality[side] / "task.json")["summary"]
            summary["checks"][side] = dict(**stats["check"], status=stats["status"], exceeded=stats["exceeded"])
    with step("field-compare"):
        comparison = field_tasks.execute("field-compare", root, cancel=cancel, options={},
                                         inputs=dict(source=quality["A"], reference=quality["B"]))
        summary["comparison"] = relative(comparison)
    task.update(status="success", ended=_now())
    save()
    return root
