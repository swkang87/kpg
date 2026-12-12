"""대화상자와 같은 실행기를 쓰는 연속 처리·성과품 관리 명령."""
from pathlib import Path

from .config import InputError


def add_operations(commands):
    pair = commands.add_parser("pair-run", help="검증된 사진으로 ODX A와 B를 연속 처리하고 비교")
    pair.add_argument("--source", type=Path, required=True, help="verify-ab 결과 폴더 또는 ab_manifest.json")
    pair.add_argument("--output", type=Path, required=True, help="새 실행을 둘 상위 폴더")
    pair.add_argument("--horizontal", type=float, help="수평 허용 오차(m)")
    pair.add_argument("--vertical", type=float, help="높이 허용 오차(m)")
    pair.set_defaults(operation=_pair)

    batch = commands.add_parser("batch", help="여러 현장 작업을 순서대로 실행하거나 이전 결과에서 재개")
    batch.add_argument("--plan", type=Path, help="일괄 작업 YAML")
    batch.add_argument("--output", type=Path, required=True, help="새 일괄 실행을 둘 상위 폴더")
    batch.add_argument("--resume", type=Path, help="성공한 결과를 재검사할 이전 실행 폴더")
    batch.add_argument("--keep-going", action="store_true", help="오류가 나도 독립 작업은 계속 실행")
    batch.set_defaults(operation=_batch)


def _pair(args):
    from .pair_run import run_pair
    path = run_pair(args.source, args.output, horizontal=args.horizontal, vertical=args.vertical)
    print(f"비교시험 완료  {path}")
    return 0


def _batch(args):
    from .batch import load_plan, previous_plan, read_batch, run_batch
    if args.plan is None and args.resume is None:
        raise InputError("--plan 또는 --resume을 지정하세요")
    jobs = load_plan(args.plan) if args.plan else previous_plan(args.resume)
    path = run_batch(jobs, args.output, keep_going=args.keep_going, resume=args.resume)
    status = read_batch(path)["status"]
    print(f"일괄 작업 기록  {path / 'batch.json'}")
    return {"completed": 0, "cancelled": 130, "failed": 1}[status]
