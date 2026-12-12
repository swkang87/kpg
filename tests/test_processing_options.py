"""예비 처리 옵션이 실제 Docker 인수와 실행 기록 양쪽에 반영되는지 확인한다."""
import pytest

from kpg import engine
from kpg.__main__ import main
from kpg.config import InputError
from test_engine import docker, pair, status


def test_cli_preview_options(site, docker):
    pytest.importorskip("rasterio")
    folder = site.base / "예비"
    command = ["process", "--photos", str(site.photos), "--output", str(folder)]
    assert main(command + ["--resolution", "nan"]) == 1 and not docker
    assert main(command + ["--resolution", "8", "--no-ground", "--concurrency", "3"]) == 0
    info = status(next(folder.iterdir()))
    assert info["resolution"] == 8 and not info["ground"] and info["concurrency"] == 3


@pytest.mark.parametrize("options", [
    {},
    dict(quality="medium", ground=False, resolution=2.5, concurrency=2),
    dict(ground=False, resolution=1, concurrency=8),
    dict(resolution=50, concurrency=1),
])
def test_raw_settings(site, docker, options):
    pytest.importorskip("rasterio")
    project = engine.process(site.photos, site.base / "결과", **options)
    expected = dict(quality="high", ground=True, resolution=5.0, concurrency=4)
    expected.update(options)
    info = status(project)
    assert {key: info[key] for key in expected} == expected
    cmd, = docker
    assert ("--pc-classify" in cmd) is expected["ground"]
    assert cmd[cmd.index("--pc-quality") + 1] == expected["quality"]
    assert float(cmd[cmd.index("--orthophoto-resolution") + 1]) == expected["resolution"]
    assert cmd[cmd.index("--max-concurrency") + 1] == str(expected["concurrency"])
    assert f"OMP_NUM_THREADS={expected['concurrency']}" in cmd[:cmd.index(engine.IMAGE)]
    assert "OPENBLAS_NUM_THREADS=1" in cmd and "--skip-3dmodel" in cmd
    log = (project / "process.log").read_text(encoding="utf-8")
    assert ("지면 분류 사용" if expected["ground"] else "지면 분류 해제") in log


@pytest.mark.parametrize("option, invalid", [
    ("quality", ["ultra", None]),
    ("ground", [0, 1, "false", None]),
    ("resolution", [True, "5", None, 0.99, 50.01, float("nan"), float("inf")]),
    ("concurrency", [True, 2.0, "4", 0, 9]),
])
def test_invalid_settings_stop_before_staging(site, docker, option, invalid):
    output = site.base / "결과"
    for value in invalid:
        with pytest.raises(InputError):
            engine.process(site.photos, output, **{option: value})
    assert not docker and not output.exists()


def test_no_overriding_verified_settings(site, pair, docker):
    a, b, verified = pair
    output = site.base / "결과"
    for side, folder in (("A", a), ("B", b)):
        for change in (dict(quality="medium"), dict(ground=False), dict(resolution=5.1), dict(concurrency=3)):
            with pytest.raises(InputError, match="A/B"):
                engine.process(folder / "images", output, side=side, verified=verified, **change)
    assert not docker and not output.exists()
