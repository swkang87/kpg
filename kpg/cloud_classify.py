"""LAS/LAZ의 점 번호로 검토할 후보를 추린다. 자동 분석만으로 분류를 바꾸지 않는다."""
import csv
from dataclasses import asdict, dataclass
from hashlib import sha256
import io
import json
from numbers import Real
from pathlib import Path

import laspy
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from scipy import ndimage

from .cad_preview import _korean_font
from .cloud_classify_geometry import footprints, wires
from .cloud_classify_model import CONFLICT, ModelCheck, combine, read_table, write_table
from .cloud_edit import CHUNK, CODES as BASE_CODES, MAX_POINTS, Editor, Rules, _check, _contains, _surface
from .cloud_index import open_index
from .config import InputError, decoded
from .measure_source import check_index
from .report import write_csv


CODES = {**BASE_CODES, "wire": 14}
KINDS = {"ground": "지면", "building": "건물", "tree": "높은 식생", "vehicle": "차량", "wire": "전선 추정"}
EVIDENCE = {2: "지면 근접·주변 지지", 6: "높은 평탄면·면적", 5: "거친 수관·녹색 또는 큰 높이 변화",
            64: "낮은 평탄면·차량 크기", 14: "가는 공중선·아래 지면 관측·처짐 적합"}
COLORS = {2: "#dbb180", 5: "#28b67e", 6: "#e0887b", 14: "#f1a4ff", 64: "#60e7f4", 0: "#778391", 255: "#374756"}
PROTECTED = 255
FIELDS = ("kind", "label", "points", "suggested", "apply_code", "source_sha256", "proposal_sha256")


def _settings(rules, green):
    if (not isinstance(rules, Rules) or not isinstance(green, Real) or isinstance(green, bool)
            or not .01 <= green <= 1):
        raise InputError("자동 분류 조건과 녹색 우세 기준(0.01~1)을 확인하세요")
    if (not .05 <= rules.cell <= 5 or not .5 <= rules.terrain_radius <= 50 or
            not .01 <= rules.ground_tol <= .7 or not 1 <= rules.building_height <= 100 or
            not .5 <= rules.tree_height <= 100 or rules.terrain_radius/rules.cell > 512):
        raise InputError("격자 0.05~5 m, 지면 반경 0.5~50 m(최대 512칸), 지면 허용차 0.01~0.7 m, "
                         "건물 높이 1~100 m, 식생 높이 0.5~100 m를 확인하세요")
    if rules.ground_tol >= min(rules.vehicle_low, rules.tree_height):
        raise InputError("지면 허용차는 차량과 식생의 최소 높이보다 작아야 합니다")
    return dict(algorithm=2, green=float(green), rules={k: float(v) for k, v in asdict(rules).items()
                                                     if k not in ("noise_radius", "min_neighbors")})


def _withheld(index, ids, cancel):
    """색인에 없는 LAS 제외 플래그만 원본에서 조회한다. ids는 오름차순이다."""
    result = np.empty(len(ids), dtype=bool)
    with laspy.open(index.path) as reader:
        i = 0
        while i < len(ids):
            _check(cancel)
            start = int(ids[i])
            end = min(start + CHUNK, index.count)
            stop = np.searchsorted(ids, end)
            if reader.points_read != start:
                reader.seek(start)
            rows = reader.read_points(end - start)
            if len(rows) != end - start:
                raise InputError("제외점 플래그를 읽지 못했습니다")
            result[i:stop] = np.asarray(rows.withheld)[ids[i:stop] - start]
            i = stop
    return result


def _objects(surface, rules, kind, cancel):
    """인접 수평 칸의 면적과 형태를 쓴다. 같은 칸에 있는 아래쪽 점을 같이 바꾸지 않는다."""
    ij, relative, support, top, _ = surface
    minimum = {"building": rules.building_height, "tree": rules.tree_height, "vehicle": rules.vehicle_low}[kind]
    raised = top >= minimum
    high = ndimage.maximum_filter(np.where(raised, top, -np.inf), size=3)
    low = ndimage.minimum_filter(np.where(raised, top, np.inf), size=3)
    spread = high - low
    useful = raised & (support >= 5)
    if kind == "tree":
        useful &= spread > rules.roughness
        # 높이가 불규칙해도 폭이 없는 전선·난간은 수관 근거로 삼지 않는다.
        useful &= ndimage.binary_opening(raised, structure=np.ones((2, 2)))
    else:
        # 경계값 부근은 확정하지 않는다. 얇은 난간이나 전선도 제외한다.
        useful &= spread <= .8*rules.roughness
        if kind == "vehicle":
            useful &= top <= rules.vehicle_high
        useful = ndimage.binary_opening(useful, structure=np.ones((2, 2)))
    labels, n = ndimage.label(useful)
    size = np.bincount(labels.ravel(), minlength=n+1)
    area = size * rules.cell**2
    if kind == "tree":
        keep = size >= 3
    else:
        vehicle = kind == "vehicle"
        keep = ((area >= rules.vehicle_area_min) & (area <= rules.vehicle_area_max)
                if vehicle else area >= rules.building_area)
        footprints(labels, keep, rules.cell, vehicle, cancel)
    keep[0] = False
    ok = keep[labels[ij]] & (relative >= minimum)
    if kind != "tree":
        ok &= top[ij] - relative <= rules.roughness
    return ok, spread[ij]


def _infer(xyz, rgb, rules, green, cancel, features):
    surface = _surface(xyz, rules, cancel)
    ij, dz, support, top, floor = surface
    dominance = np.full(len(xyz), np.nan, np.float32)
    if rgb is not None:
        r, g, b = rgb.T.astype(np.float32)
        total = r+g+b
        np.divide(2*g-r-b, total, out=dominance, where=total >= 24)
    leafy = dominance >= green
    base = (abs(dz) <= rules.ground_tol) & (support[ij] >= 5)
    base &= abs(xyz[:, 2] - floor[ij]) <= rules.ground_tol
    # 높은 구조물 밑에서 지면 부근 관측이 한두 칸뿐인 경우를 보류한다.
    observed = np.zeros_like(support)
    observed[ij[0][base], ij[1][base]] = 1
    neighbors = ndimage.convolve(observed, np.ones((3, 3)), mode="constant")[ij]
    base &= neighbors >= 3
    codes = np.where(base & ~leafy, CODES["ground"], 0).astype(np.uint8)
    conflict = np.zeros(len(xyz), dtype=bool)
    for kind in ("building", "vehicle", "tree"):
        _check(cancel)
        use, spread = _objects(surface, rules, kind, cancel)
        if kind == "tree":
            # 색 정보가 없거나 갈색 수관인 경우 더 큰 높이 변화가 있어야 한다.
            use &= leafy | (spread > 1.5*rules.roughness)
        else:
            use &= ~leafy
        conflict |= use & (codes != 0)
        codes[use] = CODES[kind]
    codes[conflict] = 0
    line = wires(surface, xyz, leafy, rules, cancel)
    # 면 형상과 동시에 잡힌 교차부는 두 분류 중 어느 쪽도 우선하지 않는다.
    codes[line] = np.where((codes[line] == 0) & ~conflict[line], CODES["wire"], 0)
    vectors = None
    if features:
        upper = np.where(top >= rules.vehicle_low, top, np.nan)
        high = ndimage.maximum_filter(np.where(np.isnan(upper), -np.inf, upper), size=3)
        low = ndimage.minimum_filter(np.where(np.isnan(upper), np.inf, upper), size=3)
        spread = np.maximum(0, high[ij] - low[ij])
        density = ndimage.convolve(np.isfinite(upper).astype("u1"), np.ones((3, 3)), mode="constant")[ij]
        vectors = np.column_stack((dz / 2., top[ij]-dz, spread, density/3., neighbors/3.,
                                   np.nan_to_num(dominance)*2, np.isfinite(dominance)))
        vectors = np.round(np.clip(vectors, -20, 20), 3).astype(np.float32)
    return codes, dz, dominance, vectors


@dataclass(frozen=True, eq=False)
class Review:
    editor: Editor
    ids: np.ndarray
    original: np.ndarray
    xyz: np.ndarray
    codes: np.ndarray
    relative: np.ndarray
    dominance: np.ndarray
    condition: dict
    _history: tuple
    model: ModelCheck | None = None

    def counts(self):
        return {key: int(np.count_nonzero(self.codes == CODES[key])) for key in KINDS}

    def conflicts(self, ids):
        """현재 화면 표본 중 모델과 형상이 달라 자동 적용에서 뺀 점."""
        if self.model is None:
            return np.zeros(len(ids), bool)
        pos = np.minimum(np.searchsorted(self.ids, ids), len(self.ids)-1)
        return (self.ids[pos] == ids) & (self.model.outcome[pos] == CONFLICT)

    def colors(self, ids):
        """현재 화면 표본에 해당하는 미적용 후보의 추천 번호. 나머지는 0이다."""
        pos = np.minimum(np.searchsorted(self.ids, ids), len(self.ids)-1)
        code = self.codes[pos]
        return np.where((self.ids[pos] == ids) & (self.editor._state[ids] == 0) &
                        (code != PROTECTED), code, 0)

    def select(self, kind, *, region=None, cancel=None):
        """승인을 위한 노란 선택만 만든다. 추가 사각형·다각형·브러시는 후보와 교집합을 취한다."""
        editor = self.editor
        self._check_session(cancel)
        if kind not in KINDS:
            raise InputError("검토할 후보 종류를 선택하세요")
        keep = (self.codes == CODES[kind]) & (editor._state[self.ids] == 0)
        recipe = dict(self.condition, candidate=kind, suggested=CODES[kind])
        if region is not None:
            from .cloud_edit import _geometry
            tool, vertices, radius = region
            low, high, recipe["region"], inside = _geometry(tool, vertices, radius)
            xy = self.xyz[:, :2]
            keep &= ((xy >= low) & (xy <= high)).all(axis=1)
            keep[keep] = inside(xy[keep])
        return editor._set(self.ids[keep], self.original[keep], self.xyz[keep], recipe, cancel)

    def _check_session(self, cancel):
        e = self.editor
        check_index(e.index, cancel)
        if self.condition["filters"] != e._filters():
            raise InputError("표시 조건이 바뀌었습니다. 후보를 다시 분석하세요")
        # 일부 후보의 승인 외에 이력이 바뀌면 같은 결과로 계속 승인할 수 없다.
        if len(e._undo) < len(self._history) or any(a is not b for a, b in zip(e._undo, self._history)):
            raise InputError("편집 이력이 바뀌었습니다. 후보를 다시 분석하세요")
        for op in e._undo[len(self._history):]:
            if op.operation != "reclassify" or op.condition["selection"].get("settings") is not self.condition["settings"]:
                raise InputError("편집 이력이 바뀌었습니다. 후보를 다시 분석하세요")


def propose(editor, rules=Rules(), green=.08, cancel=None, *, predictions=None):
    check_index(editor.index, cancel)
    settings = _settings(rules, green)
    if editor._bounds is None:
        if editor._condition:
            raise InputError("선택한 점이 없습니다. 전체를 분석하려면 먼저 선택을 해제하세요")
        limits = editor.index.bounds
        low, high = limits[:, 0, :2].min(axis=0), limits[:, 1, :2].max(axis=0)
    else:
        low, high = editor._bounds
    margin = rules.terrain_radius + 2*rules.cell
    ids, orig, xyz, rgb = editor._read(low-margin, high+margin, cancel, colors=True)
    order = np.argsort(ids)
    ids, orig, xyz = ids[order], orig[order], xyz[order]
    if rgb is not None:
        rgb = rgb[order]
    scope = _contains(editor.selected, ids) if len(editor.selected) else np.ones(len(ids), bool)
    if not scope.any():
        raise InputError("표시된 미삭제 점이 없습니다. 범위와 분류 필터를 확인하세요")
    excluded = _withheld(editor.index, ids, cancel)
    locked = excluded | (orig >= 2) | (editor._state[ids] != 0)
    for op in editor._undo:
        if op.operation == "restore":
            locked |= _contains(op.ids, ids)
    # 지면 분류점도 높이 추정에 이용한다. 제외점과 노이즈는 주변 형상에 쓰지 않는다.
    classes, _, _ = editor._flags(ids, orig)
    context = ~excluded & ~np.isin(classes, (7, 18))
    tags = np.full(len(ids), PROTECTED, np.uint8)
    dz = np.full(len(ids), np.nan)
    color = np.full(len(ids), np.nan, np.float32)
    model = features = None
    table = read_table(predictions, editor.index, {CODES[k] for k in KINDS}, cancel) if predictions else None
    training = table is not None and table.training
    if (scope & ~locked).any() or (training and context.any()):
        tags[context], dz[context], color[context], vectors = _infer(
            xyz[context], rgb[context] if rgb is not None else None, rules, green, cancel, training)
    tags[locked] = PROTECTED
    check_index(editor.index, cancel)
    data = [v[scope] for v in (ids, orig, xyz, tags, dz, color)]
    if training:
        if not context.any():
            raise InputError("학습 예시를 분석할 수 있는 관측점이 없습니다")
        features = np.full((len(data[0]), vectors.shape[1]), np.nan, np.float32)
        features[context[scope]] = vectors[scope[context]]
    if table:
        model = combine(table, data[0], data[3], features, cancel)
        settings["model"] = model.summary
        check_index(editor.index, cancel)
    for v in data:
        v.flags.writeable = False
    recipe = dict(kind="automatic", settings=settings, within=editor._condition, filters=editor._filters())
    return Review(editor, *data, recipe, tuple(editor._undo), model)


def _rows(review, digest, *, legacy=False):
    settings = review.condition["settings"]
    if legacy:
        settings = dict(settings, algorithm=1)
    h = sha256(json.dumps(settings, sort_keys=True, allow_nan=False).encode("utf-8"))
    h.update(review.ids.astype("<u8", copy=False).tobytes())
    h.update(review.codes.tobytes())
    names = {**KINDS, "held": "보류", "protected": "기존 분류·편집·제외점 보호"}
    counts = dict(review.counts(), held=int(np.sum(review.codes == 0)),
                  protected=int(np.sum(review.codes == PROTECTED)))
    return [dict(kind=k, label=names[k], points=n, suggested=CODES.get(k, ""), apply_code="",
                 source_sha256=digest, proposal_sha256=h.hexdigest()) for k, n in counts.items()
            if not legacy or k != "wire"]


def _decisions(path, rows, maximum, legacy=None):
    if not path.is_file() or path.is_symlink() or path.stat().st_size > 64*1024:
        raise InputError("64 KB 이하인 승인표 CSV 사본을 선택하세요")
    try:
        reader = csv.DictReader(io.StringIO(decoded(path)[0], newline=""), strict=True)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise InputError("candidate_counts.csv에서 apply_code 열만 편집하세요")
        actual = list(reader)
    except csv.Error as exc:
        raise InputError("승인표 CSV 형식이 올바르지 않습니다") from exc
    # 15차 표는 새 계산과 원본 점 번호·추천 분류가 한 점도 다르지 않을 때만 허용한다.
    if legacy and len(actual) == len(legacy):
        rows = legacy
    expected = {r["kind"]: r for r in rows}
    approved = {}
    for row in actual:
        original = expected.pop(row["kind"], None)
        if (not original or None in row or None in row.values() or
                any(row[k] != str(original[k]) for k in FIELDS if k != "apply_code")):
            raise InputError("승인표의 원본·조건·후보 목록이 다릅니다. 같은 원본과 조건에서 다시 검토하세요")
        value = row["apply_code"].strip()
        if value:
            if not value.isdecimal() or len(value) > 3 or int(value) > maximum:
                raise InputError(f"승인 분류 번호는 0~{maximum} 사이의 정수로 입력하세요")
            if row["kind"] not in KINDS or not original["points"]:
                raise InputError("보류·보호 또는 후보가 없는 행에는 승인 번호를 입력할 수 없습니다")
            approved[row["kind"]] = int(value)
    if expected or not approved:
        raise InputError("누락된 행 없이 한 종류 이상 apply_code 열에 적용할 번호를 지정하세요")
    return approved


def _write_candidates(folder, review, cancel):
    fields = ("point_number", "original", "suggested", "height_m", "green_index", "basis")
    eligible = np.flatnonzero((review.codes != 0) & (review.codes != PROTECTED))

    def records(part):
        for n, idx in enumerate(part):
            if n % 4096 == 0:
                _check(cancel)
            code = int(review.codes[idx])
            green = review.dominance[idx]
            yield dict(point_number=int(review.ids[idx])+1, original=int(review.original[idx]), suggested=code,
                       height_m=f"{review.relative[idx]:.4f}", green_index=f"{green:.4f}" if np.isfinite(green) else "",
                       basis=EVIDENCE[code])
    # 오피스의 한 시트 행 수를 넘지 않도록 번호 순서로 나눈다.
    for i, start in enumerate(range(0, max(1, len(eligible)), 1_000_000), 1):
        filename = "candidates.csv" if i == 1 else f"candidates_{i}.csv"
        write_csv(folder / filename, fields, records(eligible[start:start+1_000_000]))


def _preview(path, review, rows):
    face = _korean_font()
    if not face:
        raise InputError("후보 미리보기에 맑은 고딕 또는 Noto Sans CJK KR이 필요합니다")
    title = ImageFont.truetype(face[0], 31, index=face[1])
    font = ImageFont.truetype(face[0], 21, index=face[1])
    ink = "#19394e"
    canvas = Image.new("RGB", (1260, 850), "white")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((0, 0, 1260, 12), fill="#078273")
    draw.text((40, 38), "점군 자동 분류 후보", font=title, fill=ink)
    draw.text((40, 95), "북쪽이 위인 평면도   ·   겹치는 점은 후보를 우선 표시합니다.", font=font, fill=ink)
    xy = review.xyz[:, :2]
    low, high = xy.min(axis=0), xy.max(axis=0)
    extent = high-low
    factor = min(811/max(extent[0], .01), 649/max(extent[1], .01))
    x, y = np.rint((xy-low-.5*extent)*factor + (406, 325)).astype(int).T
    raster = np.full((652, 814, 3), [18, 31, 42], dtype=np.uint8)
    size = max(2, min(7, int(.65 * np.sqrt(np.prod(extent * factor) / len(xy)))))
    layers = [(review.codes == code, COLORS[code]) for code in (PROTECTED, 0, 2, 5, 6, 64, 14)]
    if review.model:
        layers.append((review.model.outcome == CONFLICT, "#ff832b"))
    for mask, color in layers:
        row, col = 650-y[mask], x[mask]
        for i in range(size):
            for j in range(size):
                rr = np.clip(row+i-size//2, 0, 651)
                cc = np.clip(col+j-size//2, 0, 813)
                raster[rr, cc] = tuple(bytes.fromhex(color[1:]))
    canvas.paste(Image.fromarray(raster), (40, 151))
    draw.text((896, 159), "분류별 검토 대상", fill=ink, font=font)
    for n, row in enumerate(rows):
        y = 219+n*57
        code = CODES.get(row["kind"], PROTECTED if row["kind"] == "protected" else 0)
        draw.rectangle((897, y+5, 916, y+24), fill=COLORS[code])
        name = row["label"] if code != PROTECTED else "보호"
        draw.text((932, y), name, fill=ink, font=font)
        draw.text((1216, y+4), f"{row['points']:,}점", font=font, anchor="rt", fill=ink)
    note = ("검토 전 추정 결과입니다." if review.model is None else
            f"주황색 · 불일치 {review.model.summary['conflicts']:,}점 보류")
    draw.multiline_text((896, 657), note + "\n현장 사진과 원본 점군을 대조하고\n승인할 분류만 선택하세요.",
                        font=font, fill="#a03c1e", spacing=12)
    canvas.save(path)


def build(source: Path, folder: Path, *, review: Path | None = None, predictions: Path | None = None,
          green=.08, cancel=None, **options):
    """첫 실행은 읽기 전용이다. 승인표가 있으면 같은 후보를 다시 만든 뒤 승인한 종류만 사본에 쓴다."""
    _check(cancel)
    if not folder.is_dir() or folder.is_symlink() or any(folder.iterdir()):
        raise InputError("새 빈 결과 폴더를 선택하세요")
    rules = Rules(**options)
    _settings(rules, green)
    if not source.is_file() or source.is_symlink() or source.suffix.lower() not in (".las", ".laz"):
        raise InputError("링크가 아닌 원본 LAS 또는 LAZ를 선택하세요")
    try:
        with laspy.open(source) as raw:
            if raw.header.point_count > MAX_POINTS:
                raise InputError(f"전체 후보 분석은 {MAX_POINTS:,}점까지 가능합니다. 편집 창에서 영역을 선택하세요")
    except laspy.errors.LaspyException as exc:
        raise InputError("LAS/LAZ 머리글을 확인하세요") from exc
    idx = open_index(source, memory_limit=MAX_POINTS, cancel=cancel)
    editor = Editor(idx)
    result = editor.propose(rules, green=green, cancel=cancel, predictions=predictions)
    digest = idx.source_hash.get(idx.path, cancel)
    rows = _rows(result, digest)
    counts = result.counts()
    legacy = _rows(result, digest, legacy=True) if review and not predictions and not counts["wire"] else None
    approved = _decisions(review, rows, editor.max_class, legacy) if review else {}
    stats = dict(points=len(result.ids), candidates=sum(counts.values()), counts=counts, held=rows[-2]["points"],
                 protected=rows[-1]["points"], preview="candidates.png", crs=idx.crs, max_class=editor.max_class,
                 source_sha256=digest, proposal_sha256=rows[0]["proposal_sha256"],
                 applied=0, approved=approved, settings=result.condition["settings"])
    write_csv(folder / "candidate_counts.csv", FIELDS, rows)
    _write_candidates(folder, result, cancel)
    if result.model:
        stats["model"] = result.model.summary
        write_table(folder, result.ids, result.model, cancel)
    _check(cancel)
    _preview(folder / stats["preview"], result, rows)
    if approved:
        for kind, code in approved.items():
            result.select(kind, cancel=cancel)
            stats["applied"] += editor.reclassify(code)
        if not stats["applied"]:
            raise InputError("승인 번호가 원래 분류와 같아 변경할 점이 없습니다")
        target = editor.export(folder, cancel=cancel)
        for file in target.parent.iterdir():
            file.rename(folder / file.name)
        target.parent.rmdir()
        stats["output"] = target.name
        write_csv(folder / "approved.csv", FIELDS,
                  [dict(row, apply_code=approved.get(row["kind"], "")) for row in rows])
    summary = f"후보 {stats['candidates']:,}점 · 보류 {stats['held']:,}점 · 보호 {stats['protected']:,}점"
    if result.model:
        summary += f" · 모델 불일치 {result.model.summary['conflicts']:,}점"
    stats["assessment"] = summary + (f" · 사본 반영 {stats['applied']:,}점" if approved else " · 검토 대기")
    check_index(idx, cancel)
    return stats
