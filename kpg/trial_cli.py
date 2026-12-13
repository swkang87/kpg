"""보관자 전용 시험대장과 현황 사본 명령."""
from pathlib import Path


def add_trial(commands):
    task = commands.add_parser("design-trial", help="독립 시험 사전 등록·최초판 접수·개봉")
    actions = task.add_subparsers(dest="action", required=True)
    repeat = actions.add_parser("site-repeat", help="별도 담당자의 단지 입력 재계산과 지문 대조")
    repeat.add_argument("--intake", type=Path, required=True)
    repeat.add_argument("--project", type=Path, required=True)
    repeat.add_argument("--output", type=Path, required=True)
    repeat.set_defaults(operation=command)
    for key, text in (("site-demo", "합성 단지의 원표와 제출본 대조"),
                      ("site-import", "블록별 엑셀 원표 대응표로 단지 재현 검토"),
                      ("check-points", "처리 기록과 원측량표의 점 대응 검토"),
                      ("road-demo", "신규 도로의 두 단계 고정과 설계안 선정 연습"),
                      ("prepare", "신규 도로의 1단계 과업 고정"),
                      ("candidate", "설계안 계산 및 등록"), ("history", "설계판 순번과 지문 확인"),
                      ("lock", "2단계 설계 선정과 재계산")):
        p = actions.add_parser(key, help=text)
        p.set_defaults(operation=command)
        if key in ("prepare", "candidate", "history", "lock"):
            p.add_argument("--registry", required=True, type=Path)
        if key in ("history", "candidate", "lock"):
            p.add_argument("--trial", required=True)
        if key in ("site-import", "check-points", "prepare", "candidate"):
            p.add_argument("--project", type=Path, required=True)
        if key not in ("history", "prepare"):
            p.add_argument("--output", required=True, type=Path)
        if key == "prepare":
            p.add_argument("--parent")
            p.add_argument("--reason")
        if key == "lock":
            p.add_argument("--number", type=int, required=True)
            p.add_argument("--reason", required=True)
    demo = actions.add_parser("demo", help="공개 합성 단지의 사전 등록부터 최초 대조까지 실행")
    demo.add_argument("--project", type=Path, default=Path("examples/design/trial_protocol.json"))
    demo.add_argument("--output", type=Path, required=True)
    demo.set_defaults(operation=command)
    release = actions.add_parser("check-release", help="한글 경로 실행판 합성 재계산과 구판 경고 확인")
    release.add_argument("--output", required=True, type=Path)
    release.add_argument("--against", type=Path, help="개발판 verification.json")
    release.set_defaults(operation=command)
    check = actions.add_parser("audit", help="보관 대장·별도 기록·제출자 접수증 전수 대조")
    check.add_argument("--registry", type=Path, required=True)
    check.add_argument("--receipt", type=Path, action="append", default=[])
    check.set_defaults(operation=command)
    for name, title in (("rehearse", "보관·입력 분리 및 최초판·조정판 합성 연습"),
                        ("recover", "현지 이력 1건 복구 사본 대조"), ("deliver", "승인 DXF 1개만 인계"),
                        ("init", "새 비공개 보관 대장 생성"), ("bundle", "신규 관측 묶음 ID 발급"),
                        ("verify", "관측 이력과 보관 대장 최신판 대조"), ("handoff", "현황 DXF 사본 작성"),
                        ("freeze", "시험 범위·분모·조건 고정"), ("submit", "제출물 접수"),
                        ("open", "보관자 원표 개봉 및 대조"), ("review-site", "기존 단지 재현 검토 기록")):
        parser = actions.add_parser(name, help=title)
        parser.set_defaults(operation=command)
        if name in ("deliver", "rehearse"):
            parser.add_argument("--output", required=True, type=Path)
            if name == "deliver":
                parser.add_argument("--holder", required=True, type=Path)
            continue
        if name != "handoff":
            parser.add_argument("--registry", required=True, type=Path, help="보관자 전용 SQLite 파일")
        if name in ("init", "freeze", "handoff", "recover"):
            parser.add_argument("--project", required=True, type=Path, help="등록 설정 또는 사본 검수 JSON")
        if name in ("submit", "open", "review-site"):
            parser.add_argument("--trial", required=True, help="사전 등록 시험 ID")
        if name in ("submit", "handoff"):
            parser.add_argument("--source", required=True, type=Path, help="KPG 결과 또는 원도 DXF")
        if name in ("open", "handoff"):
            parser.add_argument("--output", required=True, type=Path)
        if name == "open":
            parser.add_argument("--adjusted-only", action="store_true", help="독립 자격을 포기하고 조정용으로 개봉")
            parser.add_argument("--submission", type=int, default=1)
            parser.add_argument("--adjustments", type=Path, help="개봉 후 조정용 제외 목록")
        if name in ("open", "submit"):
            parser.add_argument("--receipt", type=Path, action="append", default=[], help="별도 수령한 접수증 추가 대조")
        if name == "submit":
            parser.add_argument("--work", type=Path, help="작업시간 기록 JSON")
        if name == "bundle":
            parser.add_argument("--source", required=True, help="원관측 출처")
        if name == "verify":
            parser.add_argument("--bundle", required=True)
            parser.add_argument("--history", required=True, type=Path)
        if name == "recover":
            parser.add_argument("--output", required=True, type=Path)
            parser.add_argument("--bundle", required=True)
            parser.add_argument("--proofs", type=Path)
        if name in ("review-site", "recover"):
            parser.add_argument("--reviewer", required=True)
            parser.add_argument("--reason", required=True)


def command(args):
    from . import trial_protocol as protocol
    from .evidence import read_record
    from .trial_register import transaction, initialize
    name = args.action
    if name == "site-repeat":
        from .site_intake import repeat
        folder, info = repeat(args.intake, args.project, args.output)
        print("단지 재계산", "일치" if info["matched"] else "불일치", folder)
        return 0 if info["matched"] else 3
    if name in ("site-demo", "site-import", "check-points", "road-demo"):
        if name == "road-demo":
            from .trial_road_example import rehearse
            folder, report = rehearse(args.output)
            print("합성 도로 검산 완료 / 5% 철거 차율 보류 재현", folder)
            return 0
        if name == "site-demo":
            from .site_example import rehearse
            folder, report = rehearse(args.output)
        elif name == "site-import":
            from .site_intake import run
            folder, report = run(read_record(args.project), args.output, args.project.parent)
        else:
            from .trial_points import run
            folder, report = run(args.project, args.output)
        print("대조", len(report["rows"]), "행 /", " · ".join(report["holds"]) or "담당자 검토 전", folder)
        return 0 if report["ready"] else 3
    if name in ("prepare", "candidate", "history", "lock"):
        from . import trial_stages
        if name == "history":
            for item in trial_stages.describe(args.registry, args.trial):
                print(item["number"], item["action"], item["revision"] or "", item["sha256"])
                if item["choice"]:
                    print("선정 순번", next(x["number"] for x in item["choice"]["options"] if x["selected"]),
                          item["choice"]["reason"])
            return 0
        if name == "prepare":
            event = trial_stages.prepare(args.registry, args.project, args.parent, args.reason)
        elif name == "candidate":
            event = trial_stages.candidate(args.registry, args.trial, args.project, args.output)
        else:
            event = trial_stages.lock(args.registry, args.trial, args.number, args.reason, args.output)
        print("시험 ID", event["stream"], "전체 순번", event["number"], "지문", event["sha256"])
        if name != "prepare":
            print("결과", event["data"]["files"]["result"]["path"])
        return 0
    if name == "check-release":
        from .trial_release import verify
        folder, result = verify(args.output, args.against)
        print("실행 환경", result["platform"], "/ 합성 검산", folder)
        if not result["warnings_verified"]:
            print("구판 경고 누락 / verification.json 대조 필요 / 배포 보류")
            return 3
        return 0
    if name == "rehearse":
        from .trial_rehearsal import rehearse
        folder, result = rehearse(args.output)
        print("합성 연습 완료 / 현장 승인 전", folder)
        return 0
    if name == "audit":
        from .trial_receipts import inspect
        ticket = inspect(args.registry, args.receipt)
        print("접수증 대조 일치", ticket["number"], ticket["sha256"])
        return 0
    if name == "recover":
        from .trial_recovery import recover
        out, result = recover(args.registry, args.bundle, args.project, args.output, args.reviewer, args.reason,
                              read_record(args.proofs) if args.proofs else None)
        print("관측 이력 사본 복구", result["receipt"]["sequence"], out)
        return 0
    if name == "deliver":
        from .trial_handoff import deliver
        folder, meta = deliver(args.holder, args.output)
        print("현황 DXF 1개", folder, "SHA-256", meta["sha256"])
        return 0
    if name == "demo":
        from tempfile import TemporaryDirectory
        from .design_site import run
        plan = read_record(args.project)
        if plan.get("mode") != "synthetic" or plan.get("kind") != "site":
            raise ValueError("시연은 공개 합성 단지 전용입니다")
        base = args.project.parent
        with TemporaryDirectory() as tmp:
            registry = Path(tmp)/"demo.db"
            initialize(registry, read_record(base/"trial_registry.json"))
            trial = protocol.freeze(registry, args.project)["stream"]
            source, _ = run(base/plan["design"], Path(tmp))
            protocol.submit(registry, trial, source, base/"trial_time.json")
            folder, result = protocol.unseal(registry, trial, args.output)
        for row in result["summaries"]:
            print(row["line"], row["item"], row["kpg_m3"], "m3", row["status"])
        print("합성 대조 완료 / 현장 승인 전", folder)
        return 0 if all(r["status"] == "수치 충족" for r in result["summaries"]) else 3
    if name == "handoff":
        from .trial_handoff import handoff
        folder, report = handoff(args.source, args.project, args.output)
        print("현황 사본 준비" if report["ready"] else "미분류 또는 미승인 도형으로 보류", folder)
        return 0 if report["ready"] else 3
    path = args.registry
    if name == "init":
        row = initialize(path, read_record(args.project))
    elif name == "bundle":
        with transaction(path) as book:
            row = book.bundle(args.source)
    elif name == "verify":
        from .observation_history import _load
        entries = _load(args.history)
        if not entries:
            raise ValueError("관측 이력 누락으로 독립성 미확인")
        with transaction(path) as book:
            row = book.verify(args.bundle, len(entries), entries[-1]["sha256"])
    elif name == "freeze":
        row = protocol.freeze(path, args.project)
        print("등록 구분", row["data"]["mode"])
    elif name == "submit":
        row = protocol.submit(path, args.trial, args.source, args.work, receipts=args.receipt)
        print(row["data"]["edition"], row["data"]["submission"])
    elif name == "review-site":
        row = protocol.review_site(path, args.trial, args.reviewer, args.reason)
    else:
        folder, result = protocol.unseal(path, args.trial, args.output, args.submission, args.adjustments,
                                         receipts=args.receipt, adjusted_only=args.adjusted_only)
        print(result["classification"], result["edition"], folder)
        if result["holds"]:
            print(" / ".join(result["holds"]))
            return 3
        return 0
    print("등록 ID", row["stream"], "접수 순번", row["number"], "지문", row["sha256"])
    return 0
