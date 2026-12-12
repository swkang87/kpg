"""사진 또는 verify-ab로 확정한 프로젝트를 별도 작업 폴더에서 ODX로 처리한다."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import tempfile
from threading import Thread
import time
from uuid import uuid4

from . import __version__
from .config import InputError, boolean, choice, decoded, number
from .dji_meta import photo_data
from .photo_identity import check_file, check_names, validate_identity, validate_names
from .process_monitor import Monitor, diagnosis
from .report import sha256
from .verify_ab import INPUT_FILES, check_gcp_run, check_inside, check_selection, read_project


IMAGE = "webodm/odx@sha256:f3f70cd9a0c4339eb5c52deb1e5d7e95d4988da69f92b6de3875d01067b5c949"
CLOUD = Path("odm_georeferencing/odm_georeferenced_model.laz")
ORTHO = Path("odm_orthophoto/odm_orthophoto.tif")
ANSI = re.compile(r"\x1b\[[0-9;]*[mK]")
WINDOW_FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(InputError):
    """사용자가 중단한 실행."""


def _check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise Cancelled("사진측량 처리를 중단했습니다")


def _regular(path):
    if path.is_symlink() or not path.is_file():
        raise InputError(f"일반 파일이 필요합니다: {path}")
    return path


def _folder(path):
    if path.resolve() != Path(os.path.abspath(path)) or not path.is_dir():
        raise InputError(f"링크가 아닌 실제 폴더를 선택하세요: {path}")
    return path.resolve()


def photo_files(photos: Path) -> list[Path]:
    """원본 폴더의 바로 아래에 있는 JPG만 이름순으로 돌려준다."""
    files = sorted(p for p in _folder(photos).iterdir() if p.suffix.lower() in (".jpg", ".jpeg"))
    for path in files:
        _regular(path)
    if files:
        validate_names(path.name for path in files)
    return files


def _manifest(verified):
    path = _regular(_folder(verified) / "ab_manifest.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("version") != 1 or any(
        not isinstance(data.get(key), dict) for key in ("images", "files", "counts", "projects")
    ):
        raise InputError(f"verify-ab 확인 기록의 형식이 잘못되었습니다: {path}")
    for key in ("selection", "gcp_run"):
        if not isinstance(data.get(key), str) or not Path(data[key]).is_absolute():
            raise InputError("비교시험은 --selection과 --gcp-run을 모두 지정한 verify-ab 결과가 필요합니다")
    return data


def _images(manifest, side):
    path = manifest["projects"].get(choice(side, ("A", "B"), "시험"))
    if not isinstance(path, str) or not Path(path).is_absolute():
        raise InputError(f"verify-ab 기록에 시험 {side} 프로젝트 경로가 없습니다")
    return _folder(Path(path) / "images")


def verified_photos(verified: Path, side: str, *, preview=False) -> Path:
    manifest = _manifest(verified)
    folder = _images(manifest, side)
    if preview:
        for name in INPUT_FILES:
            if sha256(_regular(folder.parent / name)) != manifest["files"].get(name):
                raise InputError(f"검증 후 {name} 내용이 달라져 마킹을 표시할 수 없습니다")
    return folder


class _Audit:
    """verify-ab의 대조 함수를 재사용하되 첫 오류에서 실행을 중단한다."""

    @staticmethod
    def error(code, message, **where):
        raise InputError(f"[{code}] {where.get('image', '')} {message}")

    @staticmethod
    def read(path):
        return decoded(_regular(path))[0]

    @staticmethod
    def digest(path):
        return sha256(_regular(path))


def _check_staged(project, manifest, side):
    audit = _Audit()
    staged = read_project(audit, side, project)
    if staged["images"] != manifest["images"] or staged["hashes"] != manifest["files"]:
        raise InputError(f"verify-ab 확인 이후 시험 {side}의 사진 또는 GCP·geo 파일 내용이 바뀌었습니다")
    if check_inside(audit, side, staged) != manifest["counts"]:
        raise InputError("verify-ab 확인 이후 사진 또는 마킹 수가 바뀌었습니다")
    selection = _folder(Path(manifest["selection"]))
    gcp_run = _folder(Path(manifest["gcp_run"]))
    try:
        files = check_selection(audit, selection, staged)
        gcp = check_gcp_run(audit, gcp_run, staged, files)
        original = gcp["selection"]
        for name in ("selection.json", "selected_photos.txt", "geo.txt"):
            if audit.digest(selection / name) != original.get(name):
                raise InputError(f"make-gcp 실행 당시의 선정 기록과 다릅니다: {name}")
    except (KeyError, TypeError, AttributeError) as exc:
        raise InputError("make-geo 또는 make-gcp 실행 기록의 형식을 확인하세요") from exc


def _stage(project, photos, manifest, side, cancel, expected_identity=None):
    images = project / "images"
    images.mkdir()
    for source in photos:
        _check_cancel(cancel)
        copy = images / source.name
        shutil.copyfile(_regular(source), copy)
        try:
            row = photo_data(copy, metadata=manifest is None)
        except (OSError, ValueError, SyntaxError, ZeroDivisionError, TypeError) as exc:
            raise InputError(f"사진을 읽을 수 없습니다: {copy.name} ({exc})") from exc
        if manifest is None:
            # 예비 처리에는 geo.txt가 없어 ODX가 사진 자체에서 온전한 위치를 읽어야 한다.
            origin = row["latitude_source"]
            if not origin or origin != row["longitude_source"]:
                raise InputError(f"{copy.name}: 사진의 위도와 경도가 모두 XMP 또는 모두 EXIF에 있어야 합니다")
            if abs(number(row["latitude"], "위도")) > 90 or abs(number(row["longitude"], "경도")) > 180:
                raise InputError(f"{copy.name}: 사진 위경도가 허용 범위를 벗어났습니다")
    if manifest:
        source_project = _images(manifest, side).parent
        for name in INPUT_FILES:
            shutil.copyfile(_regular(source_project / name), project / name)
        _check_staged(project, manifest, side)
    if expected_identity is not None:
        # A/B 사본은 위에서 이미 verify-ab의 SHA-256과 대조했다.
        if manifest:
            if manifest["images"] != expected_identity:
                raise InputError("저장한 원본 사진과 비교시험에서 검증한 사진이 다릅니다")
        else:
            staged = photo_files(images)
            check_names(staged, expected_identity)
            for path in staged:
                _check_cancel(cancel)
                check_file(path, expected_identity)
        check_names(photo_files(photos[0].parent), expected_identity)


def validate_options(quality, ground, resolution, concurrency):
    """정사사진 해상도는 cm/픽셀 단위의 요청값이다. 실제 해상도는 ODX가 원본 GSD로 제한한다."""
    choice(quality, ("high", "medium"), "점군 품질")
    boolean(ground, "지면 분류")
    if type(resolution) not in (float, int) or not 1 <= resolution <= 50:
        raise InputError("정사사진 해상도는 1~50 cm/픽셀 범위의 수여야 합니다")
    if type(concurrency) is not int or not 1 <= concurrency <= 8:
        raise InputError("동시 처리 수는 1~8 범위의 정수여야 합니다")


def _docker(project, options, mode, emit, cancel):
    # 실행별 이름으로 이 호출에서 시작한 컨테이너만 중단한다.
    name = f"kpg-{uuid4().hex}"
    # 정사사진용 2.5D 표면을 만든다. 별도 3D 메시용 Poisson 재구성은 생략한다.
    threads = str(options["concurrency"])
    command = ["docker", "run", "--rm", "--name", name, "-v", f"{project}:/datasets/kpg",
               "-e", f"OMP_NUM_THREADS={threads}", "-e", "OPENBLAS_NUM_THREADS=1",
               IMAGE, "--project-path", "/datasets", "kpg", "--max-concurrency", threads,
               "--pc-quality", options["quality"], "--skip-3dmodel",
               "--orthophoto-resolution", str(options["resolution"])]
    if options["ground"]:
        command.append("--pc-classify")
    if mode == "B":
        command.append("--force-gps")
    try:
        child = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                 encoding="utf-8", errors="replace", creationflags=WINDOW_FLAGS)
    except FileNotFoundError as exc:
        raise InputError("Docker를 찾지 못했습니다. Docker Desktop을 설치하고 실행하세요") from exc

    # Windows 파이프는 select로 기다릴 수 없다. 출력이 없는 동안에도 중단을 감지한다.
    lines = Queue()

    def collect():
        try:
            for line in child.stdout:
                lines.put(line.rstrip("\r\n"))
        finally:
            lines.put(None)

    reader = Thread(target=collect, daemon=True)
    reader.start()
    try:
        while True:
            _check_cancel(cancel)
            try:
                line = lines.get(timeout=0.2)
            except Empty:
                continue
            if line is None:
                break
            emit(ANSI.sub("", line))
        if child.wait() != 0:
            raise InputError(f"ODX 처리 실패 (종료 코드 {child.returncode}). Docker 상태와 process.log를 확인하세요")
    except BaseException:
        if child.poll() is None:
            # 이미지 다운로드 중이면 아직 중단할 컨테이너가 없어 클라이언트를 먼저 종료해야 한다.
            child.kill()
            child.wait()
            try:
                stopped = subprocess.run(["docker", "stop", "--time", "5", name], capture_output=True,
                                         timeout=20, creationflags=WINDOW_FLAGS)
                confirmed = stopped.returncode == 0 or b"No such container" in stopped.stderr
            except (OSError, subprocess.TimeoutExpired):
                confirmed = False
            if not confirmed:
                emit(f"컨테이너 중단 확인 필요: docker stop {name}")
        raise
    finally:
        reader.join()
        child.stdout.close()


def _check_alignment(project, expected, mode):
    """부분 재구성으로도 점군 파일이 생길 수 있다. 실제로 정렬된 사진 수를 확인한다."""
    path = _regular(project / "opensfm/stats/stats.json")
    try:
        stats = json.loads(path.read_text(encoding="utf-8"))["reconstruction_statistics"]
        initial, aligned = stats["initial_shots_count"], stats["reconstructed_shots_count"]
        if initial != expected or aligned != expected or stats["components"] != 1:
            raise InputError(f"사진 {expected}장 중 {aligned}장이 정렬되고 {stats['components']}개 묶음으로 "
                             "재구성됐습니다. 촬영 중복도와 누락 사진을 확인하세요")
        if mode in ("A", "B") and stats["has_gcp"] is not True:
            raise InputError("비교시험에서 기준점이 반영되지 않았습니다")
        return aligned
    except (KeyError, TypeError, json.JSONDecodeError) as exc:
        raise InputError("ODX 사진 정렬 통계를 읽을 수 없습니다") from exc


def _check_products(project, cancel):
    import laspy
    import rasterio

    # 잘린 LAZ와 GeoTIFF도 머리글은 읽힐 수 있어 실제 데이터를 일정량씩 확인한다.
    try:
        with laspy.open(_regular(project / CLOUD)) as cloud:
            count = 0
            for points in cloud.chunk_iterator(500_000):
                _check_cancel(cancel)
                count += len(points)
            if not count or count != cloud.header.point_count:
                raise InputError("점군이 비었거나 파일의 점 수가 맞지 않습니다")
            crs = cloud.header.parse_crs()
        with rasterio.open(_regular(project / ORTHO)) as raster:
            if raster.driver != "GTiff" or not raster.crs or raster.transform.is_identity:
                raise InputError("정사사진의 GeoTIFF 좌표 정보가 없습니다")
            if not crs or not crs.equals(raster.crs, ignore_axis_order=True):
                raise InputError("점군과 정사사진의 좌표계가 다르거나 비어 있습니다")
            for _, window in raster.block_windows(1):
                _check_cancel(cancel)
                raster.read(window=window)
            return dict(points=count, crs=crs.to_string(), width=raster.width, height=raster.height)
    except InputError:
        raise
    except Exception as exc:
        raise InputError(f"점군 또는 정사사진 파일을 읽을 수 없습니다: {exc}") from exc


def process(photos: Path, output: Path, *, quality="high", verified: Path | None = None,
            side="A", log=print, cancel=None, expected_photos=None, expected_identity=None,
            ground=True, resolution=5.0, concurrency=4, progress=None) -> Path:
    """성공하면 새 프로젝트 경로를 준다. 실패·중단 시 실행 기록을 보존한다."""
    _check_cancel(cancel)
    validate_options(quality, ground, resolution, concurrency)
    if verified is not None and (quality, ground, resolution, concurrency) != ("high", True, 5.0, 4):
        raise InputError("A/B 비교시험은 점군 품질 high, 지면 분류 사용, 정사사진 5 cm/픽셀, 동시 처리 수 4로 고정합니다")
    options = dict(quality=quality, ground=ground, resolution=float(resolution), concurrency=concurrency)
    sources = photo_files(photos)
    if expected_photos is not None and sources != expected_photos:
        raise InputError("미리 본 사진 목록이 바뀌었습니다. 원본 폴더를 다시 여세요")
    if expected_identity is not None:
        validate_identity(expected_identity)
        expected_identity = {name: digest.lower() for name, digest in expected_identity.items()}
        check_names(sources, expected_identity)
    if len(sources) < 3:
        raise InputError("사진측량에는 폴더 바로 아래에 겹쳐 찍은 JPG가 최소 3장 필요합니다")
    photos = photos.resolve()
    inputs = [photos]
    manifest = None
    if verified is None and side not in (None, "A"):
        raise InputError("시험을 지정하려면 verify-ab 실행 폴더가 필요합니다")
    if verified is not None:
        manifest = _manifest(verified)
        if photos != _images(manifest, side) or set(photos.iterdir()) != set(sources):
            raise InputError(f"verify-ab에서 확인한 시험 {side}의 images 폴더를 그대로 사용하세요")
        inputs.extend([verified.resolve(), Path(manifest["selection"]), Path(manifest["gcp_run"])])
        inputs.extend(_images(manifest, key).parent for key in ("A", "B"))
    mode = side if manifest else "raw"
    if Path(os.path.abspath(output)) != output.resolve():
        raise InputError(f"링크가 아닌 실행 결과 폴더를 선택하세요: {output}")
    output = output.resolve()
    for source in inputs:
        if source.is_relative_to(output) or output.is_relative_to(source):
            raise InputError(f"결과 폴더와 입력 경로가 겹칩니다: {output} / {source}")

    # 수 시간이 걸릴 수 있는 처리를 시작하기 전에 검수에 필요한 라이브러리부터 확인한다.
    try:
        import rasterio
    except ImportError as exc:
        raise InputError("정사사진 검사에 rasterio가 필요합니다. python -m pip install -r requirements-desktop.txt") from exc
    output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    started = time.monotonic()
    project = Path(tempfile.mkdtemp(prefix=f"{now:%Y%m%dT%H%M%SZ}-{mode}-", dir=output))
    info = dict(status="running", mode=mode, photos=len(sources), image=IMAGE, kpg_version=__version__, **options,
                started=now.isoformat(), source=str(photos), verified=str(verified.resolve()) if verified else None)
    monitor = Monitor(started, progress)
    info["stages"] = monitor.rows

    def save():
        temp = project / "process.json.tmp"
        temp.write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(project / "process.json")

    with (project / "process.log").open("w", encoding="utf-8", newline="\n") as stream:
        def emit(message):
            print(message, file=stream, flush=True)
            log(message)
            if monitor.observe(message):
                save()

        save()
        try:
            emit(f"실행 폴더 {project}")
            emit(f"사진 {len(sources)}장 복사 및 확인")
            _stage(project, sources, manifest, side, cancel, expected_identity)
            _check_cancel(cancel)
            emit(f"비교시험 {mode} 입력 확인 완료" if manifest else "사진 위치만 사용한 예비 처리입니다. 측량 성과 비교에는 쓸 수 없습니다")
            emit(f"ODX 실행 (점군 품질 {quality}, 지면 분류 {'사용' if ground else '해제'}, "
                 f"정사사진 요청 {resolution:g} cm/픽셀, 동시 처리 수 {concurrency})")
            _docker(project, options, mode, emit, cancel)
            _check_cancel(cancel)
            emit("점군 및 정사사진 확인")
            info["aligned"] = _check_alignment(project, len(sources), mode)
            info.update(_check_products(project, cancel))
            _check_cancel(cancel)
            emit("점군 및 정사사진 생성 완료")
            info["status"] = "success"
        except BaseException as exc:
            info.update(status="cancelled" if isinstance(exc, (Cancelled, KeyboardInterrupt)) else "failed",
                        error=str(exc))
            emit(f"중단: {exc}" if info["status"] == "cancelled" else f"오류: {exc}")
            if info["status"] == "failed":
                info["suggestion"] = diagnosis(exc, monitor.tail)
                emit("우선 점검  " + info["suggestion"])
            raise
        finally:
            info["duration_s"] = round(time.monotonic() - started, 3)
            monitor.finish(info["duration_s"])
            save()
    return project
