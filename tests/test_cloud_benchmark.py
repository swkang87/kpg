"""대용량 시험 도구는 작은 격자로도 행 경계·좌표·재열기·검색을 재현한다."""
import laspy
import numpy as np
import pytest

from tools import cloud_benchmark as bench


def test_grid_rows_across_chunks(tmp_path, monkeypatch):
    path = tmp_path / "합성 격자.las"
    monkeypatch.setattr(bench, "CHUNK", 35)  # 2행씩 쓰고 마지막에는 1행만 남는다.
    bench.main(["create", str(path), "--side", "17"])
    cloud = laspy.read(path)
    assert cloud.header.parse_crs().to_epsg() == 5187
    assert len(cloud.points) == 17 ** 2
    row, col = np.divmod(np.arange(17 ** 2), 17)
    np.testing.assert_allclose(cloud.x, 200000.013 + col * 0.1, rtol=0, atol=1e-8)
    np.testing.assert_allclose(cloud.y, 600000.037 + row * 0.1, rtol=0, atol=1e-8)
    np.testing.assert_array_equal(cloud.Z[[0, 36]], [12100, 18120])
    np.testing.assert_array_equal(cloud.classification[[0, 36]], [2, 6])
    assert [cloud.red[0], cloud.green[0], cloud.blue[0]] == [144 * 257, 145 * 257, 141 * 257]


def test_grid_never_overwrites_or_leaves_incomplete_files(tmp_path, monkeypatch):
    path = tmp_path / "grid.las"
    path.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        bench.generate(path, 16)
    assert path.read_bytes() == b"existing"

    def fail(*args):
        raise OSError("쓰기 실패")

    other = tmp_path / "other.las"
    monkeypatch.setattr(bench, "_write_grid", fail)
    with pytest.raises(OSError, match="쓰기 실패"):
        bench.generate(other, 16)
    assert not other.exists()


def test_measure_uses_a_fresh_cache_and_keeps_original(tmp_path, capsys):
    path = tmp_path / "자료.las"
    bench.generate(path, 256)
    original = path.read_bytes()
    folders = [bench.measure(path), bench.measure(path)]
    assert all(folder.is_dir() for folder in folders) and folders[0] != folders[1]
    assert "원본 점 번호 32,897" in capsys.readouterr().out
    assert path.read_bytes() == original
