"""25~27차 연습용 합성 도로. python -m examples.civil_demo "도로 연습" """
import argparse
import csv
import json
from pathlib import Path
from shutil import copyfile

import numpy as np
import yaml

from .make_demo import write_laz

E, N = 200000, 300000
LENGTH = 60
DATUM = "합성 기준 Z"


def ground(offset, station):
    """차도 횡단 경사 2%, 연석 15 cm, V형 측구 30 cm, 1:2 법면."""
    x = np.abs(offset)
    shoulder = 0.09 - 0.60 * np.maximum(0, 0.5 - abs(x - 4.5)) + 0.5 * np.clip(x - 6, 0, 2)
    return 50 + 0.01 * station + np.where(x < 3, -0.02 * x, shoulder)


def grade(station):
    # 두 직선 계획 구간과 기존 종단이 교차해 절토와 성토가 모두 생긴다.
    return np.interp(station, [0, 30, LENGTH], [49.85, 50.58, 50.49])


def generate(target):
    target = Path(target)
    target.mkdir(parents=True, exist_ok=True)
    if any(target.iterdir()):
        raise ValueError("합성 도로를 만들 빈 폴더를 지정하세요")
    off, s = np.meshgrid(np.arange(-201, 202) / 20, np.arange(-3, LENGTH * 10 + 4) / 10)
    # 한 횡단의 오른쪽 측구를 가려 결측 구간을 건너 연결하지 않는지 시험한다.
    keep = (abs(s - 30) > 0.3) | (abs(off - 4.5) > 0.55)
    off, s = off[keep], s[keep]
    noise = np.random.default_rng(27).normal(0, 0.001, len(s))
    write_laz(target / "도로.laz", 5187, E + off, N + s, ground(off, s) + noise,
              np.full(len(s), 2, dtype=np.uint8))
    (target / "중심선.csv").write_text(f"X,Y\n{N},{E}\n{N+LENGTH},{E}\n", encoding="utf-8")
    cfg = {
        "project": {"output_dir": "결과"},
        "crs": {"horizontal": "EPSG:5187"},
        "pointcloud": {"file": "도로.laz", "crs": "EPSG:5187", "classes": [2], "vertical_reference": DATUM},
        "centerline": {"file": "중심선.csv"},
        "sections": {"interval_m": 5, "left_m": 10, "right_m": 10, "step_m": 0.1,
                     "band_m": 0.15, "max_gap_m": 0.3, "dxf_points": False},
        "profile": {"step_m": 1},
    }
    (target / "도로.yaml").write_text(yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False), encoding="utf-8")
    form = dict(project="합성 도로 60 m 연습", number="DEMO", datum=DATUM,
                plan_scale=400, profile_paper="A2", profile_scale=150, vertical_scale=15)
    (target / "서식.json").write_text(json.dumps(form, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    with (target / "계획고.csv").open("w", encoding="utf-8-sig", newline="") as f:
        rows = csv.writer(f)
        rows.writerow(("station_m", "design_m", "datum"))
        for station in (0, 30, LENGTH):
            rows.writerow((station, grade(station), DATUM))

    # 물량용 두 표면은 결측 없는 수학 모형을 별도 표본화한다. 실측·복원 성과가 아니다.
    xs = [-10, -8, -6, -5, -4.5, -4, -3, -2.9, 0, 2.9, 3, 4, 4.5, 5, 6, 8, 10]
    for name in ("기존", "계획"):
        with (target / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
            rows = csv.writer(f)
            rows.writerow(("id", "e_m", "n_m", "z_m"))
            for y in range(0, LENGTH + 1, 2):
                for i, x in enumerate(xs):
                    z = ground(x, y) if name == "기존" else grade(y) - 0.02 * abs(x) + 0.25 * max(0, abs(x)-6)
                    rows.writerow((f"P{y:02d}_{i:02d}", E+x, N+y, f"{z:.3f}"))
    copyfile(Path(__file__).with_name("civil_batch.yaml"), target / "도로 대기열.yaml")
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="25~27차 합성 도로 연습 자료를 만듭니다")
    parser.add_argument("folder", type=Path, help="비어 있거나 새로 만들 폴더")
    try:
        generate(parser.parse_args().folder)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
