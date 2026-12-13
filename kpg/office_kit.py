"""현장 작업 메뉴와 명령행에서 같은 실행기를 사용한다."""
from pathlib import Path


def run(action, output, *, matic=None, rp=None, sizes=None, config=None, cancel=None, progress=None):
    if action == "inventory":
        from .office_inventory import inventory
        return inventory(output, matic, rp, cancel, progress)
    if action == "benchmark":
        from .office_benchmark import benchmark, SIZES
        return benchmark(output, SIZES if sizes is None else sizes, cancel, progress)
    if action == "demo":
        from .precision_report import demo
        return demo(output, cancel, progress)
    if action == "files" and config is not None:
        from .precision_files import compare_files
        return compare_files(output, config, cancel, progress)
    if action == "compare" and config is not None:
        from .precision_inputs import compare
        return compare(output, config, cancel, progress)
    raise ValueError("대조할 설정을 지정하세요")


def summary(record):
    if "steps" in record:
        return f"관찰할 작업 {len(record['steps'])}개 · 자료 목록 {len(record['files']):,}개 · 엑셀 노란 칸을 채우세요."
    if "runs" in record:
        return "\n".join(f"{r['points']:,}점   {r['elapsed_s']:.2f}초   최대 {r['peak_mib']:.1f} MiB   "
                         f"삼각형 {r['faces']:,}개" for r in record["runs"])
    def value(x):
        return f"{x:.3f}" if x is not None else "보류"
    lines = [f"{r['run']}   공통 검사점 {r['common']}/{r['independent']}   "
             f"수평 RMSE {value(r['horizontal_rmse_m'])} m   표고 RMSE {value(r['vertical_rmse_m'])} m"
             for r in record["statistics"]]
    if record["terrain"]:
        lines.append(f"실측 횡단과 지형 {len(record['terrain'])-1}개 대조 · 실무 허용값 미검토")
    if record.get("candidates"):
        lines.append(f"보완측량 후보 {len(record['candidates'])}건 · 처리판과 격자별로 집계")
    if record.get("layers") and not record["terrain"]:
        lines.append("지형끼리 비교 · 실측 횡단이 없어 토량과 횡단 오차는 미산정")
    return "\n".join(lines + record["holds"])


def command(args):
    folder, data = run(args.action, args.output, matic=getattr(args, "matic", None), rp=getattr(args, "rp", None),
                       sizes=getattr(args, "sizes", None), config=getattr(args, "config", None), progress=print)
    print(summary(data))
    print("결과 폴더", folder)
    return 0


def add_office(commands):
    kit = commands.add_parser("office-kit", help="Matic·RP 작업 기록, 점군 성능과 정밀도 대조")
    actions = kit.add_subparsers(dest="action", required=True)
    for key, title in (("inventory", "작업 대응표와 파일 목록"), ("benchmark", "합성 점군 성능 측정"),
                       ("compare", "검사점·지형·토공량 대조"), ("demo", "정밀도 합성 실습")):
        parser = actions.add_parser(key, help=title)
        parser.add_argument("--output", required=True, type=Path, help="결과를 따로 만들 상위 폴더")
        if key == "inventory":
            parser.add_argument("--matic", type=Path, help="Matic 폴더")
            parser.add_argument("--rp", type=Path, help="RP 폴더")
        elif key == "benchmark":
            parser.add_argument("--sizes", type=int, nargs="+", choices=(2000, 50000, 100000, 200000, 500000))
        elif key == "compare":
            parser.add_argument("--config", type=Path, required=True, help="대조표 compare.json")
        parser.set_defaults(operation=command)
