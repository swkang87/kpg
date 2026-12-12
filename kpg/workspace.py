"""데스크톱에서 여는 원본 폴더, 검증한 A/B 입력과 완료된 결과."""
from dataclasses import dataclass, field
import json
from pathlib import Path
import shutil

from pyproj import CRS

from . import engine
from .cloud_view import Cloud, load_cloud
from .config import InputError, number
from .imagery import Ortho, Photo, inspect_photo, load_ortho


@dataclass
class Workspace:
    path: Path
    photos: list[Photo] = field(default_factory=list)
    verified: Path | None = None
    mode: str = "raw"
    info: dict = field(default_factory=dict)
    cloud: Cloud | None = None
    ortho: Ortho | None = None
    cloud_file: Path | None = None
    ortho_file: Path | None = None
    marks: dict = field(default_factory=dict)

    @property
    def is_input(self):
        return bool(self.photos) and not self.info

    @property
    def title(self):
        if self.mode in ("A", "B"):
            return f"ODX 비교시험 {self.mode}"
        if self.info.get("source"):
            return Path(self.info["source"]).name
        return self.path.name

    @classmethod
    def open(cls, path: Path, side=None, *, cancel=None, log=lambda line: None, source_hash=None):
        path = path.absolute()
        if path.is_file() and path.name == "process.json":
            path = path.parent
        if path.is_file() and path.name == "ab_manifest.json":
            folder = engine.verified_photos(path.parent, side, preview=True)
            result = cls(folder, verified=path.parent, mode=side)
            result.photos = _read_photos(folder)
            result.marks = _read_marks(folder.parent)
            return result
        if path.is_file():
            if path.suffix.lower() in (".las", ".laz"):
                cloud = load_cloud(path, cancel=cancel, log=log, source_hash=source_hash)
                return cls(path, mode="external", cloud=cloud, cloud_file=path)
            if path.suffix.lower() in (".tiff", ".tif"):
                return cls(path, mode="external", ortho=load_ortho(path), ortho_file=path)
            raise InputError("사진 폴더 또는 LAS, LAZ, GeoTIFF, process.json 파일을 선택하세요")

        record = path / "process.json"
        if not record.is_file():
            return cls(path, photos=_read_photos(path))
        info = json.loads(record.read_text(encoding="utf-8"))
        if not isinstance(info, dict) or info.get("status") != "success":
            raise InputError("완료된 프로젝트만 열 수 있습니다. 실행 폴더의 process.log를 확인하세요")
        mode = info.get("mode")
        if mode not in ("raw", "A", "B") or not isinstance(info.get("source"), str):
            raise InputError("프로젝트 기록의 입력 방식이나 원본 경로를 확인하세요")
        # 외부에서 가져온 기록의 절대 경로는 열지 않고 항상 이 폴더의 사본을 쓴다.
        result = cls(path, info=info, mode=mode)
        result.cloud_file = path / engine.CLOUD
        result.ortho_file = path / engine.ORTHO
        result.cloud = load_cloud(result.cloud_file, cancel=cancel, log=log, source_hash=source_hash)
        result.ortho = load_ortho(result.ortho_file)
        crs = CRS.from_user_input(info.get("crs"))
        if not all(crs.equals(other, ignore_axis_order=True)
                   for other in (result.cloud.crs, result.ortho.crs)):
            raise InputError("점군 또는 정사사진 좌표계가 처리 기록과 다릅니다")
        if (result.cloud.count, result.ortho.width, result.ortho.height) != (
                info.get("points"), info.get("width"), info.get("height")):
            raise InputError("점 수 또는 정사사진 크기가 완료 기록과 다릅니다")
        result.photos = _read_photos(path / "images")
        if len(result.photos) != info.get("photos"):
            raise InputError("프로젝트 사본의 사진 수가 완료 기록과 다릅니다")
        if mode in ("A", "B"):
            result.marks = _read_marks(path)
        return result


def _read_marks(project):
    marks = {}
    lines = (project / "gcp_list.txt").read_text(encoding="utf-8").splitlines()
    for line in lines[1:]:
        fields = line.split(maxsplit=6)
        if len(fields) != 7:
            raise InputError("점 이름이나 픽셀 좌표가 누락되었습니다. 비교시험 입력을 다시 확인하세요")
        x, y = (float(number(field, "마킹 좌표")) for field in fields[3:5])
        marks.setdefault(fields[5], []).append((fields[6], x, y))
    return marks


def _read_photos(folder):
    photos = []
    for path in engine.photo_files(folder):
        try:
            photos.append(inspect_photo(path))
        except Exception as exc:
            raise InputError(f"사진을 읽을 수 없습니다. {path.name} ({exc})") from exc
    if not photos:
        raise InputError("선택한 폴더에 JPG 또는 JPEG 사진이 없습니다")
    return photos


def export_file(source: Path, destination: Path):
    """기존 파일과 원본은 덮어쓰지 않는다. 오류 시 이 호출로 생긴 사본만 정리한다."""
    if destination.suffix.lower() != source.suffix.lower():
        raise InputError(f"원래 형식인 {source.suffix} 확장자로 저장하세요")
    with source.open("rb") as src:
        try:
            target = destination.open("xb")
        except FileExistsError as exc:
            raise InputError("같은 이름의 파일이 있습니다. 새 이름이나 다른 폴더를 선택하세요") from exc
        try:
            with target:
                shutil.copyfileobj(src, target, length=1024 * 1024)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
    return destination
