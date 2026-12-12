"""원본 지문과 점 번호가 있는 CSV만 허용한다. 모델 코드나 가중치는 불러오지 않는다."""
from array import array
import csv
from dataclasses import dataclass
from math import isfinite

import numpy as np
from scipy.spatial import cKDTree

from .cloud_edit import MAX_POINTS, _check
from .cloud_index import hash_file
from .config import InputError
from .report import write_csv


LABELS = ("source_sha256", "point_number", "code")
SCORES = (*LABELS, "confidence")
LIMIT = .85
NEIGHBORS = 7
CHUNK = 32768
HELD, LOCKED, WEAK, MATCH, CONFLICT, EXAMPLE = range(6)
TEXT = ("기하 보류", "보호", "근거 부족", "일치", "불일치 보류", "학습 예시 보호")


@dataclass(frozen=True)
class ModelCheck:
    geometry: np.ndarray
    predictions: np.ndarray
    scores: np.ndarray
    outcome: np.ndarray
    summary: dict


@dataclass(frozen=True)
class _Table:
    digest: str
    numbers: np.ndarray
    classes: np.ndarray
    values: np.ndarray

    @property
    def training(self):
        return not len(self.values)


def read_table(path, index, codes, cancel):
    if (not path.is_file() or path.is_symlink() or path.suffix.lower() != ".csv"
            or path.stat().st_size > 256*1024**2):
        raise InputError("외부 분류·학습표는 256 MiB 이하인 CSV 파일이어야 합니다")
    source_hash = index.source_hash.get(index.path, cancel)
    digest = hash_file(path, cancel)
    points = array("Q")
    labels = array("B")
    scores = array("d")
    try:
        with path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.reader(stream, strict=True)
            header = tuple(next(reader, ()))
            if header not in (LABELS, SCORES):
                raise InputError("분류표에는 source_sha256,point_number,code와 예측인 경우 confidence 열이 필요합니다")
            training = header == LABELS
            for row in reader:
                if len(points) % 4096 == 0:
                    _check(cancel)
                if len(points) >= (5000 if training else MAX_POINTS):
                    raise InputError("학습 예시는 5,000점, 외부 예측은 200만 점까지 대조할 수 있습니다")
                if len(row) != len(header) or row[0] != source_hash:
                    raise InputError(f"분류표 {reader.line_num}행의 원본 SHA-256 또는 열 수가 다릅니다")
                if not all(v.isascii() and v.isdecimal() and len(v) <= 12 for v in row[1:3]):
                    raise InputError(f"분류표 {reader.line_num}행의 점 번호와 분류는 정수로 입력하세요")
                point, code = int(row[1]), int(row[2])
                if not 1 <= point <= index.count or code not in codes:
                    raise InputError(f"분류표 {reader.line_num}행의 원본 점 번호 또는 분류(2·5·6·14·64)를 확인하세요")
                points.append(point-1)
                labels.append(code)
                if not training:
                    score = float(row[3])
                    if not isfinite(score) or not 0 <= score <= 1:
                        raise InputError(f"분류표 {reader.line_num}행의 예측 점수는 0~1 범위여야 합니다")
                    scores.append(score)
    except InputError:
        raise
    except (csv.Error, ValueError) as exc:
        raise InputError("분류표 CSV의 인코딩과 숫자 형식을 확인하세요") from exc
    if not points or len(np.unique(points)) != len(points):
        raise InputError("외부 분류·학습표가 비었거나 원본 점 번호가 중복됩니다")
    if hash_file(path, cancel) != digest:
        raise InputError("검토 중 외부 분류·학습표가 변경되었습니다")
    return _Table(digest, np.asarray(points), np.asarray(labels), np.asarray(scores))


def _vote(samples, classes, query, cancel):
    """7개 이웃을 모두 찾을 수 있는 영역에서만 투표한다. 점수는 이웃 일치율이다."""
    unique, counts = np.unique(classes, return_counts=True)
    if len(unique) < 2 or min(counts) < 8:
        raise InputError("학습 예시는 서로 다른 분류 두 종류 이상, 각 8점 이상이 필요합니다")
    tree = cKDTree(samples)
    competing = {code: cKDTree(samples[classes != code]) for code in unique}
    codes = np.zeros(len(query), np.uint8)
    scores = np.zeros(len(query))
    # 8번째 이웃이 동일 거리의 다른 분류라면 입력 순서에 의존한 판정을 피한다.
    for start in range(0, len(query), CHUNK):
        _check(cancel)
        group = slice(start, start + CHUNK)
        part, reverse = np.unique(query[group], axis=0, return_inverse=True)
        reverse = reverse.ravel()
        distances, indices = tree.query(part, k=NEIGHBORS+1, distance_upper_bound=1.5)
        category = np.r_[classes, np.uint8(0)][indices]
        votes = np.stack([(category[:, :-1] == code).sum(axis=1) for code in unique], axis=1)
        best = unique[votes.argmax(axis=1)]
        weak = ~np.isfinite(distances[:, -2])
        tied = (~weak) & (distances[:, -1] == distances[:, -2])
        for code in unique:
            mask = tied & (best == code)
            if mask.any():
                other, _ = competing[code].query(part[mask])
                weak[mask] |= other <= distances[mask, -2]
        codes[group] = np.where(weak, 0, best)[reverse]
        scores[group] = np.where(weak, 0., votes.max(axis=1)/NEIGHBORS)[reverse]
    return codes, scores


def combine(table, ids, geometry, features, cancel):
    """고득점 충돌은 보류한다. 학습·보호점은 변경하지 않고 미제안 점도 자동 승격하지 않는다."""
    numbers, classes, training = table.numbers, table.classes, table.training
    positions = np.minimum(np.searchsorted(ids, numbers), len(ids)-1)
    present = ids[positions] == numbers
    if not present.any():
        raise InputError("분류표의 점이 현재 선택 범위와 표시 분류에 없습니다")
    pos = positions[present]
    predicted = np.zeros(len(ids), np.uint8)
    score = np.full(len(ids), np.nan)
    if training:
        if not present.all() or not np.isfinite(features[pos]).all():
            raise InputError("모든 학습 예시가 분석 가능한 표시 범위 안에 있어야 합니다")
        # 예시가 없는 종류는 해당 학습 결과를 근거로 보류하지 않는다.
        infer = ((geometry == 0) | np.isin(geometry, classes)) & np.isfinite(features).all(axis=1)
        infer[pos] = False
        predicted[infer], score[infer] = _vote(features[pos], classes, features[infer], cancel)
        predicted[pos] = classes
    else:
        predicted[pos], score[pos] = classes[present], table.values[present]
    outcome = np.full(len(ids), WEAK, np.uint8)
    high = score >= LIMIT
    outcome[high] = np.where(geometry[high] == predicted[high], MATCH, CONFLICT)
    outcome[geometry == 0] = HELD
    outcome[geometry == 255] = LOCKED
    if training:
        outcome[pos] = EXAMPLE
    report = np.isfinite(score) | (outcome == EXAMPLE)
    outcome[~report] = 255
    counts = {text: int(np.sum(outcome == i)) for i, text in enumerate(TEXT)}
    summary = dict(sha256=table.digest, method="knn" if training else "external", threshold=LIMIT,
                   rows=len(numbers), outside=int((~present).sum()), decisions=counts,
                   agreements=counts[TEXT[MATCH]], conflicts=counts[TEXT[CONFLICT]])
    check = ModelCheck(geometry.copy(), predicted, score, outcome, summary)
    for array_data in (check.geometry, predicted, score, outcome):
        array_data.flags.writeable = False
    geometry[outcome == CONFLICT] = 0
    if training:
        geometry[pos] = 255
    _check(cancel)
    return check


def write_table(folder, ids, model, cancel):
    fields = ("point_number", "geometry_code", "model_code", "score", "review")
    rows = np.flatnonzero(model.outcome != 255)

    def generate(part):
        for i, n in enumerate(part):
            if i % 4096 == 0:
                _check(cancel)
            code = model.geometry[n]
            yield dict(point_number=int(ids[n])+1, geometry_code=int(code) if code not in (0, 255) else "",
                       model_code=int(model.predictions[n]) or "",
                       score=float(model.scores[n]) if np.isfinite(model.scores[n]) else "",
                       review=TEXT[model.outcome[n]])

    for i, start in enumerate(range(0, len(rows), 1_000_000), 1):
        name = "model_review.csv" if i == 1 else f"model_review_{i}.csv"
        write_csv(folder / name, fields, generate(rows[start:start+1_000_000]))
