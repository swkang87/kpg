"""해시를 대조한 두 TIN의 유효 면을 읽고, 공통 투영 영역에서 삼각형 쌍을 겹친다."""
import csv
from dataclasses import dataclass
from math import ceil, fsum, isclose, isfinite, ulp
from pathlib import Path

import numpy as np
import shapely

from . import evidence, tin
from .cloud_index import hash_file
from .config import InputError
from .tin_mesh import check


MAX_FACES = 100_000
MAX_PAIRS = 800_000
MAX_CELLS = 1_000_000
MAX_SIDE = 32_768
MAX_INTERVALS = 10_000


def _read_faces(folder, nodes, summary, cancel):
    path = folder / "faces.csv"
    if path.stat().st_size > 128 * 1024**2:
        raise InputError("TIN 삼각형 목록이 너무 큽니다")
    faces = []
    excluded = 0
    with path.open(encoding="utf-8-sig", newline="") as f:
        for i, row in enumerate(csv.DictReader(f, strict=True), 1):
            if i % 1024 == 0:
                check(cancel)
            if i > MAX_FACES or i > 2*len(nodes) or row.get("face") != str(i):
                raise InputError("TIN 면 수 또는 일련번호가 올바르지 않습니다")
            if row.get("status") == "skip":
                excluded += 1
                continue
            if row.get("status") != "used" or any(row.get(k) not in nodes for k in "abc"):
                raise InputError(f"TIN {i}번 면의 절점이나 사용 여부를 확인하세요")
            faces.append(tuple(nodes[row[k]] for k in "abc"))
    if not faces or len(faces) != summary.get("faces") or excluded != summary.get("rejected_faces"):
        raise InputError("TIN 유효 면과 제외 면의 수가 기록과 일치하지 않습니다")
    vertices = np.asarray(faces)
    normal = np.cross(vertices[:, 1]-vertices[:, 0], vertices[:, 2]-vertices[:, 0])
    if np.any(normal[:, 2] <= 0):
        raise InputError("시계 방향 또는 면적이 없는 TIN 면입니다")
    area = fsum(normal[:, 2])/2
    expected = summary.get("area_m2")
    if type(expected) not in (float, int) or not isclose(area, expected, rel_tol=1e-10):
        raise InputError("TIN 수평 면적과 작업 기록이 다릅니다")
    return vertices, area, excluded


@dataclass
class Surface:
    folder: Path
    vertices: np.ndarray
    area: float
    excluded: int
    crs: str
    datum: str
    digest: str
    options: dict

    @classmethod
    def read(cls, folder, cancel=None):
        folder = Path(folder)
        check(cancel)
        digest = hash_file(evidence.regular(folder / "task.json"), cancel)
        record = evidence.verify_result(folder, cancel)
        required = {"nodes.csv", "faces.csv", "constraints.csv"}
        if record["command"] != "tin" or not required <= record.get("artifacts", {}).keys():
            raise InputError("22차 제약 삼각망(tin)의 검증된 결과 폴더 두 개가 필요합니다")
        options, summary = record["options"], record["summary"]
        if set(options) != {"epsg", "datum", "max_edge", "max_slope", "stride"}:
            raise InputError("삼각망 좌표계와 계산 조건을 확인할 수 없습니다")
        crs = tin._options(**options)
        if crs != summary.get("crs") or options["datum"] != summary.get("datum"):
            raise InputError("작업 조건의 수평 좌표계 또는 표고 기준이 TIN 요약과 다릅니다")
        nodes = tin._csv(folder / "nodes.csv", tin.MAX_NODES, cancel)
        if len(nodes) != summary.get("nodes") or len(set(p[:2] for p in nodes.values())) != len(nodes):
            raise InputError("TIN 절점 수가 다르거나 평면 위치가 중복됩니다")
        vertices, area, excluded = _read_faces(folder, nodes, summary, cancel)
        return cls(folder, vertices, area, excluded, crs, options["datum"], digest, options)

    def verify(self, cancel):
        evidence.verify_result(self.folder, cancel)
        if self.digest != hash_file(self.folder / "task.json", cancel):
            raise InputError("토공량 계산 중 TIN 실행 기록이 변경되었습니다")


class Index:
    """가까운 기준점에서 뺀 지역 좌표로 평면 방정식을 계산한다."""
    def __init__(self, source, origin, axis, cancel):
        xyz = source.vertices.copy()
        xyz[:, :, :2] -= origin
        if axis == "y":
            xyz = xyz[:, :, [1, 0, 2]]
        normal = np.cross(xyz[:, 1]-xyz[:, 0], xyz[:, 2]-xyz[:, 0])
        self.slope = -normal[:, :2]/normal[:, 2, None]
        self.anchor = xyz[:, 0]
        self.polygons = shapely.polygons(xyz[:, :, :2])
        self.tree = shapely.STRtree(self.polygons)
        groups = []
        for start in range(0, len(xyz), 4096):
            check(cancel)
            groups.append(shapely.union_all(self.polygons[start:start+4096]))
        self.domain = shapely.union_all(groups)
        if not self.domain.is_valid or not isclose(self.domain.area, source.area, rel_tol=1e-9):
            raise InputError("TIN 내부에 면 중첩 또는 면적 불일치가 있습니다")

    def heights(self, indices, xy):
        points = self.anchor[indices]
        return points[:, 2] + np.einsum("ij,ij->i", xy-points[:, :2], self.slope[indices])

    def sample(self, xy):
        row, face = self.tree.query(shapely.points(xy), predicate="intersects")
        out = np.full(len(xy), np.nan)
        out[row] = self.heights(face, xy[row])
        if not np.isfinite(out).all():
            raise InputError("공통 격자 중심의 보간 위치를 확인할 수 없습니다")
        return out


def common_domain(a, b, axis, cancel):
    if a.crs != b.crs:
        raise InputError("두 TIN의 미터 투영 좌표계가 다릅니다")
    if a.datum.casefold() != b.datum.casefold():
        raise InputError("두 TIN의 표고 기준이 다릅니다")
    origin = np.maximum(a.vertices[:, :, :2].min(axis=(0, 1)), b.vertices[:, :, :2].min(axis=(0, 1)))
    first = Index(a, origin, axis, cancel)
    second = Index(b, origin, axis, cancel)
    check(cancel)
    raw = first.domain.intersection(second.domain)
    # 선이나 점에서만 닿은 별도 조각은 계산 영역과 외접 사각형에서 모두 제외한다.
    parts = [part for part in shapely.get_parts(raw) if part.area > 0]
    if not parts:
        raise InputError("두 TIN의 유효 삼각형이 면적으로 겹치지 않습니다")
    domain = shapely.union_all(parts)
    if not domain.is_valid or not isfinite(domain.area):
        raise InputError("공통 영역의 도형이 유효하지 않습니다")
    shapely.prepare(domain)
    return first, second, domain, origin if axis == "x" else origin[::-1]


def overlays(a, b, cancel):
    """교차하는 삼각형을 볼록 다각형으로 나누고 각 꼭짓점에 기존 - 계획 높이차를 붙인다."""
    size = min(256, 1_000_000 // len(b.polygons))
    count = candidates = 0
    for start in range(0, len(a.polygons), size):
        check(cancel)
        ai, bi = b.tree.query(a.polygons[start:start+size], predicate="intersects")
        ai += start
        candidates += len(ai)
        if candidates > 4_000_000:
            raise InputError("서로 닿는 TIN 면 쌍이 400만 개를 넘습니다. 범위를 나누세요")
        for i in range(0, len(ai), 4096):
            check(cancel)
            left, right = ai[i:i+4096], bi[i:i+4096]
            pieces = shapely.intersection(a.polygons[left], b.polygons[right])
            keep = shapely.area(pieces) > 0
            if not np.any(keep):
                continue
            pieces = pieces[keep]
            if np.any(shapely.get_type_id(pieces) != 3):
                raise InputError("두 삼각형의 교차에서 단일 볼록 다각형을 얻지 못했습니다")
            count += len(pieces)
            if count > MAX_PAIRS:
                raise InputError("적분할 삼각형 교차 조각이 80만 개를 넘습니다. 범위를 나누세요")
            xy, ids = shapely.get_coordinates(pieces, return_index=True)
            z1 = a.heights(left[keep][ids], xy)
            z2 = b.heights(right[keep][ids], xy)
            dz = z1-z2
            if not np.isfinite(dz).all():
                raise InputError("삼각형 교차점의 높이차를 계산할 수 없습니다")
            rows = list(zip(xy[:, 0].tolist(), xy[:, 1].tolist(), dz.tolist()))
            first = 0
            for last in np.cumsum(shapely.get_num_coordinates(pieces)).tolist():
                yield rows[first:last-1]
                first = last


def divisions(lo, hi, step, limit, name, tolerance):
    ratio = (hi-lo)/step
    if not isfinite(ratio) or ratio <= 0:
        raise InputError(f"{name}의 범위를 확인하세요")
    # 소수 간격의 반올림 때문에 길이가 거의 0인 끝 구간이 생기지 않게 한다.
    n = max(1, ceil(ratio - max(16*ulp(ratio), tolerance/step)))
    if n > limit:
        raise InputError(f"{name}이 {limit:,}개를 넘습니다. 간격을 늘리세요")
    result = np.r_[lo+np.arange(n)*step, hi]
    if np.any(np.diff(result) <= 0):
        raise InputError(f"{name}이 수치 정밀도 범위를 벗어났습니다")
    return result


def grid_samples(a, b, domain, u, v, cancel):
    """전체가 공통 유효 영역 안에 드는 칸을 골라 실제 중심에서 높이차를 읽는다."""
    nx, ny = len(u)-1, len(v)-1
    if nx*ny > MAX_CELLS:
        raise InputError("비교 격자 수가 100만 칸을 넘습니다. 격자 간격을 키우세요")
    values = np.full(nx*ny, np.nan)
    full = domain.equals(shapely.box(*domain.bounds))
    for first in range(0, nx*ny, 8192):
        check(cancel)
        idx = np.arange(first, min(first+8192, nx*ny))
        i, j = np.divmod(idx, ny)
        if not full:
            valid = shapely.covers(domain, shapely.box(u[i], v[j], u[i+1], v[j+1]))
            idx, i, j = idx[valid], i[valid], j[valid]
        if len(idx):
            xy = np.column_stack(((u[i]+u[i+1])/2, (v[j]+v[j+1])/2))
            values[idx] = a.sample(xy)-b.sample(xy)
    return values.reshape(nx, ny)


def grid_bands(values, v):
    """연속된 횡방향 유효 칸을 실제 거리 띠로 묶는다."""
    result = []
    for row in values:
        good = np.isfinite(row)
        points = np.flatnonzero(np.diff(np.r_[False, good, False]))
        result.append(v[points].reshape(-1, 2).tolist())
    return result


def section_bands(domain, stations, cancel):
    """공통 영역 바깥을 횡축에 투영한다. 남은 띠의 전 길이가 유효해야 평균단면에 쓴다."""
    _, low, _, high = domain.bounds
    if domain.equals(shapely.box(*domain.bounds)):
        return [[(low, high)]] * (len(stations)-1)
    if shapely.get_num_coordinates(domain)*len(stations) > 100_000_000:
        raise InputError("경계와 단면 개수의 곱이 너무 큽니다. 범위를 나누거나 단면 간격을 늘리세요")
    result = []
    for start, end in zip(stations, stations[1:]):
        check(cancel)
        missing = shapely.box(start, low, end, high).difference(domain)
        gaps = sorted((p.bounds[1], p.bounds[3]) for p in shapely.get_parts(missing) if p.area > 0)
        current = low
        valid = []
        for bottom, top in gaps:
            if bottom > current:
                valid.append((current, bottom))
            current = max(current, top)
        if current < high:
            valid.append((current, high))
        result.append(valid)
    return result
