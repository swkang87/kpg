"""도면에 찍힌 실측점과 반올림 전 대조값을 원자료에서 확인한다."""
import json
from types import SimpleNamespace

import ezdxf
import numpy as np
import pytest
import yaml

from conftest import csv_rows
from kpg.cad_sheets import _overlays
from kpg.config import InputError
from kpg.field_tasks import execute
from kpg.sections import Probe, Section
from test_sections import Job, make_cloud, write_measured


def test_unrounded_review_including_missing_off_sheet_and_limits(tmp_path):
    section = Section("A", 0., (0., 0.), (1., 0.), 5., 5.)
    probes = [Probe(str(i), 0., 0., 50., section=section, offset=float(i), result={"dh_m": dh})
              for i, dh in enumerate([.03, -.03, -.030001, None, .04])]
    probes[-1].section = None
    stats = {}
    overlays = _overlays(tmp_path, probes, [SimpleNamespace(section=section)], [section], .03, stats)
    assert [p[2] for p in overlays["A"]] == ["KPG_MEASURED", "KPG_MEASURED", "KPG_OVER", "KPG_NO_DH"]
    assert stats["exceeded"] == 2 and stats["missing"] == 1 and stats["measured_on_sheet"] == 4
    rows = csv_rows(tmp_path / "height_review.csv")
    assert rows[2]["review"] == "초과" and float(rows[2]["dh_m"]) == -.030001
    assert rows[-1]["sheet_layer"] == "" and rows[-1]["review"] == "초과"
    assert rows[3]["review"] == "미산정" and rows[3]["dh_m"] == ""


def test_cad_job_uses_field_yaml_and_isolated_overrides(tmp_path):
    job = Job(tmp_path)
    from examples.make_demo import write_laz
    e, n, h = make_cloud(np.random.default_rng(7))
    write_laz(tmp_path / "지면.laz", 5187, e, n, h, np.full(len(e), 2, dtype=np.uint8))
    job.cfg["pointcloud"]["file"] = "지면.laz"
    write_measured(job, shift=.07)
    source = tmp_path / "설정.yaml"
    before = yaml.safe_dump(job.cfg, allow_unicode=True)
    source.write_text(before, encoding="utf8")
    dest = tmp_path / "도면"
    out = execute("cad-sheets", dest, inputs={"source": source},
                  options={"scale": 125, "per_sheet": 2, "interval": 10, "tolerance": .03})
    assert source.read_text(encoding="utf8") == before
    stats = json.loads((out / "task.json").read_text(encoding="utf8"))["summary"]
    assert stats["drawing"]["section_scale"] == 125 and stats["drawing"]["per_sheet"] == 2
    assert stats["stations"] == 6 and stats["exceeded"] > 0
    assert stats["vertical_reference"] is None
    assert any(row["code"] == "height_reference" for row in csv_rows(out / "diagnostics.csv"))
    assert len(stats["input_files"]) == 4
    sheet = ezdxf.readfile(out / "section_sheets.dxf")
    assert not sheet.audit().errors
    circles = sheet.modelspace().query('CIRCLE[layer=="KPG_OVER"]')
    rows = [r for r in csv_rows(out / "height_review.csv") if r["review"] == "초과"]
    assert len(circles) == len(rows) == stats["exceeded"]
    assert min(e.dxf.center.x for e in circles) > 42.05 * 1.25
    assert all(float(r["dh_m"]) < -.03 for r in rows)
    assert (out / "cad_preview.txt").exists() and (out / "profile.dxf").exists()
    assert not (tmp_path / "결과").exists()


@pytest.mark.parametrize("measured", [{}, {"vertical_reference": "타원체고"}, {"vertical_reference": " "}])
def test_inconsistent_height_reference_stops_before_comparison(tmp_path, measured):
    src = tmp_path / "현장.yaml"
    data = {"pointcloud": {"vertical_reference": "정표고"}, "measured": dict(measured, file="표.csv")}
    src.write_text(yaml.safe_dump(data), encoding="utf8")
    dest = tmp_path / "도면"
    with pytest.raises(InputError, match="표고 기준"):
        execute("cad-sheets", dest, inputs={"source": src}, options={})
    assert not list(dest.iterdir())


def test_no_comparable_heights_cannot_pass(tmp_path):
    probe = Probe("P", 0., 0., 50., result={"dh_m": None})
    stats = {}
    _overlays(tmp_path, [probe], [], [], .03, stats)
    assert stats["assessment"] == "비교 가능점 없음" and stats["exceeded"] is None


def test_missing_input_leaves_no_drawings(tmp_path):
    src = tmp_path / "자료 없음.yaml"
    src.write_text("sections: {left_m: 2}", encoding="utf8")
    dest = tmp_path / "출력"
    with pytest.raises((OSError, InputError)):
        execute("cad-sheets", dest, inputs={"source": src}, options={})
    assert not list(dest.iterdir())
