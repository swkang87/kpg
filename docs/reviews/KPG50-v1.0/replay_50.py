"""0.49.0 기준 합성 재현. 저장소 루트에서 이 파일을 실행한다."""

import csv
from copy import deepcopy
import json
from math import isclose
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from kpg import __version__, design_ground, tin
from kpg.design_document import Document
from kpg.report import write_csv
from kpg.terrain_select import select

EXAMPLE = ROOT / "examples" / "design"


def history(root):
    """같은 미보완 지형에 관측을 다시 등록한다. 기존 이력은 삭제하지 않는다."""
    mesh = root / "tin"
    mesh.mkdir()
    design = json.loads((EXAMPLE / "site.json").read_text(encoding="utf-8-sig"))
    config = json.loads((EXAMPLE / "ground.json").read_text(encoding="utf-8-sig"))
    design["horizontal_crs"] = config["survey"]["horizontal_crs"] = "EPSG:5187"
    tin.build(EXAMPLE / "site_points.csv", mesh, datum=design["vertical_datum"], max_edge=15, max_slope=70)
    design["terrain"] = select(mesh, "pre_demo", "합성 시험", "보완 전 지형 고정")
    (root / "site.json").write_text(json.dumps(design), encoding="utf-8")
    config["patches"][0]["reason"] = "합성 지반 보완"
    with (EXAMPLE / "ground_survey.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    # G01을 제외해도 북측 표고 대조점 3개가 남게 한다. 지반식은 50 + .001 E + .002 N.
    rows.append(dict(rows[0], id="G07", e_m="17", n_m="7", z_m="50.031", role="ground"))
    for row in rows:
        row["observation_id"] = "OBS-" + row["id"]

    def run(registry, init):
        config["observation_history"] = dict(path=registry, initialize=init)
        project = root / "ground.json"
        project.write_text(json.dumps(config), encoding="utf-8")
        write_csv(root / "ground_survey.csv", list(rows[0]), rows)
        return design_ground.run(project, root)

    _, original = run("history-1", True)
    target = next(row for row in rows if row["id"] == "G01")
    assert target["role"] == "gcp"
    target["role"] = "check"
    try:
        run("history-1", False)
    except ValueError as error:
        assert "최초 관측" in str(error)
        print("50-1A  같은 이력 / G01 gcp → check / 용도 변경 차단")
    else:
        raise AssertionError("동일 관측 ID의 용도 변경을 감지하지 못했습니다.")
    out, other = run("history-2", True)
    with (out / "observations.csv").open(encoding="utf-8-sig") as stream:
        checks = [r for r in csv.DictReader(stream) if r["id"] == "G01" and r["purpose"] == "독립 검증"]
    print(f"50-1B  새 이력 / G01 check 관측 행 {len(checks)}개 / {other['status']} / "
          f"입력 사본 생성 {other['transfer_ready']}")

    def count(record):
        return next(s["valid"] for s in record["surfaces"]
                    if s["surface"] == "포장" and s["stage"] == "지면 분류 후")

    print(f"50-1B  지면 분류 후 / 포장 독립 검증 유효점 {count(original)} → {count(other)}")
    assert (count(original), count(other)) == (3, 4)
    assert {row["stage"] for row in checks} == {"지면 분류 후", "보완 후"}
    assert original["transfer_ready"] and other["transfer_ready"]
    assert other["status"] == "검토 가능"


def projects():
    for kind, item, index, height, expected in [
        ("road", "profile", 1, 30.75, [(199, 247.5), (159.75, 319.5625)]),
        ("site", "blocks", 0, 29.5, [(870, 750), (422.5, 750)]),
    ]:
        doc = Document(EXAMPLE / f"trial_{kind}.json")
        draft = deepcopy(doc.initial)
        draft.project[item][index]["elevation_m"] = height
        for label, state, pair in zip(["원판", "변경판"], [doc.initial, draft], expected, strict=True):
            result = doc.preview(state)
            values = result["cut_m3"], result["fill_m3"]
            assert result["quantity_complete"]
            assert all(isclose(v, e, rel_tol=0, abs_tol=1e-6) for v, e in zip(values, pair))
            print(f"{kind} {label}  절토 {values[0]:.6f}  성토 {values[1]:.6f}  ㎥")


if __name__ == "__main__":
    print("KPG", __version__, "공개 합성 예제")
    with TemporaryDirectory() as temporary:
        history(Path(temporary))
    projects()
