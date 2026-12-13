"""신규 도로의 과업 조건과 선정 설계를 순서대로 고정한다. 시간은 순서 판정에 쓰지 않는다."""
from pathlib import Path
from uuid import uuid4

from . import design_road, trial_compare, trial_handoff, trial_protocol
from .design_road import _fields, _label
from .design_task import _file
from .evidence import fingerprint, read_record
from .report import sha256
from .trial_register import transaction


def initial(book, key, *, sealed=False):
    events = book.records(key)
    if not events or events[0]["action"] != "prepare":
        raise ValueError("1단계 고정 시험 ID가 필요합니다")
    if not sealed and any(e["action"] == "freeze" for e in events):
        raise ValueError("이미 2단계 고정된 시험입니다. 변경은 새 조정 시험으로 등록하세요")
    stage = events[0]["data"]
    trial_protocol._check(stage["files"])
    trial_handoff.verify_delivery(Path(stage["delivery"]), stage["files"]["existing"]["sha256"])
    return stage


def prepare(registry, project, parent=None, reason=None):
    project = _file(Path(project))
    base = project.parent
    digest = sha256(project)
    cfg = read_record(project)
    _fields(cfg, "plan terrain delivery standards_file templates_file")
    plan = cfg["plan"]
    _fields(plan, "field_id source kind mode operator adjusted exposed reference scope limits "
            "standards conditions handoff sections section_limits",
            "min_checks observation fieldbook terrain_exception surface_min_checks gcp_radius_m "
            "gcp_radius_policy removal_scope")
    trial_compare.validate(plan)
    if plan["kind"] != "road" or plan["mode"] not in ("synthetic", "independent", "reproduction"):
        raise ValueError("신규 도로용 과업 조건을 선택하세요")
    for k in ("field_id", "source", "standards", "conditions", "operator"):
        _label(plan[k], k)
    if not all(type(plan[k]) is bool for k in ("adjusted", "exposed")):
        raise ValueError("사전 열람 여부를 입력하세요")
    specs = {k: cfg[k] for k in ("terrain", "standards_file", "templates_file")}
    specs.update({k: plan[k] for k in ("handoff", "sections", "reference", "fieldbook") if k in plan})
    files = trial_protocol._files(base, specs)
    files["settings"] = dict(path=str(project), sha256=digest)
    holder = Path(files["handoff"]["path"])
    approval = trial_handoff.preview(holder)
    if read_record(holder)["operator"] != plan["operator"]:
        raise ValueError("승인한 현황의 입력자가 다릅니다")
    delivery = base/cfg["delivery"]
    trial_handoff.verify_delivery(delivery, approval["sha256"])
    files.update(trial_protocol._files(holder.parent, {"existing": "input/existing.dxf"}))
    templates = read_record(Path(files["templates_file"]["path"]))
    if not isinstance(templates, dict) or not templates or not Path(files["standards_file"]["path"]).stat().st_size:
        raise ValueError("과업 기준과 표준 횡단 목록을 확인하세요")
    with transaction(registry) as book:
        previous = None
        if parent:
            old = book.records(parent)
            if not old or old[0]["action"] != "prepare":
                raise ValueError("원 시험 ID를 확인하세요")
            previous = dict(trial=parent, sha256=old[-1]["sha256"], reason=_label(reason, "조정 사유"))
        elif any(e["action"] == "prepare" and (
                e["data"]["plan"]["field_id"].casefold() == plan["field_id"].casefold()
                or e["data"]["files"]["reference"]["sha256"] == files["reference"]["sha256"]
                or e["data"]["files"]["terrain"]["sha256"] == files["terrain"]["sha256"]) for e in book.events):
            raise ValueError("이미 등록한 과업입니다. 원 시험과 조정 사유를 지정하세요")
        if plan["mode"] == "independent" and not previous:
            if not any(e["action"] == "site_review" for e in book.events):
                raise ValueError("실제 단지 재현 검토 후 신규 독립 시험을 등록하세요")
            if (plan["operator"].casefold() == book.config["keeper"].casefold()
                    or plan["adjusted"] or plan["exposed"]
                    or not trial_protocol._observation(book, plan, files["terrain"]["sha256"])):
                raise ValueError("담당자 분리, 미노출 여부와 기준 지형을 확인하세요")
        trial_protocol._check(files)
        return book.add(uuid4().hex, "prepare", dict(files=files, plan=plan, previous=previous,
                        templates=templates, delivery=str(delivery.resolve())))


def _calculate(stage, design, output):
    path = _file(Path(design))
    project = read_record(path)
    if "reference" in project or project.get("alignment_id") not in stage["plan"]["scope"]:
        raise ValueError("정답 자료를 제외한 등록 노선의 설계를 선택하세요")
    templates = project.get("templates")
    if not isinstance(templates, dict) or not templates or any(
            stage["templates"].get(k) != v for k, v in templates.items()):
        raise ValueError("1단계 표준 횡단과 설계의 포장·철거 조건이 다릅니다")
    files = trial_protocol._files(path.parent, dict(design=str(path), **{
        k: project[k]["path"] for k in ("terrain", "alignment", "pavement_boundary") if k in project}))
    if (files["terrain"]["sha256"] != stage["files"]["terrain"]["sha256"]
            or ("pavement_boundary" in files and
                files["pavement_boundary"]["sha256"] != stage["files"]["existing"]["sha256"])):
        raise ValueError("고정한 지형·현황과 다릅니다")
    folder, report = design_road.run(path, output)
    if report["input"] != project or not report["quantity_complete"]:
        raise ValueError("설계 입력 변경 또는 구간량 미산정")
    files.update(trial_protocol._files(folder, dict(result="road.json")))
    trial_protocol._check(files)
    return dict(files=files, revision=project["revision"], inputs=report["source_sha256"],
                calculation=fingerprint([report["source_sha256"], report["sections"], report["summaries"]]))


def candidate(registry, trial, project, output):
    with transaction(registry) as book:
        stage = initial(book, trial)
        result = _calculate(stage, project, output)
        initial(book, trial)
        return book.add(trial, "candidate", result)


def selection(book, trial, number, reason):
    stage = initial(book, trial)
    candidates = [e for e in book.records(trial) if e["action"] == "candidate"]
    chosen = next((e for e in candidates if e["number"] == number), None)
    if chosen is None:
        raise ValueError("이 시험에서 계산한 설계판의 전체 순번을 선택하세요")
    trial_protocol._check(chosen["data"]["files"])
    options = [dict(number=e["number"], revision=e["data"]["revision"], sha256=e["sha256"],
                    inputs=e["data"]["inputs"], calculation=e["data"]["calculation"],
                    selected=e is chosen) for e in candidates]
    return stage, chosen["data"], dict(first=book.records(trial)[0]["sha256"], options=options,
                                       reason=_label(reason, "설계 선정 사유"))


def lock(registry, trial, number, reason, output):
    with transaction(registry) as book:
        stage, chosen, choice = selection(book, trial, number, reason)
    plan = dict(stage["plan"], design=chosen["files"]["design"]["path"])
    project = Path(stage["files"]["settings"]["path"])
    return trial_protocol._freeze(registry, project, plan, (trial, number, choice, output))


def recalculate(book, trial, stage, chosen, output):
    result = _calculate(stage, chosen["files"]["design"]["path"], output)
    if result["calculation"] != chosen["calculation"] or result["inputs"] != chosen["inputs"]:
        raise ValueError("선정판과 재계산 지문 불일치")
    initial(book, trial, sealed=True)
    return book.add(trial, "recalculated", result)


def check_submission(book, trial, path, digest):
    initial(book, trial, sealed=True)
    recorded = [e for e in book.records(trial) if e["action"] == "recalculated"]
    if len(recorded) != 1 or recorded[0]["data"]["files"]["result"] != dict(path=str(path), sha256=digest):
        raise ValueError("2단계 고정 후 다시 계산한 결과만 제출할 수 있습니다")


def describe(registry, trial):
    with transaction(registry) as book:
        events = book.records(trial)
        if not events or events[0]["action"] != "prepare":
            raise ValueError("신규 도로의 등록 ID가 필요합니다")
        return [dict(number=e["number"], action=e["action"], revision=e["data"].get("revision"),
                     sha256=e["sha256"], received=e["received"], choice=e["data"].get("choice"))
                for e in events]
