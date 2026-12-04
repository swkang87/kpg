import csv
from dataclasses import dataclass
from pathlib import Path
import shutil
import struct
from xml.etree import ElementTree as ET

from PIL import Image
import pytest
import yaml

from kpg.__main__ import main

# Ordinary Adobe APP1, inserted into actual JPEG bytes independently of the reader.
NS = "http://www.dji.com/drone-dji/1.0/"
BASIC = dict(GpsLongitude="+129.0", GpsLatitude="+38.0", AbsoluteAltitude="+100.0",
             RelativeAltitude="+12.30", AltitudeType="RtkAlt", RtkFlag="50",
             RtkStdLat="0.012", RtkStdLon="+0.020", RtkStdHgt="0.030",
             GimbalYawDegree="-12.3", ImageSource="WideCamera", SurveyingMode="1", DewarpFlag="0")


def jpeg(path, tags=None, orientation=1, exif=None, mpo=False, size=(128, 96)):
    path.parent.mkdir(parents=True, exist_ok=True)
    info = exif if exif is not None else Image.Exif()
    if orientation is not None:
        info[274] = orientation
    info[272] = "Synthetic camera"
    info[306] = "2025:01:02 03:04:05"
    main_image = Image.new("RGB", size, (80, 100, 110))
    if mpo:  # M4E 원본처럼 본 영상 + 작은 미리보기 영상
        main_image.save(path, format="MPO", exif=info, save_all=True,
                        append_images=[Image.new("RGB", (32, 24), (1, 2, 3))])
    else:
        main_image.save(path, format="JPEG", exif=info)
    if tags is None:
        return
    description = ET.Element("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}Description")
    for k, v in tags.items():
        if v is not None:
            description.set(f"{{{NS}}}{k}", str(v))
    ET.SubElement(description, f"{{{NS}}}GimbalPitchDegree").text = "-89.75"
    ET.SubElement(description, "{urn:other}RtkFlag").text = "999"
    packet = b"http://ns.adobe.com/xap/1.0/\0" + ET.tostring(description, encoding="utf-8")
    raw = path.read_bytes()
    path.write_bytes(raw[:2] + b"\xff\xe1" + struct.pack(">H", len(packet) + 2) + packet + raw[2:])


def lonlat(e, n, crs="EPSG:5187"):
    """투영 좌표 (E, N)의 경위도. 합성 사진을 측량점 근처로 옮길 때 쓴다."""
    from pyproj import Transformer
    lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform(e, n)
    return f"{lon:+.9f}", f"{lat:+.9f}"


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


@dataclass
class Site:
    base: Path
    cfg: dict

    @property
    def photos(self):
        return self.base / "원본 사진"

    @property
    def config(self):
        return self.base / "현장 설정.yaml"

    def save(self):
        self.config.write_text(yaml.safe_dump(self.cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
        return self.config

    def run(self, command, *args, ok=True):
        rc = main([command, "--config", str(self.save()), *map(str, args)])
        assert rc == (0 if ok else 1)
        return sorted((self.base / "결과 폴더" / command).iterdir())[-1]

    def stage(self, candidate):
        staged = self.base / "공통 처리" / "images"
        staged.mkdir(parents=True, exist_ok=True)
        for name in (candidate / "selected_photos.txt").read_text(encoding="utf-8").splitlines():
            shutil.copyfile(self.photos / name, staged / name)
        return staged

    def survey(self, *rows, encoding="cp949"):
        value = "점명,구분,X,Y,H\n" + "\n".join(rows) + "\n"
        (self.base / "측량.csv").write_text(value, encoding=encoding)

    def move_photos(self, e, n):
        """기본 사진 3장을 투영 좌표 (E, N) 위로 다시 만든다."""
        lon, lat = lonlat(e, n)
        for name, flag in (("가.JPG", 50), ("나.jpeg", 50), ("다.jpg", 34)):
            jpeg(self.photos / name, {**BASIC, "RtkFlag": flag, "GpsLongitude": lon, "GpsLatitude": lat})

    def marks(self, *rows):
        (self.base / "마킹.txt").write_text("\n".join(rows) + "\n", encoding="utf-8")


@pytest.fixture
def site(tmp_path):
    base = tmp_path / "한글 시험 현장"
    base.mkdir()
    s = Site(base, {
        "project": {"output_dir": "결과 폴더"},
        "photos": {"dir": "원본 사진"},
        "survey": {"file": "측량.csv", "horizontal_crs": "EPSG:5187", "height_type": "orthometric",
                   "vertical_reference": "합성 기준점 B1", "geoid_model_name": "합성 격자 v1"},
        "marks": {"file": "마킹.txt"},
        "height": {"mode": "geoid_grid", "photo_altitude_is_ellipsoidal": True,
                   "photo_height_evidence": "합성 발생값 h=100 m", "expected_altitude_type": "RtkAlt",
                   "geoid_model_name": "합성 격자 v1", "geoid_grid_file": "합성 격자.txt", "n_sanity_range": [10, 50],
                   "grid_checks": [{"longitude": 129, "latitude": 38, "geoid_n_m": 30, "tolerance_m": 0.001,
                                    "h_ellipsoid_m": 100, "H_orthometric_m": 70}]},
        "rtk": {"non_fixed_policy": "exclude"},
    })
    for name, flag in (("가.JPG", 50), ("나.jpeg", 50), ("다.jpg", 34)):
        jpeg(s.photos / name, {**BASIC, "RtkFlag": flag})
    (base / "합성 격자.txt").write_text("39 130 45\n37 128 15\n39 128 35\n37 130 25\n", encoding="utf-8")
    s.survey("기준A,GCP,600000.1234,200000.2346,71.2345", "검사B,검사점,600010,200020,73")
    s.marks("가.JPG,기준A,63.1234567890,45.01000,0.3456", "가.JPG,검사B,2,2,0.5",
            "나.jpeg,검사B,60,45,0.6", "다.jpg,검사B,125,90,0.7")
    return s
