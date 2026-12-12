"""평면 IP의 정해, 누가거리 경계와 불가능한 접선 배치를 합성 좌표로 검사한다."""
from dataclasses import asdict
import math

import pytest

from designcore.alignment import build_alignment


def ips(*points):
    return [dict(zip(("e_m", "n_m", "radius_m"), point)) for point in points]


def assert_at(line, station, e, n, te, tn, tol=1e-10):
    p = line.at(station)
    assert p.station_m == station
    assert (p.e_m, p.n_m) == pytest.approx((e, n), abs=tol)
    assert (p.tangent_e, p.tangent_n) == pytest.approx((te, tn), abs=1e-12)
    assert (p.right_e, p.right_n) == pytest.approx((tn, -te), abs=1e-12)
    assert math.hypot(p.tangent_e, p.tangent_n) == pytest.approx(1., abs=1e-14)


def test_straight_decimal_collinearity_and_nonzero_start():
    source = ips((-.3, -.4), (0, 0), (.9, 1.2))
    line = build_alignment(source, 100.)
    assert not line.curves and line.start_sta_m == 100. and line.end_sta_m == 102.
    source[1]["e_m"] = 500
    assert_at(line, 100, -.3, -.4, .6, .8)
    assert_at(line, 100.5, 0, 0, .6, .8)
    assert_at(line, 101.5, .6, .8, .6, .8)
    assert_at(line, 102, .9, 1.2, .6, .8)


@pytest.mark.parametrize("sign,direction", [(1, "left"), (-1, "right")])
def test_quarter_circle_with_bc_and_ec_at_the_ends(sign, direction):
    line = build_alignment(ips((0, 0), (40, 0, 40), (40, sign*40)), 75)
    curve, = line.curves
    assert asdict(curve) == dict(ip_index=1, direction=direction, radius_m=40, tangent_length_m=40,
                                 arc_length_m=20*math.pi, bc_m=75, ec_m=75+20*math.pi, angle_deg=90)
    assert line.start_sta_m == curve.bc_m and line.end_sta_m == curve.ec_m
    # 도상의 중심 (0, +/-40)과 반지름으로 계산한 각도별 정해.
    for i in range(21):
        a = math.pi*i/40
        assert_at(line, 75+40*a, 40*math.sin(a), sign*40*(1-math.cos(a)),
                  math.cos(a), sign*math.sin(a))


def test_s_bend_boundaries_distance_and_normal():
    line = build_alignment(ips((-120, 0), (0, 0, 20), (0, 65, 25), (50, 65)), 10)
    a, b = line.curves
    assert [(c.ip_index, c.direction) for c in line.curves] == [(1, "left"), (2, "right")]
    assert (a.bc_m, a.ec_m, b.bc_m, b.ec_m, line.end_sta_m) == pytest.approx(
        (110, 110+10*math.pi, 130+10*math.pi, 130+22.5*math.pi, 155+22.5*math.pi))
    assert_at(line, a.bc_m, -20, 0, 1, 0)
    assert_at(line, a.ec_m, 0, 20, 0, 1)
    assert_at(line, a.ec_m+7, 0, 27, 0, 1)
    assert_at(line, b.bc_m, 0, 40, 0, 1)
    q = math.sqrt(.5)
    assert_at(line, (b.bc_m+b.ec_m)/2, 25*(1-q), 40+25*q, q, q)
    assert_at(line, b.ec_m, 25, 65, 1, 0)
    assert_at(line, line.end_sta_m, 50, 65, 1, 0)
    # 양쪽 극한에서 거리와 단위 접선이 이어진다.
    for station in (a.bc_m, a.ec_m, b.bc_m, b.ec_m):
        p = line.at(station)
        for direction in (-math.inf, math.inf):
            assert_at(line, math.nextafter(station, direction), p.e_m, p.n_m, p.tangent_e, p.tangent_n)


@pytest.mark.parametrize("end_e", [5, -5])
def test_adjacent_arcs_touch_but_do_not_overlap(end_e):
    line = build_alignment(ips((-10, 0), (0, 0, 10), (0, 15, 5), (end_e, 15)))
    a, b = line.curves
    assert a.bc_m == 0 and a.ec_m == b.bc_m and b.ec_m == line.end_sta_m
    assert line.end_sta_m == pytest.approx(7.5*math.pi)
    assert_at(line, b.bc_m, 0, 10, 0, 1)
    assert_at(line, b.ec_m, end_e, 15, end_e/5, 0)


def test_obtuse_angle_in_map_coordinates_and_reverse_stationing():
    e, n = 1300000.125, 5520000.625
    source = ips((e-60, n), (e, n, 10), (e-30, n+40))
    line = build_alignment(source)
    curve, = line.curves
    assert curve.angle_deg == pytest.approx(math.degrees(math.acos(-.6)))
    assert curve.tangent_length_m == pytest.approx(20.)
    assert line.end_sta_m == pytest.approx(70+10*math.acos(-.6))
    assert_at(line, curve.bc_m, e-20, n, 1, 0)
    assert_at(line, curve.ec_m, e-12, n+16, -.6, .8)
    reverse = build_alignment(source[::-1])
    assert reverse.curves[0].direction == "right"
    for i in range(51):
        s = curve.bc_m+curve.arc_length_m*i/50
        p = line.at(s)
        # 원 중심에서 반지름 10 m인 원호. 접선은 반지름과 직교한다.
        de, dn = p.e_m - (e-20), p.n_m - (n+10)
        assert math.hypot(de, dn) == pytest.approx(10., abs=1e-9)
        assert de*p.tangent_e + dn*p.tangent_n == pytest.approx(0., abs=1e-9)
        assert_at(reverse, reverse.end_sta_m-s, p.e_m, p.n_m, -p.tangent_e, -p.tangent_n, tol=2e-9)


def test_small_deflection_keeps_sagitta_for_large_radius():
    # 큰 원의 중심을 직접 빼면 이 높이차가 0이 된다.
    line = build_alignment(ips((-200, 0), (0, 0, 1e10), (200, .000004)))
    c, = line.curves
    assert c.arc_length_m == pytest.approx(200)
    p = line.at((c.bc_m+c.ec_m)/2)
    assert p.n_m == pytest.approx(5e-7, abs=1e-18)


@pytest.mark.parametrize("points", [
    ((0, 0), (10, 0, 10.000001), (10, 20)),
    ((0, 0), (20, 0, 10.000001), (20, 10)),
    ((0, 0), (20, 0, 6), (20, 10, 4.000001), (40, 10)),
    ((0, 0), (20, 0, 6), (20, 10, 4.000001), (0, 10)),
    ((0, 0), (10, 0, 1), (1, .000001)),
])
def test_excessive_tangent_lengths(points):
    with pytest.raises(ValueError, match="접선장"):
        build_alignment(ips(*points))


@pytest.mark.parametrize("points", [
    [], None, "xy", [{}], [[1, 2], [3, 4]], [{"e_m": 0}, {"e_m": 1, "n_m": 1}],
    [dict(e_m=0, n_m=0, r_m=1), dict(e_m=3, n_m=3)],
    ips((0, 0), (0, 0)), ips((0, 0), (1, 1), (1, 1), (2, 2)),
    ips((0, 0), (1, 1, 1), (2, 2)), ips((0, 0), (2, 2, 1), (1, 1)),
    ips((0, 0), (1, 0), (1, 1)), ips((0, 0, 5), (1, 1)), ips((0, 0), (1, 1, 5)),
    ips((0, 0), (1, 0, .1), (1, 1, .1), (0, 0)),
    ips((0, False), (1, 1)), ips(("0", 0), (1, 1)), ips((0, 0), (1, math.nan)),
    ips((0, 0), (1, math.inf)), ips((0, 0), (10**500, 0)), ips((-1e308, 0), (1e308, 0)),
    ips((0, 0), (5e-324, 5e-324)), ips((0, 0), (1, 0, 1e-320), (1, 1)),
    *[ips((0, 0), (1, 0, value), (1, 1)) for value in (0, -1, math.inf, math.nan, None, True, "1")],
])
def test_invalid_ips_are_not_repaired(points):
    with pytest.raises(ValueError):
        build_alignment(points)


@pytest.mark.parametrize("value", [False, "0", None, math.inf, math.nan, -1, 1e30])
def test_invalid_start_or_lost_boundary(value):
    with pytest.raises(ValueError):
        build_alignment(ips((0, 0), (1, 0)), value)


@pytest.mark.parametrize("value", [True, "1", None, math.inf, math.nan, math.nextafter(1, 0),
                                   math.nextafter(2, 3), 10**500])
def test_station_must_be_inside_inclusive_domain(value):
    line = build_alignment(ips((4, 2), (4, 1)), 1)
    with pytest.raises(ValueError, match="측점"):
        line.at(value)
    assert_at(line, 1, 4, 2, 0, -1)
    assert_at(line, 2, 4, 1, 0, -1)
