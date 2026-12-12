"""저장·취소·재개·의존성·손상을 합성 지형으로 끝까지 확인한다."""
import json
from pathlib import Path
from threading import Event

import pytest
import yaml

from kpg import batch
from kpg.__main__ import main
from kpg.config import InputError
from kpg.evidence import verify_result
from tools.cloud_benchmark import generate


def terrain(path, name="지형"):
    return dict(name=name, command="terrain", inputs=dict(source=path), options=dict(interval=.5))


def volume(name="물량"):
    return dict(name=name, command="earthwork", inputs=dict(source="@지형/dtm.tif", reference="@지형/dsm.tif"),
                options=dict(datum="합성 기준"))


@pytest.fixture
def cloud(tmp_path):
    path = tmp_path / "점군 자료.las"
    generate(path, 80)
    return path


def test_plan_relative_roundtrip_and_reject_overwrite(tmp_path, cloud):
    plan = tmp_path / "현장.yaml"
    jobs = [terrain(cloud), volume()]
    batch.save_plan(plan, jobs)
    text = plan.read_text(encoding="utf-8")
    assert str(tmp_path) not in text and "@지형/dtm.tif" in text
    assert batch.load_plan(plan) == batch.validate(jobs)
    with pytest.raises(FileExistsError):
        batch.save_plan(plan, jobs)
    plan.write_text(text + "\nformat: KPG-batch-plan-1\n", encoding="utf-8")
    with pytest.raises(InputError, match="중복"):
        batch.load_plan(plan)


@pytest.mark.parametrize("jobs", [[], [volume()], [terrain("a"), terrain("b")],
                                  [dict(terrain("a"), command="arbitrary")],
                                  [dict(terrain("a"), options={"resolution": True})],
                                  [terrain("a"), dict(volume(), options={})],
                                  [terrain("a"), terrain("@지형/../원본.las", "이상")],
                                  [terrain("a"), terrain("@지형/C:파일", "이상")],
                                  [terrain("a"), terrain("@지형", "이상")],
                                  [terrain("a"), terrain("@지형/..", "이상")]])
def test_bad_plan(jobs):
    with pytest.raises(InputError):
        batch.validate(jobs)


def statuses(out):
    return [i["status"] for i in batch.read_batch(out)["items"]]


def test_batch_chaining_resume_and_change_conditions(tmp_path, cloud):
    pytest.importorskip("rasterio")
    jobs = [terrain(cloud), volume(), volume("다른 조건"),
            dict(name="대조", command="field-compare", inputs=dict(source="@물량", reference="@다른 조건"))]
    jobs[2]["options"]["axis"] = "y"
    p = tmp_path / "검토"
    plan = batch.save_plan(tmp_path / "일괄.yaml", jobs)
    assert main(["batch", "--plan", str(plan), "--output", str(p)]) == 0
    first, = p.iterdir()
    assert statuses(first) == ["success"]*4
    items = batch.read_batch(first)["items"]
    assert (Path(items[3]["result"]) / "compare.xlsx").is_file()
    assert main(["batch", "--resume", str(first), "--output", str(p)]) == 0
    second, = set(p.iterdir()) - {first}
    assert statuses(second) == ["reused"]*4
    jobs[2]["options"]["spacing"] = 2
    third = batch.run_batch(jobs, p, resume=second)
    assert statuses(third) == ["reused", "reused", "success", "success"]
    assert statuses(first) == ["success"]*4
    assert batch.previous_plan(third) == batch.validate(jobs)


def test_changed_results_and_originals_are_never_reused(tmp_path, cloud):
    pytest.importorskip("rasterio")
    p = tmp_path / "기록"
    jobs = [terrain(cloud)]
    first = batch.run_batch(jobs, p)
    folder = Path(batch.read_batch(first)["items"][0]["result"])
    verify_result(folder)
    (folder / "dtm.tif").write_bytes(b"changed")
    with pytest.raises(InputError, match="성과품"):
        verify_result(folder)
    second = batch.run_batch(jobs, p, resume=first)
    assert statuses(second) == ["success"]
    assert (folder / "dtm.tif").read_bytes() == b"changed"
    new = tmp_path / "대체.las"
    generate(new, 70)
    new.replace(cloud)
    third = batch.run_batch(jobs, p, resume=second)
    assert statuses(third) == ["success"]
    task = folder / "task.json"
    data = json.loads(task.read_text(encoding="utf-8"))
    data["summary"]["points"] = 999
    task.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(InputError, match="task.json"):
        verify_result(folder)


def test_batch_failure_cancel_and_recovery(tmp_path, cloud):
    pytest.importorskip("rasterio")
    jobs = [terrain(tmp_path / "아직없음.las"), volume(), terrain(cloud, "독립")]
    out = tmp_path / "기록"
    first = batch.run_batch(jobs, out)
    assert statuses(first) == ["failed", "pending", "pending"]
    partial = batch.run_batch(jobs, out, keep_going=True)
    assert statuses(partial) == ["failed", "failed", "success"]
    stop = Event()
    snapshots = []

    def progress(folder, data):
        snapshots.append(data)
        if data["items"][0]["status"] == "success":
            stop.set()

    jobs[0]["inputs"]["source"] = cloud
    part = batch.run_batch(jobs, out, cancel=stop, progress=progress)
    assert statuses(part) == ["success", "cancelled", "pending"]
    assert snapshots[0]["items"][0]["status"] == "pending"
    assert snapshots[-1]["status"] == "cancelled"
    final = batch.run_batch(jobs, out, resume=part)
    assert statuses(final) == ["reused", "success", "success"]
    with pytest.raises(InputError):
        batch.run_batch(jobs, final, resume=final)
    saved = final / "batch.json"
    saved.write_text(saved.read_text(encoding="utf8").replace("reused", "success"), encoding="utf8")
    with pytest.raises(InputError, match="바뀌었습니다"):
        batch.read_batch(final)


def test_cad_files_affect_resume_signature(tmp_path, cloud):
    line = tmp_path / "중심선.csv"
    line.write_text("X,Y\n", encoding="utf-8")
    cfg = tmp_path / "현장.yaml"
    cfg.write_text(yaml.safe_dump(dict(centerline=dict(file=line.name), pointcloud=dict(file=cloud.name))),
                   encoding="utf-8")
    first = batch._signature("cad-sheets", dict(source=cfg), {}, None)
    line.write_text("X,Y\n0,1\n", encoding="utf-8")
    assert batch._signature("cad-sheets", dict(source=cfg), {}, None) != first


def test_invalid_record_and_missing_args_return_nonzero(tmp_path):
    assert main(["batch", "--output", str(tmp_path)]) != 0
    assert main(["pair-run", "--source", str(tmp_path), "--output", str(tmp_path)]) != 0
    assert main(["batch", "--resume", str(tmp_path), "--output", str(tmp_path)]) != 0
    assert not list(tmp_path.iterdir())
