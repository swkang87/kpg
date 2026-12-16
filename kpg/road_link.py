"""한 편집 세션에서 발행한 도서와 설계판을 연결한다. 저장판에는 파일을 추가하지 않는다."""
from dataclasses import dataclass
from pathlib import Path

from .report import sha256
from .road_drawing_changes import _read


@dataclass(frozen=True)
class Edition:
    path: Path
    digest: str
    source: str

    @classmethod
    def capture(cls, folder, data):
        path = folder / "road_sheets.json"
        return cls(path, sha256(path), data["source_sha256"])

    def read(self):
        if sha256(self.path) != self.digest:
            raise ValueError("이 세션에서 작성한 도서가 변경되었습니다. 도서를 다시 작성하세요.")
        return _read(self.path, reopen=True)


def station_key(row):
    return row["station_id"], row["face"]


def match_index(rows, station):
    """장 번호, 일련번호, 가장 가까운 누가거리로 다른 단면을 선택하지 않는다."""
    fields = ("station_id", "station_m", "axis_station_m", "face", "e_m", "n_m")
    matches = [i for i, row in enumerate(rows) if station_key(row) == station_key(station)]
    if len(matches) != 1 or any(station[k] != rows[matches[0]][k] for k in fields):
        raise ValueError("같은 위치의 측점과 직전·직후 구분을 확인할 수 없습니다.")
    return matches[0]


def same_section(rows, selected):
    """일반판과 공종판의 측점 번호 표기 차이(S10, S10.0)를 허용한다."""
    fields = ("station_m", "axis_station_m", "face", "e_m", "n_m", "right_e", "right_n")
    matches = [i for i, row in enumerate(rows) if all(row[k] == selected[k] for k in fields)]
    if len(matches) != 1:
        raise ValueError("같은 측점과 방향의 단면을 찾을 수 없습니다.")
    return matches[0]


def check_edition(report, source_digest, revision, project):
    if (source_digest not in (report["source_sha256"], report.get("snapshot_sha256", ""))
            or report["revision"] != revision
            or any(report[k] != project[k] for k in ("alignment_id", "horizontal_crs", "vertical_datum"))):
        raise ValueError("현재 편집 중인 설계판과 도서의 입력 또는 판번호가 다릅니다.")


def outside(parent, *protected):
    root = Path(parent).resolve()
    if any(folder and root.is_relative_to(Path(folder).resolve()) for folder in protected):
        raise ValueError("저장한 설계판과 도서 폴더 바깥에 결과를 저장하세요.")
