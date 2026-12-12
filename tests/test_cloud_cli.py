"""합성 LAS/LAZ로 색인과 원본 행 번호, 검색 결과별 종료 코드를 확인한다."""
import os
from pathlib import Path
import subprocess
import sys

import laspy
import numpy as np
from pyproj import CRS
import pytest

from kpg.__main__ import main
from kpg.report import sha256


def write_cloud(path, epsg=32652):
    cloud = laspy.create(point_format=7, file_version="1.4")
    if epsg:
        cloud.header.add_crs(CRS.from_epsg(epsg))
    cloud.header.scales = np.full(3, 0.001)
    cloud.header.offsets = np.array([500000., 4000000., 0.])
    cloud.x = np.array([500005., 500000.013, 500000.001])
    cloud.y = np.array([4000000., 4000000.037, 4000000.001])
    cloud.z = np.array([10., -12.346, 15.])
    cloud.classification = np.array([2, 6, 1], dtype=np.uint8)
    cloud.write(path)


def test_index_reuse_and_nearest_original_row(tmp_path, capsys):
    source = tmp_path / "합성 점군.laz"
    cache = tmp_path / "색인 폴더"
    write_cloud(source)
    digest = sha256(source)
    command = ["cloud-index", "--cloud", str(source), "--cache-dir", str(cache)]
    assert main(command) == 0
    report = capsys.readouterr()
    assert "색인 생성" in report.out and "3점" in report.out and "페이지" in report.out
    assert "EPSG:32652" in report.out and str(cache) in report.out
    assert "원본 점 번호" not in report.out and not report.err

    query = [*command, "--nearest", "500000.138", "4000000.037", "--radius"]
    assert main([*query, "0.13"]) == 0
    report = capsys.readouterr()
    assert "색인 재사용" in report.out and "원본 점 번호 2 " in report.out
    assert "E=500000.013" in report.out and "N=4000000.037" in report.out
    assert "Z=-12.346" in report.out and "평면 거리 0.125 m" in report.out and "분류 6" in report.out
    assert main([*query, "0.12"]) == 3
    report = capsys.readouterr()
    assert "점이 없습니다" in report.out and "원본 점 번호" not in report.out
    assert sha256(source) == digest


def test_unknown_crs_warns_in_cp949(tmp_path):
    source = tmp_path / "좌표계 없음.las"
    write_cloud(source, epsg=None)
    result = subprocess.run(
        [sys.executable, "-m", "kpg", "cloud-index", "--cloud", str(source),
         "--cache-dir", str(tmp_path / "색인\u2014폴더"), "--nearest", "500005", "4000000", "--radius", ".1"],
        cwd=Path(__file__).resolve().parents[1], env={**os.environ, "PYTHONIOENCODING": "cp949"},
        capture_output=True, encoding="cp949",
    )
    assert result.returncode == 0, result.stderr
    assert "미지정" in result.stderr and "원본 좌표 단위" in result.stderr
    assert "색인\\u2014폴더" in result.stdout
    assert "원본 점 번호 1 " in result.stdout and "평면 거리 0 원본 좌표 단위" in result.stdout


@pytest.mark.parametrize("options", [
    ["--nearest", "1", "2"],
    ["--radius", "1"],
    ["--nearest", "nan", "2", "--radius", "1"],
    ["--nearest", "1", "inf", "--radius", "1"],
    ["--nearest", "1", "2", "--radius", "0"],
    ["--nearest", "1", "2", "--radius", "-1"],
    ["--nearest", "1", "2", "--radius", "nan"],
])
def test_invalid_arguments_stop_before_index(tmp_path, options):
    cache = tmp_path / "cache"
    with pytest.raises(SystemExit) as error:
        main(["cloud-index", "--cloud", str(tmp_path / "missing.las"), "--cache-dir", str(cache), *options])
    assert error.value.code == 2 and not cache.exists()


def test_invalid_source_is_not_a_query_miss(tmp_path, capsys):
    source = tmp_path / "broken.las"
    source.write_bytes(b"broken")
    assert main(["cloud-index", "--cloud", str(source), "--cache-dir", str(tmp_path / "cache")]) == 1
    assert "오류" in capsys.readouterr().err
    assert source.read_bytes() == b"broken"
