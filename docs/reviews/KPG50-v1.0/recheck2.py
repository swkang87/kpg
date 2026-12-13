"""두 번째 검토의 공개 합성 반례. 0.49.0 동작과 별도 검산만 확인한다."""
import csv
import json
from math import fsum, isclose, sqrt
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import shapely

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from kpg import design_ground, tin
from kpg.report import sha256, write_csv
from kpg.terrain_select import select

EXAMPLE = ROOT / "examples" / "design"


def read_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def renamed(root):
    """같은 지형에서 원래 이력, 다른 이력, 좌표를 반올림한 사본을 대조한다."""
    design = json.loads((EXAMPLE / "site.json").read_text("utf-8-sig"))
    spec = json.loads((EXAMPLE / "ground.json").read_text("utf-8-sig"))
    design["horizontal_crs"] = spec["survey"]["horizontal_crs"] = "EPSG:5187"
    terrain = root / "tin"
    terrain.mkdir()
    tin.build(EXAMPLE / "site_points.csv", terrain, datum=design["vertical_datum"], max_edge=15, max_slope=70)
    design["terrain"] = select(terrain, "pre_demo", "합성", "미보완 원판 고정")
    (root / "site.json").write_text(json.dumps(design), encoding="utf-8")
    spec["patches"] = []
    survey = root / "ground_survey.csv"
    rows = [dict(r, observation_id="OBS-" + r["id"]) for r in read_rows(EXAMPLE / survey.name)
            if r["role"] != "patch"]
    original = dict(rows[0], id="G07", observation_id="OBS-G07", role="gcp",
                    e_m="17.001", n_m="7", z_m="50.031")
    renamed_point = dict(original, id="G99", observation_id="OBS-G99", role="check")

    def run(folder, observations):
        spec["observation_history"] = dict(path=folder, initialize=not (root / folder).exists())
        path = root / "ground.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        write_csv(survey, list(observations[0]), observations)
        _, result = design_ground.run(path, root)
        assert result["transfer_ready"] and result["status"] == "검토 가능"
        return next(s["valid"] for s in result["surfaces"]
                    if s["stage"] == "지면 분류 후" and s["surface"] == "포장")

    assert run("registered", [*rows, original]) == 3
    before = sha256(survey)
    changed = [renamed_point, *reversed(rows)]
    try:
        run("registered", changed)
    except ValueError as error:
        assert "동일 관측" in str(error)
        print("50-1F 기존 이력, 개명·재정렬, 동일 좌표 → 거부")
    else:
        raise AssertionError("기존 이력에서 정확히 같은 관측의 용도 변경이 허용됨")
    assert sha256(survey) != before
    assert run("new", changed) == 4
    print("50-1F 새 이력, 개명·재정렬, 동일 좌표 → 검토 가능, 포장 3 → 4점")
    assert run("registered", [dict(renamed_point, e_m="17.00"), *changed[1:]]) == 4
    print("50-1F 기존 이력, 개명·재정렬, 동쪽 좌표 1 mm 반올림 → 검토 가능, 포장 3 → 4점")


def influence(root):
    """지면 분류 후와 보완 후의 오차를 같은 세 점에서 재계산하고 공유 변도 확인한다."""
    folder, report = design_ground.run(EXAMPLE / "ground.json", root)
    edit, = report["edits"]
    changed = set(edit["faces"])
    assert edit["target_id"] == "P34" and isclose(edit["delta_m"], -0.12)
    spec = json.loads((EXAMPLE / "site.json").read_text("utf-8-sig"))["terrain"]
    nodes = tin._csv(EXAMPLE / spec["path"], tin.MAX_NODES, None)
    mesh = design_ground._mesh(nodes, spec)
    polygons = shapely.polygons(mesh.xyz[mesh.triangles, :2])

    def covers(e, n):
        point = shapely.Point(e, n)
        return {i for i, polygon in enumerate(polygons, 1) if polygon.covers(point) and mesh.accepted[i-1]}

    observations = read_rows(folder / "observations.csv")
    for stage, expected in [("지면 분류 후", [74, 60, 70]), ("보완 후", [-10, -24, -14])]:
        checks = sorted((r for r in observations if r["role"] == "check" and r["surface"] == "초지"
                         and r["stage"] == stage), key=lambda r: r["id"])
        assert [r["id"] for r in checks] == ["C01", "C02", "C03"]
        for row, delta in zip(checks, expected, strict=True):
            assert isclose(float(row["delta_m"]), delta / 1000, abs_tol=1e-10)
        rmse = sqrt(fsum((v / 1000) ** 2 for v in expected) / len(expected))
        stats = next(s for s in report["surfaces"] if s["surface"] == "초지" and s["stage"] == stage)
        assert isclose(stats["rmse_m"], rmse, abs_tol=1e-10)
        hit = [covers(float(p["e_m"]), float(p["n_m"])) & changed for p in checks]
        assert all(hit) and len(hit[-1]) == 2
        print(f"50-5D {stage} 초지 RMSE {rmse:.6f} m, 보완 대상 면 위 3점 / 밖 0점")
    # 영향 면과 인접한 일반 면이 만나는 외곽 변의 중점은 위치 분류와 높이 변화가 다르다.
    edge = covers(25, 5)
    assert len(edge) == 2 and len(edge & changed) == 1
    print("50-5D C03은 보완 면 두 개의 공유 변, (25, 5)는 보완 면과 일반 면의 경계")


def coverage():
    """원표 기준 수량 비중 예제의 손계산 대조. 실제 과업 기준은 설정하지 않는다."""
    # 연장, 원표 절토, 원표 성토, 비교 가능 여부. 사전등록한 두 구간을 모두 분모에 둔다.
    rows = [(95, 90, 0, True), (5, 60, 0, False)]
    ratios = []
    for field in range(3):
        registered = sum(row[field] for row in rows)
        compared = sum(row[field] for row in rows if row[-1])
        ratios.append(compared / registered if registered else None)
    assert ratios == [0.95, 0.6, None]
    length, cut, _ = ratios
    assert length >= 0.95 > cut
    print(f"50-6B 비교 연장 {length:.0%}, 원표 절토 {cut:.0%}, 제외 {rows[1][1]} ㎥, 원표 성토 0은 비율 없음")


if __name__ == "__main__":
    for case in (renamed, influence):
        with TemporaryDirectory() as tmp:
            case(Path(tmp))
    coverage()
