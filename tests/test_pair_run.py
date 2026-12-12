"""Docker만 대체하고 실제 입력 검사, 쌍방 검증 및 보고서 생성을 실행한다."""
from concurrent.futures import CancelledError
import json
import shutil
from threading import Event

import pytest

from conftest import csv_rows
from kpg import engine, field_tasks, pair_run
from kpg.config import InputError
from kpg.report import sha256
from test_engine import pair, products
from test_odx_report import PHOTOS, edit, odx_outputs


def data(folder, name="task.json"):
    return json.loads((folder / name).read_text(encoding="utf-8"))


@pytest.fixture
def odx(monkeypatch):
    pytest.importorskip("rasterio")
    monkeypatch.setitem(PHOTOS, "다.jpg", (38.0004, 129.0006, 103.))
    calls = []

    def run(project, options, mode, emit, cancel):
        calls.append((mode, options, project))
        products(project)
        shutil.rmtree(project / "opensfm")
        errors = {"CHK-검사B": dict(x=.06, y=.08, z=-.08)} if mode == "B" else {}
        odx_outputs(project, force_gps=mode == "B", errors=errors)
        edit(project / "opensfm/stats/stats.json", lambda d: d["reconstruction_statistics"].update(has_gcp=True))

    monkeypatch.setattr(engine, "_docker", run)
    return calls


def test_pair_whole_sequence(pair, odx, tmp_path):
    pytest.importorskip("PySide6")
    _, _, source = pair
    before = {p: sha256(p) for root in pair for p in root.rglob("*") if p.is_file()}
    messages = []
    root = pair_run.run_pair(source / "ab_manifest.json", tmp_path / "한글 결과", horizontal=.05,
                             vertical=.08, log=messages.append)
    state = data(root)
    assert state["status"] == "success" and all(h["status"] == "success" for h in state["history"])
    assert messages[0].endswith(str(root))
    assert [h["stage"] for h in state["history"]] == [
        "verify-ab", "process A", "process B", "odx-report A", "odx-report B",
        "quality-report A", "quality-report B", "field-compare"]
    assert [m for m, _, _ in odx] == ["A", "B"]
    assert odx[0][1] == odx[1][1] == dict(quality="high", ground=True, resolution=5., concurrency=4)
    summary = state["summary"]
    for side, other in (("A", "B"), ("B", "A")):
        project = root / summary["projects"][side]
        assert data(project, "process.json")["status"] == "success"
        report = data(root / summary["reports"][side], "odx_report.json")
        assert report["verified"] == str(source) and report["test"] == side
        assert report["log"]["pair"]["project"] == str(root / summary["projects"][other])
        out = root / summary["quality"][side]
        assert (out / "quality.pdf").is_file() and (out / "quality.png").is_file()
        s = data(out)["summary"]
        assert s["project_checked"] and s["paired"] and s["test"] == side
        assert s["horizontal"] == .05 and s["vertical"] == .08
    assert summary["checks"]["A"]["rmse_h_m"] == .12 and summary["checks"]["B"]["rmse_h_m"] == .08
    compare = root / summary["comparison"]
    comparison = data(compare)
    assert comparison["command"] == "field-compare"
    assert comparison["inputs"]["source"]["path"] == str(root / summary["quality"]["A"])
    assert comparison["inputs"]["reference"]["path"] == str(root / summary["quality"]["B"])
    assert (compare / "compare.xlsx").is_file() and (compare / "compare.png").is_file()
    rows = {r["key"]: r["delta"] for r in csv_rows(compare / "compare.csv")}
    assert float(rows["rmse_horizontal_m"]) == pytest.approx(.05)
    assert float(rows["rmse_h_m"]) == pytest.approx(-.04)
    assert before == {p: sha256(p) for root in pair for p in root.rglob("*") if p.is_file()}


def test_refuses_unsafe_paths_or_conditions_before_odx(pair, odx, tmp_path):
    a, b, source = pair
    for folder in (*pair, a / "images", b / "하위"):
        with pytest.raises(InputError, match="입력 안"):
            pair_run.run_pair(source, folder)
    with pytest.raises(InputError, match="ab_manifest"):
        pair_run.run_pair(source / "diagnostics.csv", tmp_path / "검사")
    with pytest.raises(InputError, match="허용 오차"):
        pair_run.run_pair(source, tmp_path / "검사", horizontal=float("nan"))
    assert not odx and not (tmp_path / "검사").exists()


def test_bad_input_on_b_stops_before_a(pair, odx, tmp_path):
    _, b, source = pair
    (b / "images/Thumbs.db").touch()
    output = tmp_path / "실행"
    with pytest.raises(InputError, match="시험 B"):
        pair_run.run_pair(source, output)
    root, = output.iterdir()
    assert not odx and data(root)["status"] == "failed"
    assert data(root)["history"][0]["stage"] == "verify-ab"


@pytest.mark.parametrize("problem", ["cancel", "photo", "record", "wrong-side", "changed-copy", "report-cancel"])
def test_save_completed_stages_on_interruption(problem, pair, odx, tmp_path, monkeypatch):
    a, b, source = pair
    output = tmp_path / "중단 결과"
    stop = Event()
    if problem == "report-cancel":
        def abort(*args, **kw):
            raise CancelledError
        monkeypatch.setattr(field_tasks, "execute", abort)

    def log(msg):
        if msg == "비교시험 process B":
            if problem == "cancel":
                stop.set()
            elif problem == "photo":
                (b / "images/가.JPG").write_bytes(b"bad")
            elif problem == "record":
                with (source / "ab_manifest.json").open("ab") as f:
                    f.write(b" ")
            elif problem == "changed-copy":
                (odx[0][2] / "images/가.JPG").write_bytes(b"bad")
        if msg == "비교시험 odx-report A" and problem == "wrong-side":
            edit(odx[1][2] / "log.json", lambda d: d["options"].update(force_gps=False))

    cancelled = problem in ("cancel", "report-cancel")
    with pytest.raises(engine.Cancelled if cancelled else InputError):
        pair_run.run_pair(source, output, cancel=stop, log=log)
    root, = output.iterdir()
    state = data(root)
    assert state["status"] == ("cancelled" if cancelled else "failed")
    assert state["history"][-1]["status"] == state["status"] and state["error"]
    assert state["summary"]["comparison"] is None
    project = root / state["summary"]["projects"]["A"]
    assert (project / engine.CLOUD).is_file() and data(project, "process.json")["status"] == "success"
    if problem in ("photo", "cancel", "record"):
        assert len(odx) == 1 and state["history"][-1]["stage"] == "process B"
    elif problem == "report-cancel":
        assert len(state["summary"]["reports"]) == 2
    else:
        assert len(odx) == 2 and state["history"][-1]["stage"] == "odx-report A"
        if problem == "wrong-side":
            assert list(root.rglob("diagnostics.csv"))
