"""순차 현장 작업. 이전 폴더는 읽기만 하며 성공한 결과는 원본·조건·성과품 대조 후 재사용한다."""
from concurrent.futures import CancelledError
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from uuid import uuid4

import yaml

from . import __version__
from .cloud_index import hash_file
from .config import Config, InputError, string
from .evidence import fingerprint, read_record, regular, verify_result
from .field_tasks import TASKS, _unique, execute

PLAN = "KPG-batch-plan-1"
RECORD = "KPG-batch-1"
SUCCESS = {"success", "reused"}


class _PlanLoader(yaml.SafeLoader):
    def construct_mapping(self, node, deep=False):
        return _unique(self.construct_pairs(node, deep=deep))


def _ref(value):
    name, sep, file = value[1:].partition("/")
    if not name or (sep and (file in ("", ".", "..") or any(c in file for c in "/\\:"))):
        raise InputError(f"이전 결과는 @작업명 또는 @작업명/파일명으로 지정하세요. {value}")
    return name, file


def validate(jobs, base=None):
    if not isinstance(jobs, list) or not 1 <= len(jobs) <= 500:
        raise InputError("한 번에 1~500개 작업을 지정하세요")
    base = Path(base or Path.cwd())
    result, names = [], set()
    for i, job in enumerate(jobs, 1):
        if not isinstance(job, dict) or set(job) - {"command", "name", "inputs", "options"}:
            raise InputError(f"{i}번째 작업에 알 수 없는 항목이 있습니다")
        name = string(job.get("name"), "작업 이름").strip()
        command = string(job.get("command"), "작업 종류")
        if name in names or len(name) > 80 or not name.isprintable() or any(c in name for c in "@/\\"):
            raise InputError(f"중복되거나 잘못된 작업 이름입니다. {name}")
        if command not in TASKS:
            raise InputError(f"지원하지 않는 작업입니다. {command}")
        task = TASKS[command]
        raw, options = job.get("inputs"), job.get("options", {})
        if (not isinstance(raw, dict) or set(raw) - {s.key for s in task.sources}
                or not isinstance(options, dict) or set(options) - task.options.keys()):
            raise InputError(f"{name} 입력 또는 조건을 확인하세요")
        inputs = {}
        for s in task.sources:
            value = raw.get(s.key)
            if s.optional and value in (None, ""):
                continue
            if isinstance(value, Path):
                value = str(value)
            value = string(value, f"{name} {s.label}")
            if not value.isprintable():
                raise InputError(f"{name} 입력 경로를 확인하세요")
            if value.startswith("@"):
                other, file = _ref(value)
                if other not in names or bool(file) != bool(s.pattern):
                    raise InputError(f"{name} 작업에서 앞선 결과를 참조할 수 없습니다. {value}")
                inputs[s.key] = value
            else:
                inputs[s.key] = str((base / value).absolute())
        params = {k: spec.validate(options.get(k, spec.default)) for k, spec in task.options.items()}
        result.append(dict(name=name, command=command, inputs=inputs, options=params))
        names.add(name)
    return result


def load_plan(path):
    path = Path(path)
    if regular(path).stat().st_size > 4 * 1024**2:
        raise InputError("일괄 작업 설정 파일이 너무 큽니다")
    try:
        data = yaml.load(path.read_text(encoding="utf-8-sig"), Loader=_PlanLoader)
    except (yaml.YAMLError, TypeError, RecursionError) as exc:
        raise InputError("일괄 작업 YAML 형식을 확인하세요") from exc
    if not isinstance(data, dict) or set(data) != {"format", "jobs"} or data["format"] != PLAN:
        raise InputError("일괄 작업 설정 형식이 맞지 않습니다")
    return validate(data["jobs"], path.absolute().parent)


def save_plan(path, jobs):
    path = Path(path).absolute()
    rows = validate(jobs)
    for row in rows:
        for key, value in row["inputs"].items():
            if not value.startswith("@"):
                try:
                    row["inputs"][key] = Path(os.path.relpath(value, path.parent)).as_posix()
                except ValueError:  # Windows의 서로 다른 드라이브
                    pass
    raw = yaml.safe_dump(dict(format=PLAN, jobs=rows), allow_unicode=True, sort_keys=False)
    with path.open("x", encoding="utf-8") as stream:
        stream.write(raw)
    return path


def read_batch(folder):
    data = read_record(Path(folder) / "batch.json")
    if (data.get("format") != RECORD or not isinstance(data.get("items"), list)
            or not all(isinstance(i, dict) for i in data["items"])):
        raise InputError("일괄 작업 실행 기록을 확인하세요")
    if data.pop("checksum", "") != fingerprint(data):
        raise InputError("일괄 작업 기록이 바뀌었습니다")
    plan = validate(data.get("jobs"))
    if (data.get("status") not in ("running", "completed", "failed", "cancelled")
            or len(plan) != len(data["items"])):
        raise InputError("일괄 작업과 실행 항목 수 또는 상태가 다릅니다")
    for row, item in zip(plan, data["items"], strict=True):
        if (any(item.get(k) != row[k] for k in ("name", "command"))
                or item.get("status") not in ("pending", "running", "success", "failed", "cancelled", "reused")
                or not isinstance(item.get("error"), str)
                or (item["status"] in SUCCESS and not isinstance(item.get("result"), str))
                or (item["status"] not in SUCCESS and item.get("result") is not None)):
            raise InputError(f"잘못된 일괄 작업 기록입니다. {row['name']}")
    return data


def previous_plan(folder):
    return validate(read_batch(folder).get("jobs"))


def _input_files(command, key, path):
    """주 입력과 계산에 함께 사용하는 부속 자료를 찾는다."""
    if path.is_symlink() or not path.exists():
        raise InputError(f"원본 경로를 확인하세요. {path}")
    if path.is_file():
        yield path
        if command == "cad-sheets":
            cfg = Config.load(path)
            for group in ("pointcloud", "centerline", "measured"):
                if cfg.section(group).get("file"):
                    yield cfg.file(group, "file")
        elif command == "tin" and key == "plan" and path.name == "surface.json":
            if read_record(path).get("format") == "KPG-surface-1":
                record = verify_result(path.parent)
                yield path.parent / "task.json"
                for name in record["artifacts"]:
                    if name != path.name:
                        yield path.parent / name
        elif (command in ("earthwork", "landform", "elevation-change") or
              (command == "tin" and key == "source" and path.suffix.lower() in (".tif", ".tiff")) or
              (command == "surface-edit" and key != "plan")):
            # 월드 파일(.tfw 등)과 마스크 등 GDAL이 실제로 읽는 보조 파일도 재사용 조건에 넣는다.
            import rasterio
            with rasterio.Env(GTIFF_REPORT_COMPD_CS=True), rasterio.open(path, driver="GTiff") as src:
                extras = {Path(f) for f in src.files}
            extras.update(Path(str(path) + ext) for ext in (".msk", ".aux.xml", ".ovr"))
            for side in sorted(extras - {path}):
                if side.exists():
                    yield side
    elif command == "photo-quality":
        from .photo_quality import photo_files
        yield from photo_files(path)
    elif command == "camera-audit":
        from .camera_audit import _inputs
        yield from _inputs(path.resolve())
    elif command == "coverage":
        from .coverage import _inputs
        for item in _inputs(path.resolve()):
            if item.is_dir():
                yield from (p for p in item.iterdir() if p.suffix.lower() in (".jpg", ".jpeg") and p.is_file())
            else:
                yield item
    elif command == "quality-report" and key == "project":
        for rel in ("log.json", "gcp_list.txt", "geo.txt", "opensfm/config.yaml",
                    "opensfm/ground_control_points.json", "opensfm/stats/stats.json",
                    "opensfm/reference_lla.json", "opensfm/reconstruction.json"):
            if (path / rel).exists():
                yield path / rel
        for sub in ("images", "opensfm/exif"):
            if (path / sub).is_dir():
                yield from (p for p in (path / sub).iterdir() if p.is_file())
    else:
        yield from (p for p in path.iterdir() if p.is_file())


def _signature(command, inputs, options, cancel):
    files = {}
    if command == "coverage":
        files["images"] = (inputs["source"] / "images").is_dir()
    for key, path in inputs.items():
        if command in ("road-features", "civil-sheets", "volume-methods") and path.is_dir():
            # 기록에는 각 성과의 해시가 들어 있다. 추가 메모는 재실행 조건에서 제외한다.
            record = verify_result(path, cancel)
            if not record.get("record_sha256"):
                raise InputError("성과 해시가 있는 결과를 다시 만드세요")
            files[str(path / "task.json")] = record["record_sha256"]
            continue
        for f in _input_files(command, key, path):
            regular(f)
            files[str(f)] = hash_file(f, cancel)
    return fingerprint(dict(version=__version__, command=command, options=options, files=files,
                            inputs={k: str(p) for k, p in inputs.items()}))


def _resolve(value, completed):
    if not value.startswith("@"):
        return Path(value)
    name, file = _ref(value)
    if name not in completed:
        raise InputError(f"앞선 작업에 성공한 결과가 없습니다. {name}")
    folder, artifacts = completed[name]
    if file and file not in artifacts:
        raise InputError(f"앞선 작업의 성과품에 없는 파일입니다. {value}")
    return folder / file if file else folder


def _reuse(old, signature, cancel):
    if old.get("signature") != signature or old.get("status") not in SUCCESS:
        return None
    try:
        folder = Path(old["result"])
        record = verify_result(folder, cancel)
        if record.get("record_sha256") and record["record_sha256"] == old.get("digest"):
            return folder, record
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def run_batch(jobs, output, *, keep_going=False, resume=None, cancel=None, log=print, progress=None):
    jobs = validate(jobs)
    out = Path(output).resolve()
    for row in jobs:
        for value in row["inputs"].values():
            if not value.startswith("@") and out.is_relative_to(Path(value).resolve()):
                raise InputError("결과 폴더를 입력 밖에 지정하세요")
    previous = {}
    if resume is not None:
        old = read_batch(resume)
        previous = {item["name"]: item for item in old["items"]}
        if out.is_relative_to(Path(resume).resolve()):
            raise InputError("이전 일괄 작업 폴더 외부에 새 결과를 저장하세요")
    now = datetime.now(timezone.utc)
    folder = out / f"batch-{now:%Y%m%d-%H%M%S}-{uuid4().hex[:8]}"
    folder.mkdir(parents=True)
    items = [dict(name=row["name"], command=row["command"], status="pending", result=None, error="")
             for row in jobs]
    data = dict(format=RECORD, version=__version__, utc=now.isoformat(), status="running",
                jobs=jobs, keep_going=keep_going, items=items)

    def checkpoint():
        tmp = folder / "batch.tmp"
        raw = json.dumps(dict(data, checksum=fingerprint(data)), ensure_ascii=False, indent=2, allow_nan=False)
        tmp.write_text(raw + "\n", encoding="utf-8")
        tmp.replace(folder / "batch.json")
        if progress:
            progress(folder, deepcopy(data))

    completed = {}
    log(f"일괄 작업 폴더 {folder}")
    checkpoint()
    for i, (row, item) in enumerate(zip(jobs, items, strict=True), 1):
        name, cmd = row["name"], row["command"]
        log(f"[{i}/{len(jobs)}] {name}   {TASKS[cmd].title}")
        item["status"] = "running"
        checkpoint()
        try:
            if cancel and cancel.is_set():
                raise CancelledError
            inputs = {k: _resolve(value, completed) for k, value in row["inputs"].items()}
            signature = _signature(cmd, inputs, row["options"], cancel)
            hit = _reuse(previous.get(name, {}), signature, cancel)
            if hit is None:
                path = execute(cmd, folder, inputs=inputs, options=row["options"], cancel=cancel)
                record = read_record(path / "task.json")
            else:
                path, record = hit
            completed[name] = (path, record["artifacts"])
            item.update(status="reused" if hit else "success", signature=signature,
                        result=str(path), digest=record["record_sha256"])
            log(("확인 후 재사용" if hit else "완료") + f"   {path}")
        except (CancelledError, KeyboardInterrupt):
            item["status"] = data["status"] = "cancelled"
            log("사용자가 일괄 처리를 중단했습니다")
            break
        except Exception as exc:
            # 실행기나 외부 파일 형식에 따른 오류도 해당 항목에 남긴다.
            item.update(status="failed", error=str(exc)[:2000] or type(exc).__name__)
            log(f"실패   {name}   {item['error']}")
            if not keep_going:
                break
        checkpoint()
    if data["status"] != "cancelled":
        data["status"] = "completed" if len(completed) == len(items) else "failed"
    checkpoint()
    return folder
