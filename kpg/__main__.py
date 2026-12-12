import argparse
import csv
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from pyproj.exceptions import ProjError
import yaml

from . import __version__
from .compare import compare_sections, parse_runs
from .config import Config, InputError, number, positive, safe_output
from .dji_meta import FIELDS, inspect
from .field_tasks import TASKS, add_commands, run_command
from .gcp_writer import make_gcp
from .geo_writer import DETAIL_FIELDS, make_geo
from .odx_report import odx_report
from .operations import add_operations
from .report import Run, publish, write_csv
from .sections import cross_sections
from .verify_ab import verify_ab


def _cloud_index(args, cmd):
    if (args.nearest is None) != (args.radius is None):
        cmd.error("--nearest E N과 --radius를 함께 지정하세요")
    if args.nearest is not None:
        try:
            east = float(number(args.nearest[0], "동쪽 좌표 E"))
            north = float(number(args.nearest[1], "북쪽 좌표 N"))
            radius = positive(args.radius, "검색 반경")
        except InputError as exc:
            cmd.error(str(exc))

    from .cloud_index import open_index

    try:
        index = open_index(args.cloud, cache_dir=args.cache_dir, log=print)
        action = "재사용" if index.reused else "생성"
        print(f"점군 색인 {action}  원본 {index.count:,}점  {len(index.sizes):,}페이지  좌표계 {index.crs}")
        print(f"색인 폴더 {index.folder}")
        unit = "m"
        if index.crs == "미지정":
            unit = "원본 좌표 단위"
            print("경고: 좌표계가 미지정입니다. 반경과 거리는 원본 좌표 단위로 해석하세요.", file=sys.stderr)
        if args.nearest is None:
            return 0
        from .cloud_query import nearest

        hit = nearest(index, east, north, radius)
        index.check_source()
        if hit is None:
            print(f"반경 {radius:.15g} {unit} 안에 점이 없습니다.")
            return 3
        e, n, z = hit.xyz
        print(f"원본 점 번호 {int(hit.id) + 1}  E={e:.15g}  N={n:.15g}  Z={z:.15g}  "
              f"평면 거리 {hit.distance:.9g} {unit}  분류 {hit.classification}")
        return 0
    except (OSError, ValueError, ProjError) as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("점군 색인 작업을 중단했습니다", file=sys.stderr)
        return 130


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m kpg", description="관보 드론 사진측량과 점군 비교시험")
    parser.add_argument("--version", action="version", version=__version__)
    commands = parser.add_subparsers(dest="command", required=True)
    add_commands(commands)
    add_operations(commands)
    cloud_cmd = commands.add_parser(
        "cloud-index", help="LAS/LAZ 색인 생성과 원본 점 검색",
        description="LAS/LAZ의 색인을 만들거나 재사용합니다. 평면 검색 시 원본 점 번호는 1부터 셉니다.",
        epilog="종료 코드 0은 성공, 1은 처리 오류, 2는 인수 오류, 3은 반경 내 점 없음입니다.",
    )
    cloud_cmd.add_argument("--cloud", type=Path, required=True, metavar="PATH", help="원본 LAS/LAZ 파일")
    cloud_cmd.add_argument("--cache-dir", type=Path, metavar="DIR", help="색인을 저장하고 재사용할 폴더")
    cloud_cmd.add_argument("--nearest", nargs=2, metavar=("E", "N"), help="점군 좌표계의 동·북 좌표에서 최근접점 검색")
    cloud_cmd.add_argument("--radius", metavar="METERS", help="평면 검색 반경 (m, --nearest 사용 시 필수)")
    process_cmd = commands.add_parser("process", help="ODX 사진 정렬, 점군과 정사사진 생성 (Docker)")
    source = process_cmd.add_mutually_exclusive_group(required=True)
    source.add_argument("--photos", type=Path, help="예비 처리할 JPG 폴더 (현장 비교용으로 사용 불가)")
    source.add_argument("--verified", type=Path, help="verify-ab 실행 폴더 (비교시험)")
    process_cmd.add_argument("--side", choices=("A", "B"), help="비교시험 A 또는 B")
    process_cmd.add_argument("--quality", choices=("medium", "high"), default="high", help="점군 품질 (기본 high)")
    process_cmd.add_argument("--resolution", type=float, default=5.0, help="정사사진 해상도 1~50 cm/픽셀 (기본 5)")
    process_cmd.add_argument("--concurrency", type=int, default=4, help="동시 처리 수 1~8 (기본 4)")
    process_cmd.add_argument("--no-ground", action="store_true", help="예비 처리에서 지면 분류 끄기")
    process_cmd.add_argument("--output", type=Path, required=True, help="입력과 분리한 상위 출력 폴더")
    for name in ("inspect-photos", "make-gcp", "make-geo", "verify-ab", "odx-report", "cross-sections", "compare-sections"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--config", type=Path, required=True, help="현장 설정 YAML 파일")
        if name == "verify-ab":
            cmd.add_argument("--a", type=Path, required=True, help="A 시험 프로젝트 폴더(images, gcp_list.txt, geo.txt)")
            cmd.add_argument("--b", type=Path, required=True, help="B 시험 프로젝트 폴더")
            cmd.add_argument("--selection", type=Path, help="make-geo 후보 실행 폴더")
            cmd.add_argument("--gcp-run", type=Path, help="--selection으로 성공한 make-gcp 실행 폴더")
        elif name == "odx-report":
            cmd.add_argument("--project", type=Path, required=True, help="ODX 처리가 끝난 프로젝트 폴더")
            cmd.add_argument("--verified", type=Path, help="이 입력을 확인한 verify-ab 성공 실행 폴더")
            cmd.add_argument("--pair", type=Path, help="짝이 되는 시험(A면 B, B면 A)의 ODX 프로젝트 폴더. "
                                                       "두 처리의 옵션이 force-gps 말고 같은지 대조한다")
        elif name == "compare-sections":
            cmd.add_argument("--run", action="append", metavar="이름=폴더",
                             help="비교할 cross-sections 실행 폴더와 그 이름(영문). 두 번 이상 쓴다. 첫 번째가 기준")
        elif name not in ("inspect-photos", "cross-sections"):
            cmd.add_argument("--selection", type=Path, help="이전 make-geo 실행 폴더")
            cmd.add_argument("--processing-dir", type=Path, help="ODX에 전달할 실제 images 폴더")
        if name == "make-gcp":
            cmd.add_argument("--preview", action="store_true", help="점별 PNG 검수 이미지 작성")
    args = parser.parse_args(argv)
    # 한국어 Windows에서 출력을 파일이나 다른 프로그램으로 넘기면 CP949로 쓴다. CP949에 없는 글자(사진명·경로에 섞일 수
    # 있다)가 하나라도 있으면 처리가 다 끝난 뒤에 출력에서 죽으므로, 그런 글자는 \uXXXX로 바꿔 쓴다.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    if args.command in TASKS or hasattr(args, "operation"):
        try:
            if hasattr(args, "operation"):
                return args.operation(args)
            print(f"완료: {run_command(args)}")
            return 0
        except ImportError as exc:
            print(f"requirements-desktop.txt를 설치하세요. {exc}", file=sys.stderr)
            return 1
        except (OSError, ValueError, ProjError, csv.Error, yaml.YAMLError, RuntimeError) as exc:
            print(f"오류: {exc}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print("현장 작업을 중단했습니다", file=sys.stderr)
            return 130
    if args.command == "cloud-index":
        return _cloud_index(args, cloud_cmd)
    if args.command == "process":
        from .engine import process, verified_photos

        if bool(args.verified) != bool(args.side):
            process_cmd.error("--verified와 --side는 함께 지정하세요")
        try:
            photos = args.photos or verified_photos(args.verified, args.side)
            project = process(photos, args.output, verified=args.verified, side=args.side, quality=args.quality,
                              ground=not args.no_ground, resolution=args.resolution, concurrency=args.concurrency)
            print(f"완료: {project}")
            return 0
        except (OSError, ValueError, ImportError) as exc:
            print(f"오류: {exc}", file=sys.stderr)
            return 1
        except KeyboardInterrupt:
            print("사진측량을 중단했습니다", file=sys.stderr)
            return 130
    for key in ("selection", "processing_dir", "a", "b", "gcp_run", "project", "verified", "pair"):
        value = getattr(args, key, None)
        setattr(args, key, value.resolve() if value is not None else None)
    run = None
    try:
        cfg = Config.load(args.config)
        root = safe_output(cfg, args.command, getattr(args, "selection", None), getattr(args, "processing_dir", None))
        if args.command == "compare-sections":
            args.run = [(label, Path(folder).resolve()) for label, folder in parse_runs(args.run)]
        others = [folder for _, folder in args.run] if args.command == "compare-sections" else []
        for project in (*(getattr(args, key, None) for key in ("a", "b", "gcp_run", "project", "verified", "pair")), *others):
            if project is not None and (root.is_relative_to(project) or project.is_relative_to(root / args.command)):
                raise InputError(f"출력과 대조 대상 경로가 겹칩니다: {root} / {project}")
        run = Run(root, args.command, cfg)
        run.summary(f"실행 폴더 {run.path}")
        if args.command == "inspect-photos":
            write_csv(run.path / "photos_meta.csv", FIELDS, [])
        if args.command == "make-geo":
            write_csv(run.path / "geo_detail.csv", DETAIL_FIELDS, [])
        with TemporaryDirectory(prefix=".work-", dir=run.path) as tmp:
            stage = Path(tmp)
            if args.command == "inspect-photos":
                inspect(cfg, run)
                status = "사진 메타데이터 점검"
            elif args.command == "make-gcp":
                status = make_gcp(cfg, run, stage, args)
            elif args.command == "verify-ab":
                status = verify_ab(cfg, run, stage, args)
            elif args.command == "odx-report":
                status = odx_report(cfg, run, stage, args)
            elif args.command == "cross-sections":
                status = cross_sections(cfg, run, stage, args)
            elif args.command == "compare-sections":
                status = compare_sections(cfg, run, stage, args)
            else:
                status = make_geo(cfg, run, stage, args)
            if not run.errors:
                run.verify_inputs()
                run.diagnostics()
                publish(run, stage)
                warnings = sum(row["level"] == "WARNING" for row in run.rows)
                run.summary(f"성공: {status} (경고 {warnings}건)")
                return 0
    except (OSError, ValueError, csv.Error, yaml.YAMLError, ProjError) as exc:
        if run is None:
            print(f"오류: {exc}", file=sys.stderr)
            return 2
        run.error("input_error", exc)
    run.diagnostics()
    for row in run.rows:
        if row["level"] == "ERROR":
            print(f"오류 [{row['code']}] {row.get('image') or row.get('point') or ''} {row['message']}", file=sys.stderr)
    run.summary(f"실패: 오류 {run.errors}개. 이번 실행의 진단표와 run_log.txt를 확인하세요")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
