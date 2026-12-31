"""대화상자와 같은 실행기를 쓰는 연속 처리·성과품 관리 명령."""
from pathlib import Path

from .config import InputError


def add_operations(commands):
    from .trial_cli import add_trial
    from .office_kit import add_office
    add_trial(commands)
    add_office(commands)
    link = commands.add_parser("design-terrain", help="선택한 제약 삼각망을 도로·단지 설계 사본에 연결")
    link.add_argument("--source", type=Path, required=True, help="TIN 결과 폴더 또는 terrain.kpgtin")
    link.add_argument("--project", type=Path, required=True, help="도로 또는 단지 입력 JSON")
    link.add_argument("--output", type=Path, required=True, help="비교판을 저장할 위치")
    link.add_argument("--stage", required=True, choices=["pre_demo", "post_demo"], help="측량 시점 · 철거 전/후")
    link.add_argument("--reviewer", required=True, help="선택 담당자")
    link.add_argument("--reason", required=True, help="원본 선택 근거")
    link.set_defaults(operation=_terrain_link)
    widen = commands.add_parser("design-widen", help="관측 포장 폭으로 확장 대안과 저촉량 비교")
    source = widen.add_mutually_exclusive_group(required=True)
    source.add_argument("--project", type=Path, help="확장 검토 설정 widen.json")
    source.add_argument("--example", action="store_true", help="합성 가변폭 도로")
    source.add_argument("--terrain-example", action="store_true", help="두 측선 사이에 결측을 둔 합성 도로의 A~E안 비교")
    source.add_argument("--inspect", type=Path, help="현황 DXF 역할 후보와 지문")
    source.add_argument("--verify", type=Path, help="이전 결과 comparison.json과 파일 지문 검사")
    widen.add_argument("--output", type=Path, help="새 실행 폴더를 둘 위치")
    widen.add_argument("--previous", type=Path, help="이전 comparison.json")
    widen.add_argument("--issue", choices=list("ABCDE"), help="검토한 대안의 도서·토적표 생성")
    widen.add_argument("--reviewer", help="선택 도서를 검토한 담당자")
    widen.set_defaults(operation=_widen)
    plan = commands.add_parser("design-plan", help="현황 DXF에 도로 계획선과 간섭 후보를 표시한 사본 작성")
    source = plan.add_mutually_exclusive_group(required=True)
    source.add_argument("--project", type=Path, help="현황도 설계 설정 plan.json")
    source.add_argument("--example", action="store_true", help="합성 마을안길 확장 예제 발행")
    plan.add_argument("--output", type=Path, required=True, help="실행마다 새 폴더를 둘 상위 폴더")
    plan.set_defaults(operation=_plan)
    design = commands.add_parser("design-run", help="설계 야장과 토공선으로 양단면 토적표 계산")
    design.add_argument("--project", type=Path, required=True, help="설계 원본 design.json")
    design.add_argument("--output", type=Path, required=True, help="실행별 새 폴더를 만들 상위 폴더")
    design.add_argument("--transition-mode", choices=["existing_only", "warn_and_suggest"],
                        help="이번 실행의 전환점 정책. 원본 측점을 변경하지 않습니다")
    design.set_defaults(operation=_design)
    for name, help_text, action in (
        ("design-drawings", "도로 평면·종단·횡단 도면과 측점 대조표 일괄 발행", _drawings),
        ("design-sheets", "설계 입력 또는 판 이력에서 검토용 횡단 DXF, PDF와 PNG 작성", _design_sheets),
        ("design-ledger", "관보 표준 토적표와 재료별 수급 및 판별 증감 발행", _design_ledger),
        ("design-preflight", "납품 전 토적표·횡단 검수", _design_preflight),
        ("design-pipe", "관로·구조물 공제 및 재료별 토공 수급 검산", _design_pipe),
        ("design-coverage", "측점별 지형 피복과 보완측량 구간 검사", _design_coverage),
        ("design-reconcile", "측점 전후 정합과 포장 철거 후 토공량 검산", _design_reconcile),
        ("design-pair", "같은 입력에서 재현판·개선판 생성 및 수량 비교", _design_comparison),
        ("design-road", "도로 평면과 지형에서 종횡단을 만들고 양단면 토공량 계산", _design_road),
        ("design-ground", "설계 지형 표고와 독립 실측 점검, 보완 사본 생성", _design_ground),
        ("design-site", "단지 블록 계획고와 지형으로 횡단과 절성토량 계산", _design_site),
        ("design-alignment", "도로 교점과 반경으로 평면선형과 측점 계산", _design_alignment),
    ):
        task = commands.add_parser(name, help=help_text)
        task.add_argument("--project", type=Path, required=True, help="입력 JSON 파일")
        task.add_argument("--output", type=Path, required=True, help="결과를 둘 상위 폴더")
        task.set_defaults(operation=action)
        if name == "design-ground":
            task.add_argument("--registry", type=Path, help="보관자 관측 대장")
            task.add_argument("--bundle", help="보관자가 발급한 묶음 ID")
            task.add_argument("--proofs", type=Path, help="보관자가 검토한 재관측 증빙 JSON")
        if name == "design-drawings":
            task.add_argument("--template", type=Path, help="평면·종단 출력 서식 JSON")
            task.add_argument("--section-template", type=Path, help="횡단면도 출력 서식 JSON")
            task.add_argument("--previous", type=Path, help="이전 발행판의 road_sheets.json")
        if name in ("design-drawings", "design-ledger"):
            task.add_argument("--partial", action="store_true",
                              help="지형이 빈 도로에서 산정한 구간만 발행. 빠진 구간을 표시하고 전체 합계는 내지 않습니다")
        if name == "design-sheets":
            task.add_argument("--template", type=Path, help="횡단면도 출력 서식 JSON")
        if name == "design-ledger":
            task.add_argument("--previous", type=Path, help="이전 판의 ledger.json 결과")
        if name == "design-reconcile":
            task.add_argument("--previous", type=Path, help="이전 판의 station_map.json")
            task.add_argument("--ledger", type=Path, help="원표와 대응시킬 design-preflight의 report.json")
            task.add_argument("--reverse", action="store_true", help="원자료의 진행 방향 반전")
    check = commands.add_parser("design-sheet-check", help="편집한 횡단 DXF를 발행 기록과 검산")
    check.add_argument("--manifest", type=Path, required=True, help="원본 sheets.json")
    check.add_argument("--drawing", type=Path, required=True, help="검산할 DXF 사본")
    check.add_argument("--output", type=Path, required=True, help="비교 결과를 둘 상위 폴더")
    check.set_defaults(operation=_design_sheets)
    audit = commands.add_parser("design-audit", help="정리한 원표와 KPG 단면적 및 구간량 대조")
    audit.add_argument("--source", type=Path, required=True, help="KPG 계산 결과 JSON 또는 폴더")
    audit.add_argument("--reference", type=Path, required=True, help="원표를 공종별로 정리한 CSV 또는 XLSX")
    audit.add_argument("--output", type=Path, required=True, help="결과를 둘 상위 폴더")
    audit.set_defaults(operation=_design_audit)
    compare = commands.add_parser("design-compare", help="동일 입력을 쓴 두 계산판의 변경 전후 비교")
    compare.add_argument("--before", type=Path, required=True, help="변경 전 result.json")
    compare.add_argument("--after", type=Path, required=True, help="변경 후 result.json")
    compare.add_argument("--output", type=Path, required=True, help="결과를 둘 상위 폴더")
    compare.set_defaults(operation=_design_comparison)
    hatch = commands.add_parser("design-hatch", help="ZWCAD 연관 해칭 시험용 합성 DXF와 PNG 생성")
    hatch.add_argument("--output", type=Path, required=True, help="실행별 새 폴더를 만들 상위 폴더")
    hatch.set_defaults(operation=_hatch)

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

    pack = commands.add_parser("deliver", help="선택한 성과품을 새 납품 ZIP에 담고 재검증")
    pack.add_argument("--source", type=Path, action="append", required=True, help="결과 폴더. 여러 번 지정 가능")
    pack.add_argument("--output", type=Path, required=True, help="새 ZIP을 저장할 상위 폴더")
    pack.add_argument("--include-data", action="store_true", help="편집 점군, 정사사진, 표고 격자도 포함")
    pack.set_defaults(operation=_deliver)
    check = commands.add_parser("verify-delivery", help="기존 납품 ZIP의 파일 목록과 SHA-256 검사")
    check.add_argument("--source", type=Path, required=True, help="KPG 납품 ZIP")
    check.set_defaults(operation=_verify)


def _design(args):
    from .design_task import command
    return command(args)


def _design_comparison(args):
    from .design_task import comparison_command
    return comparison_command(args)


def _design_ground(args):
    from .design_ground import command
    return command(args)


def _widen(args):
    from .widen_task import command
    return command(args)


def _plan(args):
    from .plan_task import command
    return command(args)


def _drawings(args):
    from .road_sheets import command
    return command(args)


def _design_sheets(args):
    from .design_sheets import command
    return command(args)


def _design_ledger(args):
    from .design_ledger import command
    return command(args)


def _design_pipe(args):
    from .design_pipe import command
    return command(args)


def _design_coverage(args):
    from .design_coverage import command
    return command(args)


def _design_reconcile(args):
    from .design_reconcile import command
    return command(args)


def _design_preflight(args):
    from .preflight import command
    return command(args)


def _design_audit(args):
    from .design_audit import command
    return command(args)


def _design_site(args):
    from .design_site import command
    return command(args)


def _design_road(args):
    from .design_road import command
    return command(args)


def _design_alignment(args):
    from .design_alignment import command
    return command(args)


def _hatch(args):
    from .design_task import hatch_command
    return hatch_command(args)


def _deliver(args):
    from .delivery import create
    result = create(args.source, args.output, include_data=args.include_data)
    print(f"납품 ZIP 검증 완료  {result}")
    print("성과품에 실제 좌표와 점명 등이 들어갈 수 있습니다. 외부 공유 전에 확인하세요.")
    return 0


def _verify(args):
    from .delivery import verify
    record = verify(args.source)
    print(f"검증 완료  성과품 {record['count']:,}개  {record['size']:,} 바이트")
    return 0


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


def _terrain_link(args):
    from .terrain_select import command
    return command(args)
