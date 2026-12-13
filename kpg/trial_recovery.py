"""현지 이력이 한 건 앞선 경우에만 원본과 분리한 새 사본에서 재계산·접수한다."""
from pathlib import Path
from shutil import copyfile

from . import design_ground, observation_history
from .design_road import _label
from .design_task import _file, _publish, _save
from .evidence import read_record
from .report import sha256
from .trial_register import transaction


def recover(registry, bundle, project, output, reviewer, reason, proofs=None):
    path = _file(Path(project))
    spec = read_record(path)
    cfg = spec.get("observation_history", {})
    if not isinstance(cfg.get("path"), str):
        raise ValueError("복구할 관측 이력 경로가 필요합니다")
    original = path.parent/cfg["path"]
    if original.is_symlink() or Path(output).resolve().is_relative_to(original.resolve()):
        raise ValueError("원본 관측 이력과 복구 폴더를 분리하세요")
    entries = observation_history._load(original)
    with transaction(registry) as book:
        latest = book.latest(bundle)
        count = latest["data"]["sequence"] if latest else 0
        if len(entries) != count+1 or (latest and entries[-2]["sha256"] != latest["data"]["observation"]["sha256"]):
            raise ValueError("대장보다 현지 이력이 정확히 1건 앞선 경우만 복구합니다")
        record = dict(reviewer=_label(reviewer, "복구자"), reason=_label(reason, "복구 사유"),
                      expected=entries[-1]["sha256"], bundle=bundle)

        def build(folder):
            target = folder / "recovered_history"
            target.mkdir()
            for i in range(1, count+1):
                name = f"{i:08}.json"
                copyfile(original / name, target / name)
            spec["observation_history"] = dict(cfg, path=str(target), initialize=not count)
            report = design_ground._run(path, spec, {path: sha256(path)}, folder, (book, bundle, proofs or {}))
            if (report["observation_sha256"] != record["expected"]
                    or observation_history._load(original) != entries
                    or observation_history._load(target) != entries):
                raise ValueError("복구 재계산이 원본 관측과 다릅니다")
            report["input"]["observation_history"] = dict(cfg, path="recovered_history", initialize=False)
            _save(folder / "ground.json", report)
            _save(folder / "recovery.json", record)
            book.add("registry", "recovery", record)
            return report
        return _publish(output, "recovery", build)
