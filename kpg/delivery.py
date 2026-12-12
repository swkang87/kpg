"""납품용 ZIP. 등록된 성과품만 고르고 원본·편집 이력·현장 경로는 옮기지 않는다."""
from concurrent.futures import CancelledError
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile
import zipfile
import zlib

from . import __version__, evidence
from .config import InputError


# 폴더명이나 task.json의 자유 입력값에서 ZIP 안의 경로를 만들지 않는다.
TITLES = {"photo-quality": "사진 품질 점검", "camera-audit": "카메라 보정 검수", "tin": "제약 삼각망",
          "landform": "지형 분석", "elevation-change": "시기별 지형 변화",
          "cloud-edit": "점군 편집", "cloud-tiles": "점군 타일", "terrain": "지형 모델", "quality-report": "품질 검토",
          "earthwork": "토공량", "cad-sheets": "종횡단 도면", "ortho-edit": "정사사진 벡터",
          "field-compare": "결과 비교", "coverage": "사진측량 정밀 검수", "cloud-classify": "자동 분류 후보",
          "surface-edit": "지형 편집과 단면", "road-features": "승인 지형지물",
          "civil-sheets": "평면·종단·횡단 도면", "volume-methods": "토공량 3방법 비교"}
_LANDFORM = ("slope", "aspect", "hillshade", "flow_direction", "flow_area", "depression")
LIGHT = {
    "photo-quality": ("photo_quality.png",),
    "camera-audit": ("camera_audit.png", "camera_models.csv"),
    "tin": ("tin.png", "tin.dxf", "tin.xml", "tin_checks.csv"),
    "landform": ("landform.png", "summary.csv") + tuple(s + ".png" for s in _LANDFORM),
    "elevation-change": ("change.png", "periods.csv", "zones.csv", "changes.xlsx"),
    "surface-edit": ("preview.png", "difference.png", "edits.csv", "edits.dxf",
                     "section.csv", "section.dxf", "section.png"),
    "cloud-classify": ("candidates.png", "candidate_counts.csv"),
    "coverage": ("coverage.png", "density.png", "review.png", "areas.csv"),
    "cloud-tiles": ("tiles.png", "tiles.csv"),
    "cloud-edit": (),
    "terrain": ("dsm.png", "dtm.png", "slope.png", "hillshade.png", "contours.dxf", "tin.dxf", "terrain.xml"),
    "quality-report": ("quality.png", "quality.pdf", "quality_points.csv", "quality_reference.csv"),
    "earthwork": ("earthwork.xlsx", "difference.png", "summary.csv", "sections.csv", "intervals.csv"),
    "road-features": ("feature_approved.png", "feature_approved.dxf", "feature_approved.csv"),
    "civil-sheets": ("civil_sheets.pdf", "civil_sheets.dxf", "plan_world.dxf", "levels.csv",
                     "pages.csv", "origins.csv", "features.csv", "print_check.csv"),
    "volume-methods": ("methods.png", "volume_map.png", "methods.csv", "intervals.csv",
                       "stations.csv", "volumes.xlsx"),
    # measured_compare.csv에는 실측 원본 E,N,H가 한 행에 함께 들어 있어 제외한다.
    "cad-sheets": ("section_plan.dxf", "profile.dxf", "sections.dxf", "section_sheets.dxf",
                   "section_plan.png", "profile.png", "sections.png", "section_sheets.png",
                   "section_summary.csv", "profile.csv", "section_profile.csv", "height_review.csv",
                   "measured_steps.csv", "measured_summary.csv"),
    "ortho-edit": ("preview.png", "vertices.csv", "vectors.dxf", "vectors.geojson"),
    "field-compare": ("compare.csv", "compare_points.csv", "compare_conditions.csv", "compare.xlsx", "compare.png"),
}
DATA = {"landform": tuple(s + ".tif" for s in _LANDFORM),
        "elevation-change": ("change.tif", "zones.tif", "first_middle.tif", "middle_last.tif"),
        "cloud-classify": ("edited.laz",), "coverage": ("coverage.tif",),
        "surface-edit": ("edited.tif", "difference.tif"),
        "cloud-edit": ("edited.las", "edited.laz"), "ortho-edit": ("edited.tif",),
        "terrain": ("dsm.tif", "dtm.tif", "slope.tif", "hillshade.tif"), "earthwork": ("difference.tif",)}
MANIFEST = "manifest.json"
INDEX = "납품목록.txt"
FORMAT = "KPG-delivery-1"
MAX_SOURCES = 99
MAX_PRODUCTS = 5000
TILE = re.compile(r"T[0-9]{4}\.la[sz]")
SHEET = re.compile(r"(?:plan|profile|sections)_[0-9]{3}\.png")
BLOCK = 1024 * 1024
VERSION = re.compile(r"[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4}")
DIGEST = re.compile(r"[0-9a-f]{64}")


def _check(cancel):
    if cancel is not None and cancel.is_set():
        raise CancelledError("납품 파일 작업을 중단했습니다")


def _require(value, message):
    if not value:
        raise InputError(message)


def _plain(path, directory=False):
    """심볼릭 링크, Windows 정션, 일반 파일의 하드 링크를 거부한다."""
    info = path.lstat()
    linked = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ok = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    _require(ok and not linked, f"링크가 아닌 일반 폴더와 파일만 사용할 수 있습니다. {path.name}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _directory(path, *, create=False):
    path = Path(path).absolute()
    for part in (*reversed(path.parents), path):
        if create and not part.exists():
            part.mkdir(exist_ok=True)
        _plain(part, directory=True)
    return path.resolve(strict=True)


def _names(task, data):
    return LIGHT[task] + (DATA.get(task, ()) if data else ())


def _numbered(task, data, name):
    return ((task == "cloud-tiles" and data and TILE.fullmatch(name))
            or (task == "civil-sheets" and SHEET.fullmatch(name)))


@dataclass(frozen=True)
class _Item:
    path: Path
    name: str
    task: str
    version: str | None
    stamp: tuple
    expected: str | None

    def check(self):
        _require(_directory(self.path.parent) == self.path.parent and _plain(self.path) == self.stamp,
                 f"작업 중 성과품이 변경됐습니다. {self.name}")


def _catalog(folder, *, verify, cancel):
    markers = [folder / name for name in ("task.json", "edits.json")
               if (folder / name).exists() or (folder / name).is_symlink()]
    _require(markers, "task.json 또는 edits.json이 있는 KPG 결과 폴더를 선택하세요")
    marker = markers[0]
    stamp = _plain(marker)
    record = evidence.read_record(marker)
    if len(markers) == 2:
        _require(record.get("command") == "cloud-classify" and isinstance(record.get("artifacts"), dict)
                 and {"edits.json", "edited.laz"} <= record["artifacts"].keys(), "중복된 작업 기록입니다")
    if marker.name == "task.json":
        task = record.get("command")
        _require(record.get("format") == "KPG-result-1" and isinstance(task, str)
                 and task in TITLES and task not in ("cloud-edit", "ortho-edit"), "지원하는 현장 작업 결과가 아닙니다")
        version = record.get("version")
        hashed = record.get("artifacts")
        if version != "0.10.0" or "artifacts" in record:
            _require(isinstance(hashed, dict), "성과품 해시가 없는 결과입니다")
        if verify:
            _require(evidence.verify_result(folder, cancel=cancel) == record,
                     "검증 중 작업 기록이 바뀌었습니다")
    elif record.get("format") == "KPG-ORTHO-1":
        task, version, hashed = "ortho-edit", None, None
        _require(isinstance(record.get("source"), dict) and isinstance(record.get("state"), dict),
                 "정사사진 편집 기록을 확인하세요")
    else:
        task, version = "cloud-edit", record.get("kpg")
        result = record.get("result")
        _require(record.get("version") == 1 and isinstance(result, dict)
                 and result.get("name") in DATA[task] and isinstance(result.get("sha256"), str)
                 and DIGEST.fullmatch(result["sha256"]), "점군 편집 기록을 확인하세요")
        hashed = {result["name"]: result["sha256"]}
    if task != "ortho-edit":
        _require(isinstance(version, str) and VERSION.fullmatch(version), "KPG 버전 정보를 확인하세요")
    _require(_plain(marker) == stamp, "입력 기록이 변경됐습니다")
    return task, version, hashed, record.get("summary"), marker, stamp


def _collect(sources, include_data, *, verify=False, cancel=None, log=None):
    _require(type(include_data) is bool, "점군·격자를 포함할지 확인하세요")
    _require(1 <= len(sources) <= MAX_SOURCES, f"결과 폴더를 1~{MAX_SOURCES}개 선택하세요")
    files, records = [], {}
    count = 0
    for path in sources:
        _check(cancel)
        folder = _directory(path)
        _require(folder not in records, "같은 결과 폴더가 두 번 선택됐습니다")
        task, version, hashed, summary, marker, stamp = _catalog(folder, verify=verify, cancel=cancel)
        records[folder] = marker, stamp
        if task == "cloud-edit" and not include_data:
            if log:
                log("경량 납품에서 편집 점군을 제외합니다.")
            continue
        count += 1
        before = len(files)
        products = _names(task, include_data)
        if task == "road-features":
            _require(isinstance(hashed, dict) and set(products) <= hashed.keys(),
                     "승인한 지형지물이 없습니다. 검토를 마친 결과를 선택하세요")
        if (task == "cloud-tiles" and include_data) or task == "civil-sheets":
            _require(isinstance(hashed, dict), "타일 또는 도면 목록을 확인하세요")
            products += tuple(sorted(n for n in hashed if _numbered(task, include_data, n)))
        for name in products:
            if name == "quality.pdf":
                # 사진 정렬 누락 시 3쪽에 작업 로그 원문과 절대 경로가 들어갈 수 있다.
                alignment = summary.get("alignment") if isinstance(summary, dict) else None
                if (not isinstance(alignment, dict) or type(alignment.get("missing")) is not int
                        or alignment["missing"] != 0 or alignment.get("missing_images")):
                    if log:
                        log("누락 사진 로그가 들어갈 수 있는 품질 PDF를 제외합니다.")
                    continue
            if hashed is not None and name not in hashed:
                continue
            product = folder / name
            if hashed is None and not (product.exists() or product.is_symlink()):
                continue
            stamp = _plain(product)
            _require(stamp[2] > 0, f"빈 성과품은 납품할 수 없습니다. {name}")
            files.append(_Item(product, f"{count:02d}-{task}/{name}", task, version,
                               stamp, hashed[name] if hashed is not None else None))
        _require(len(files) > before, f"납품할 수 있는 {TITLES[task]} 성과품이 없습니다")
    _require(files, "점군을 납품하려면 점군·격자 포함을 선택하세요")
    _require(len(files) <= MAX_PRODUCTS, "한 ZIP에는 최대 5,000개까지 담을 수 있습니다. 결과를 나누어 주세요")
    return files, records


def plan(sources: list[Path], *, include_data=False) -> list[str]:
    """성과품 이름만 미리 본다. 실제 작업에서 입력 해시와 완성된 ZIP을 대조한다."""
    files, _ = _collect(sources, include_data)
    return [item.name for item in files]


def _index(manifest):
    entries = manifest["files"]
    lines = [f"KPG {manifest['version']}   납품 성과품 목록", "",
             f"성과품 {len(entries):,}개    원본 크기 합계 {sum(r['size'] for r in entries):,} 바이트",
             "결과물에 현장 좌표와 점명 등이 포함될 수 있습니다. 전달 범위와 수신자를 확인하세요.",
             "SHA-256은 매체 복사 후 파일 대조용입니다. 발행자나 실측 정확도를 보증하지 않습니다.",
             "정렬 누락으로 작업 로그 노출 우려가 있는 품질 PDF는 제외합니다.", ""]
    for row in entries:
        lines.append(f"{row['title']}   {row['path']}    {row['size']:,} 바이트")
        lines.append(f"SHA-256   {row['sha256']}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def _json(manifest):
    return (json.dumps(manifest, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _stream(src, size, cancel, dest=None):
    h = sha256()
    count = 0
    while True:
        _check(cancel)
        chunk = src.read(BLOCK)
        if not chunk:
            break
        h.update(chunk)
        count += len(chunk)
        if dest is not None:
            dest.write(chunk)
    _require(count == size, "성과품 크기가 기록과 다릅니다")
    return h.hexdigest()


def _pack(archive, files, include_data, cancel, log):
    entries = []
    for item in files:
        log(f"납품 파일 추가   {item.name}")
        _check(cancel)
        item.check()
        size = item.stamp[2]
        info = zipfile.ZipInfo(item.name)
        info.file_size = size
        # 큰 LAZ·TIFF·PNG 등은 이미 압축돼 있다. 텍스트와 도면만 압축한다.
        if item.path.suffix in (".csv", ".xml", ".geojson", ".dxf", ".las"):
            info.compress_type = zipfile.ZIP_DEFLATED
        with item.path.open("rb") as src, archive.open(info, "w") as dst:
            item.check()
            digest = _stream(src, size, cancel, dst)
        item.check()
        _require(item.expected is None or digest == item.expected, f"성과품 해시가 다릅니다. {item.name}")
        entries.append(dict(path=item.name, size=size, sha256=digest, task=item.task, title=TITLES[item.task],
                            source_version=item.version))
    manifest = dict(format=FORMAT, version=__version__, include_data=include_data, files=entries)
    archive.writestr(MANIFEST, _json(manifest))
    archive.writestr(INDEX, _index(manifest))


def create(sources: list[Path], output: Path, *, include_data=False, cancel=None, log=print) -> Path:
    """상위 폴더 안에 기존 파일과 겹치지 않는 ZIP을 새로 만들고 다시 읽어 검사한다."""
    _check(cancel)
    log("좌표와 점명이 포함될 수 있습니다. 납품 전에 수신자와 전달 범위를 확인하세요.")
    files, records = _collect(sources, include_data, verify=True, cancel=cancel, log=log)
    target = Path(output).resolve()
    _require(not any(target.is_relative_to(folder) for folder in records),
             "원본 결과 폴더 밖에 납품 ZIP을 저장하세요")
    target = _directory(output, create=True)
    stream = NamedTemporaryFile(dir=target, prefix="KPG-delivery-", suffix=".zip", delete=False)
    path = Path(stream.name)
    try:
        with stream, zipfile.ZipFile(stream, "w") as archive:
            _pack(archive, files, include_data, cancel, log)
        verify(path, cancel=cancel, log=log)
        for item in files:
            item.check()
        for marker, stamp in records.values():
            _require(_plain(marker) == stamp, "입력 기록이 변경됐습니다")
        _check(cancel)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return path


def _manifest(archive, items):
    _require({MANIFEST, INDEX} <= items.keys(), "납품 기록 또는 목록이 없습니다")
    _require(max(items[n].file_size for n in (MANIFEST, INDEX)) < 2 * BLOCK, "납품 기록이 너무 큽니다")
    raw = archive.read(MANIFEST)
    data = json.loads(raw.decode("utf-8"))
    _require(isinstance(data, dict) and set(data) == {"format", "version", "include_data", "files"}
             and data["format"] == FORMAT and isinstance(data["version"], str) and VERSION.fullmatch(data["version"])
             and type(data["include_data"]) is bool and isinstance(data["files"], list)
             and len(data["files"]) == len(items)-2 > 0 and _json(data) == raw,
             "납품 기록 형식이 잘못됐습니다")
    names, groups = set(), {}
    for row in data["files"]:
        _require(isinstance(row, dict) and set(row) == {"task", "source_version", "title", "path", "size", "sha256"},
                 "납품 기록에 잘못된 파일 정보가 있습니다")
        task, name, version = row["task"], row["path"], row["source_version"]
        _require(isinstance(task, str) and task in TITLES and row["title"] == TITLES[task]
                 and isinstance(name, str) and name in items and name not in names
                 and type(row["size"]) is int and row["size"] == items[name].file_size > 0
                 and isinstance(row["sha256"], str) and DIGEST.fullmatch(row["sha256"]),
                 "성과품 이름, 크기 또는 해시 기록이 잘못됐습니다")
        _require(version is None if task == "ortho-edit" else isinstance(version, str) and VERSION.fullmatch(version),
                 "출처 버전이 잘못됐습니다")
        number, sep, filename = name.partition("/")
        _require(sep and re.fullmatch(r"[0-9]{2}-" + re.escape(task), number)
                 and (_numbered(task, data["include_data"], filename) or filename in _names(task, data["include_data"])),
                 "허용되지 않은 ZIP 경로입니다")
        group = int(number[:2])
        _require(group > 0 and groups.setdefault(group, (task, version)) == (task, version),
                 "성과품 작업 번호 또는 버전이 서로 다릅니다")
        names.add(name)
    _require(set(groups) == set(range(1, len(groups)+1)) and names | {MANIFEST, INDEX} == items.keys()
             and archive.read(INDEX) == _index(data),
             "성과품 목록과 ZIP의 내용이 다릅니다")
    return data


def verify(path: Path, *, cancel=None, log=print) -> dict:
    """ZIP을 디스크에 풀지 않고 내부 경로·중복·목록과 각 파일의 CRC 및 SHA-256을 확인한다."""
    _check(cancel)
    path = Path(path)
    _directory(path.parent)
    stamp = _plain(path)
    try:
        # 작성기는 주석이나 실행용 앞부분을 넣지 않는다. 단순히 뒤에 붙인 데이터도 감지한다.
        with path.open("rb") as stream:
            stream.seek(max(0, stamp[2] - 22))
            _require(stream.read(4) == b"PK\x05\x06", "납품 ZIP의 끝 기록이 손상됐습니다")
        with zipfile.ZipFile(path, "r") as archive:
            items = {}
            _require(not archive.comment and 3 <= len(archive.filelist) <= MAX_PRODUCTS + 2
                     and archive.filelist[0].header_offset == 0,
                     "납품 ZIP의 파일 개수 또는 주석을 확인하세요")
            for info in archive.infolist():
                name = info.filename
                mode = stat.S_IFMT(info.external_attr >> 16)
                # ZIP64 외의 추가 필드에는 다른 압축 해제기가 우선하는 대체 파일명이 들어갈 수 있다.
                extra = info.extra
                zip64 = len(extra) in (12, 20, 28) and extra[:4] == bytes([1, 0, len(extra)-4, 0])
                _require(name == info.orig_filename and name not in items and not info.comment
                         and mode in (0, stat.S_IFREG) and not info.is_dir() and not info.flag_bits & 1
                         and not info.external_attr & 0x410 and (not extra or zip64)
                         and info.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED),
                         "ZIP에 중복 파일, 링크 또는 지원하지 않는 항목이 있습니다")
                items[name] = info
            manifest = _manifest(archive, items)
            for row in manifest["files"]:
                _check(cancel)
                log(f"납품 파일 검증   {row['path']}")
                with archive.open(row["path"]) as src:
                    digest = _stream(src, row["size"], cancel)
                _require(digest == row["sha256"], f"성과품 해시가 다릅니다. {row['path']}")
    except InputError:
        raise
    except (zipfile.BadZipFile, ValueError, NotImplementedError, RecursionError, EOFError, zlib.error) as exc:
        raise InputError("납품 ZIP 또는 기록이 손상됐습니다") from exc
    _check(cancel)
    _require(_plain(path) == stamp, "검증 중 ZIP이 변경됐습니다")
    return dict(count=len(manifest["files"]), size=sum(item["size"] for item in manifest["files"]))
