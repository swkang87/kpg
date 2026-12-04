# 저장소의 실제 M4E 원본으로 확인하는 회귀 검사. 자료가 없으면 건너뛴다.
from pathlib import Path

from PIL import Image
import pytest

from kpg.crs import Plane
from kpg.dji_meta import coordinates, photo_data

SAMPLES = Path(__file__).resolve().parents[1] / "fielddata" / "m4e_samples_20260305"
PHOTOS = sorted(SAMPLES.glob("*.JPG")) if SAMPLES.is_dir() else []


class _NoConfig:
    def section(self, key):
        return {}


@pytest.mark.skipif(len(PHOTOS) != 4, reason="fielddata/m4e_samples_20260305 없음")
def test_real_m4e_originals():
    plane = Plane(_NoConfig())
    positions = []
    for path in PHOTOS:
        with Image.open(path) as image:
            assert image.format == "MPO"          # 본 영상 + 미리보기
        row = photo_data(path)
        assert (row["width"], row["height"], row["camera_model"]) == (5280, 3956, "M4E")
        assert row["missing_dji_tags"] == ""
        assert (row["RtkFlag"], row["AltitudeType"], row["DewarpFlag"], row["ImageSource"]) == (
            "50", "RtkAlt", "0", "WideCamera")
        assert (row["latitude_source"], row["longitude_source"]) == ("XMP", "XMP")
        positions.append(plane.forward(*coordinates(row)))
    # 2026-12-04 확인값(EPSG:5187). 연속 촬영 간격 약 9 m.
    e0, n0 = positions[0]
    assert abs(e0 - 191164.16) < 0.01 and abs(n0 - 288383.81) < 0.01
    assert all(8 < b[0] - a[0] < 10 for a, b in zip(positions, positions[1:]))
