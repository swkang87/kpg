"""평활화된 지반의 일부만 보완한다. 하단·상단의 동일 횡거리를 유지한다."""
import pytest

from designcore.ground_features import apply_features, build_features, clip
from designcore.geometry import profile
from designcore.model import Point, Section


RAW = tuple(Point(x, 0, "TIN", 0, i) for i, x in enumerate([-4, -2, 0, .8, 1.01, 3, 4], 1))
WALL = [[0, None], [1, 0], [1, 2], [2, 2], [3, None]]


def feature(points=WALL, sta=15, **kw):
    return dict(source_id="벽", role="terrain_survey",
                profiles=[dict(station_m=sta, points=points)]) | kw


def test_wall_only_replaces_declared_interval():
    fs = build_features([feature()])
    points, sources = apply_features(RAW, fs, 15, "single")
    assert sources == ("벽",)
    assert [p.offset_m for p in points] == [-4,-2,0,1,1,2,3,4]
    assert [p.elevation_m for p in points] == [0,0,0,0,2,2,0,0]
    assert [p.point_seq for p in points] == list(range(1,9))
    calc, issue = profile(Section("A", "X", 15, "single", "X", points, (RAW[0], RAW[-1])))
    assert not issue and calc.has_step and calc.cut == 3 and calc.fill == 0
    assert apply_features(RAW, fs, 15.0001, "single") == (RAW, ())
    assert apply_features((), fs, 15, "single") == ((), ())


def test_taper_interpolates_upper_and_lower_separately():
    f = feature()
    f["profiles"].append(dict(station_m=25, points=[[0,None],[2,1],[2,4],[3,4],[4,None]]))
    fs = build_features([f])
    points, _ = apply_features(RAW, fs, 20, "single")
    assert [p.elevation_m for p in points if p.offset_m == 1.5] == [.5, 3]
    assert not apply_features(RAW, fs, 26, "single")[1]


def test_two_independent_faces_and_center_interpolated():
    fs = build_features([feature(face="after"), feature([[-3,None],[-1,1],[1,2],[2,None]],
                                                       source_id="경계석", face="before")])
    before, keys = apply_features(RAW, fs, 15, "before")
    assert keys == ("경계석",)
    assert [p.elevation_m for p in before if p.offset_m == 0] == [1.5]
    assert apply_features(RAW, fs, 15, "after")[1] == ("벽",)
    assert apply_features(RAW, fs, 15, "single")[1] == ()


def test_explicit_outer_heights_clipped_without_extrapolation():
    fs = build_features([feature([[0,None],[1,0],[1,2],[5,6]])])
    points, _ = apply_features(RAW, fs, 15, "single")
    assert points[-1] == Point(4,5,"",0,len(points))
    assert [p.elevation_m for p in clip(points,1,3)] == [0,2,4]
    with pytest.raises(ValueError):
        clip(points,-5,3)


@pytest.mark.parametrize("raw", [
    None, [1], [feature(source_id="=X")], [feature(),feature()],
    [feature(role="checkpoint")], [feature(role="gcp")], [feature(role="reference")],
    [feature(face="unknown")], [feature(sta=-1)], [feature(sta=True)],
    [feature(points=[])], [feature(points=[[0,None],[1,None],[2,None]])],
    [feature(points=[[0,None],[1,0],[1,0],[3,None]])],
    [feature(points=[[0,None],[1,0],[1,1],[1,2],[2,None]])],
    [feature(points=[[0,None],[2,0],[1,1],[3,None]])],
    [feature(points=[[0,None],[1,float("nan")],[2,None]])],
    [feature(profiles=[dict(station_m=5,points=WALL),dict(station_m=3,points=WALL)])],
    [feature(profiles=[dict(station_m=5,points=WALL),
                       dict(station_m=6,points=[[0,None],[1,2],[1,0],[2,0],[3,None]])])],
])
def test_reject_ambiguous_or_non_terrain_inputs(raw):
    with pytest.raises(ValueError):
        build_features(raw)


@pytest.mark.parametrize("raw", [
    [feature(),feature(source_id="중복")],
    [feature([[-1,None],[0,0],[0,1],[1,None]])],
    [feature([[0,1],[1,2],[2,None]])],
    [feature([[0,None],[1,2],[5,None]])],
    [feature([[6,None],[7,2],[8,None]])],
])
def test_dont_guess_conflicting_heights(raw):
    with pytest.raises(ValueError):
        apply_features(RAW, build_features(raw), 15, "single")
