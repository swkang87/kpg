"""합성 점군의 실행 기록, 조건 재사용과 작업 중단을 함께 검증한다."""
from concurrent.futures import CancelledError
from hashlib import sha256
import json
from threading import Event

import pytest

pytest.importorskip("rasterio")
pytest.importorskip("scipy")
pytest.importorskip("contourpy")

from kpg import terrain
from kpg.__main__ import main
from kpg.config import InputError
from kpg.field_tasks import execute, read_preset
from tools.cloud_benchmark import generate


def test_reuse_settings_with_different_source_and_override(tmp_path):
    src = tmp_path / "가.las"
    another = tmp_path / "나.las"
    out = tmp_path / "모델 결과"
    generate(src, 60)
    generate(another, 80)
    argv = ["terrain", "--output", str(out)]
    assert main([*argv, "--source", str(src), "--interval", "0.1", "--resolution", "0.25"]) == 0
    folder, = out.iterdir()
    record = json.loads((folder / "task.json").read_text(encoding="utf8"))
    assert record["inputs"]["source"]["sha256"] == sha256(src.read_bytes()).hexdigest()
    preset = folder / "settings.json"
    assert str(src) not in preset.read_text(encoding="utf8")
    assert read_preset("terrain", preset) == dict(ground_class=2, resolution=.25, interval=.1, gap=0.,
                                                  rough_limit=.08)
    assert main([*argv, "--source", str(another), "--preset", str(preset), "--interval", "0.5"]) == 0
    second, = set(out.iterdir()) - {folder}
    current = json.loads((second / "task.json").read_text(encoding="utf8"))
    assert current["summary"]["points"] == 6400 and current["options"]["resolution"] == .25
    assert current["options"]["interval"] == .5
    assert (folder / "terrain.xml").exists()


@pytest.mark.parametrize("value", [True, 0, -1, "1", 1e6, None, float("nan"), float("inf")])
def test_reject_bad_settings(tmp_path, value):
    p = tmp_path / "settings.json"
    values = dict(ground_class=2, resolution=value, interval=1, gap=0.)
    p.write_text(json.dumps(dict(format="KPG-settings-1", command="terrain", options=values)), encoding="utf8")
    with pytest.raises(InputError):
        read_preset("terrain", p)


def test_unknown_conditions_never_run(tmp_path):
    p = tmp_path / "settings.json"
    p.write_text('{"command": "terrain", "command": "other"}', encoding="utf8")
    with pytest.raises(InputError, match="중복"):
        read_preset("terrain", p)
    with pytest.raises(InputError, match="없는 입력"):
        execute("terrain", tmp_path, inputs={}, options={"bad": 4})


@pytest.mark.parametrize("failure", ["exception", "cancel", "origin"])
def test_partial_results_are_never_published(tmp_path, monkeypatch, failure):
    src = tmp_path / "원본.las"
    generate(src, 12)
    stop = Event()
    out = tmp_path / "결과"
    out.mkdir()
    previous = out / "dtm.tif"
    previous.write_bytes(b"old")

    def build(source, folder, **kwargs):
        (folder / "dtm.tif").write_bytes(b"partial")
        if failure == "exception":
            raise OSError("disk full")
        if failure == "cancel":
            stop.set()
        if failure == "origin":
            source.write_bytes(b"external change")
        return {}

    monkeypatch.setattr(terrain, "build", build)
    error = {"exception": OSError, "cancel": CancelledError, "origin": InputError}[failure]
    with pytest.raises(error):
        execute("terrain", out, inputs={"source": src}, options={}, cancel=stop)
    assert list(out.iterdir()) == [previous] and previous.read_bytes() == b"old"


def test_datum_is_a_site_decision_and_not_portable(tmp_path):
    pytest.importorskip("openpyxl")

    src = tmp_path / "합성.las"
    generate(src, 80)
    a = execute("terrain", tmp_path, inputs={"source": src}, options={})
    inputs = {"source": a / "dtm.tif", "reference": a / "dsm.tif"}
    out = execute("earthwork", tmp_path, inputs=inputs, options={"datum": "합성 표고", "axis": "y"})
    preset = read_preset("earthwork", out / "settings.json")
    assert preset == {"axis": "y", "spacing": 5}
    with pytest.raises(InputError, match="표고 기준"):
        execute("earthwork", tmp_path, inputs=inputs, options=preset)
    with pytest.raises(InputError):
        read_preset("terrain", out / "settings.json")
    assert (out / "earthwork.xlsx").exists()
