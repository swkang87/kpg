"""자동 후보의 형상 검토. 좌표 단위 m. 점군 자체에서 공중의 가는 선과 면 형태를 구분한다."""
import numpy as np
from scipy import ndimage

from .cloud_edit import _check


WIRE_HEIGHT = 3.0
WIRE_LENGTH = 5.0


def _axes(xy):
    centered = xy - xy.mean(axis=0)
    _, basis = np.linalg.eigh(centered.T @ centered)
    return centered @ basis


def footprints(labels, keep, cell, vehicle, cancel):
    """지도의 동북 방향과 무관하게 연결 영역의 주축을 따라 폭과 채움률을 잰다."""
    for i, region in enumerate(ndimage.find_objects(labels), 1):
        if i % 1024 == 0:
            _check(cancel)
        if not keep[i]:
            continue
        h, w = (v.stop - v.start for v in region)
        if min(h, w) * cell < 1.2:
            keep[i] = False
            continue
        if not vehicle:
            # 건물 후보인 길고 가는 담장과 한 줄짜리 옹벽 상단을 줄인다.
            if max(h, w) > min(h, w) * 12:
                keep[i] = False
                continue
        xy = np.argwhere(labels[region] == i)
        width, length = np.sort(np.ptp(_axes(xy), axis=0) + 1.) * cell
        keep[i] = (width >= 1.2 and length / width <= 12)
        if vehicle:
            keep[i] &= (1.2 <= length / width <= 4.5 and len(xy) * cell**2 >= .5 * width * length)
    return keep


def _line(xyz, cell):
    """양 끝에서 실제 관측이 이어지는지, 선의 폭과 처짐이 얇은 공중선 모양인지 검사한다."""
    across, along = _axes(xyz[:, :2]).T
    length = float(np.ptp(along))
    if (length < WIRE_LENGTH or np.max(np.abs(across)) > .18
            or np.max(np.diff(np.sort(along))) > min(1., max(.65, 1.6*cell))):
        return False
    # 선을 따른 높이를 2차식으로 근사한다. 처짐이 있는 경우도 허용하되 들쭉날쭉한 수관은 제외한다.
    u = (along - along.min())/length - .5
    matrix = np.column_stack((u*u, u, np.ones(len(u))))
    h = xyz[:, 2] - np.mean(xyz[:, 2])
    coeff = np.linalg.lstsq(matrix, h, rcond=None)[0]
    return (abs(coeff[0]) + abs(coeff[1]) <= .45 * length and
            np.sqrt(np.mean((h - matrix @ coeff)**2)) <= .08 and
            np.max(np.abs(h - matrix @ coeff)) <= .20)


def wires(surface, xyz, leafy, rules, cancel):
    """실제로 아래가 관측된 점, 얇은 연결선, 공중 분리와 처짐을 모두 만족해야 한다."""
    ij, dz, support, top, _ = surface
    above = top >= WIRE_HEIGHT
    result = np.zeros(len(xyz), dtype=bool)
    if not above.any():
        return result
    # 지붕 가장자리, 수직 구조물, 식생과 섞인 칸은 먼저 보류한다.
    foot = np.zeros(top.shape, bool)
    foot[ij[0][abs(dz) <= rules.ground_tol], ij[1][abs(dz) <= rules.ground_tol]] = True
    middle = (dz > max(.5, rules.ground_tol)) & (top[ij] - dz > .3)
    block = middle | (leafy & (dz >= WIRE_HEIGHT))
    occupied = np.zeros(top.shape, bool)
    occupied[ij[0][block], ij[1][block]] = True
    count = ndimage.convolve(above.astype("u1"), np.ones((3, 3)), mode="constant")
    thin = above & ~occupied & (count <= 5) & (support >= 5)
    labels, total = ndimage.label(thin, np.ones((3, 3)))
    if not total:
        return result
    sizes = np.bincount(labels.ravel(), minlength=total+1)
    below = np.bincount(labels[foot], minlength=total+1)
    valid = (sizes >= max(6, int(WIRE_LENGTH / (2*rules.cell)))) & (below >= .6 * sizes)
    valid[0] = False
    group = labels[ij]
    ids = np.flatnonzero(valid[group] & (dz >= WIRE_HEIGHT) & (top[ij] - dz <= .15))
    ids = ids[np.argsort(group[ids], kind="stable")]
    ends = np.r_[0, np.flatnonzero(np.diff(group[ids]))+1, len(ids)]
    for start, stop in zip(ends, ends[1:]):
        _check(cancel)
        part = ids[start:stop]
        if len(part) >= 10 and _line(xyz[part], rules.cell):
            result[part] = True
    return result
