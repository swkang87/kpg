"""52-3. 원본 프로그램의 파일 형식을 가정하지 않는 관측 관계 반례."""
import pytest

from kpg.trial_points import compare

pytestmark = pytest.mark.unit


def records():
    points = [dict(name="A", observation_id="01", axes="xy", xyz=[10, 20, 3])]
    survey = [dict(name="A", observation_id="01", role="gcp", e_m=10, n_m=20, z_m=3),
              dict(name="B", observation_id="02", role="check", e_m=12, n_m=22, z_m=3)]
    marks = [dict(name=n, role=r, axes=a, photo=f"P{i}", reason="")
             for n, r, a, count in (("A", "used", "xy", 7), ("B", "check", "", 4)) for i in range(count)]
    return points, survey, marks


def run(p, s, m, count=1):
    return compare(p, s, m, count, dict(method="nearest", control_m=[.001]*3, survey_m=[.01]*3))


def test_repeated_and_unused():
    p, s, m = records()
    r = run(p, s, m + m)
    assert r["ready"] and r["used"] == 1 and [x["photos"] for x in r["rows"]] == [7, 4]
    s.append(dict(s[0], name="Z", observation_id="other", e_m=99))
    m.append(dict(name="Z", role="unused", axes="", reason="현장 제외 확인", photo=""))
    assert run(p, s, m)["ready"]
    m[-1]["reason"] = ""
    assert not run(p, s, m)["ready"]


@pytest.mark.parametrize("case", list("DEFGHIJ"))
def test_point_conflicts(case):
    p, s, m = records()
    if case == "D":
        s.pop(0)
    elif case == "E":
        s.append(dict(s[0], name="Z", observation_id="other", e_m=99))
    elif case == "F":
        p.append(dict(p[0], name="Z", observation_id="other"))
    elif case == "G":
        p[0]["xyz"][2] += .02
    elif case == "H":
        p[0]["xyz"] = [20, 10, 3]
    elif case == "I":
        s[0]["role"] = "check"
    result = run(p, s, m, 2 if case == "J" else 1)
    assert not result["ready"] and any("52-3"+case in r for r in result["holds"])
    if case == "G":
        assert result["rows"][0]["dz_m"] == pytest.approx(.02)


def test_nearest_rounding_diagonal():
    p, s, m = records()
    p[0]["xyz"] = [10.004, 20.004, 3]
    assert run(p, s, m)["ready"]
    p[0]["xyz"] = [10.008, 20.0, 3]
    assert not run(p, s, m)["ready"]
