"""독립 시험의 사전 등록, 최초판 접수와 보관자 개봉. 원표 바이트는 개봉 전 해시만 확인한다."""
from pathlib import Path
from uuid import uuid4

from . import design_audit, trial_compare, trial_controls, trial_limits, trial_receipts
from .design_road import _fields, _label
from .design_task import _file, _publish, _save, _verify_inputs
from .evidence import fingerprint, read_record
from .report import sha256
from .terrain_link import unverified
from .trial_register import transaction


def _files(root, specs):
    result = {}
    for tag, name in specs.items():
        if not isinstance(name, str):
            raise ValueError("입력 파일 경로를 확인하세요")
        path = _file(root / name)
        result[tag] = dict(path=str(path), sha256=sha256(path))
    return result


def _check(files):
    by_path = {}
    for item in files.values():
        if by_path.setdefault(Path(item["path"]), item["sha256"]) != item["sha256"]:
            raise ValueError("같은 파일을 서로 다른 지문으로 등록할 수 없습니다")
    _verify_inputs(by_path)


def _observation(book, plan, terrain):
    receipt = plan.get("observation")
    if receipt is None:
        return False
    _fields(receipt, "bundle sequence sha256")
    if type(receipt["sequence"]) is not int or not isinstance(receipt["bundle"], str):
        raise ValueError("보관 대장 묶음 번호와 순번을 확인하세요")
    event = book.latest(receipt["bundle"])
    if not event or event["sha256"] != receipt["sha256"] or event["data"]["sequence"] != receipt["sequence"]:
        raise ValueError("관측 접수가 대장 최신판과 다릅니다")
    context = event["data"]["context"]
    if "custody" not in book.config:
        raise ValueError("별도 기록·제출자 접수증 없는 대장 · 독립 등록 보류")
    trial_controls.confirm(context.get("controls"))
    trial_controls.require_table(context["controls"])
    if terrain != context.get("verified_terrain_sha256") or not context.get("eligible"):
        raise ValueError("접수한 독립 검증 후보 지형과 다릅니다")
    if (plan.get("min_checks") != context["policy"]["min_checks"] or
            plan.get("surface_min_checks", {}) != context["policy"].get("surface_min_checks", {})):
        raise ValueError("표본 하한과 관측 검토 조건이 다릅니다")
    if (plan.get("gcp_radius_m") != context["policy"].get("gcp_radius_m") or
            plan.get("gcp_radius_policy", "statistics") != context["policy"].get("gcp_radius_policy", "statistics")):
        raise ValueError("사전 기준점 반경과 관측의 판정 정책이 다릅니다")
    return True


def freeze(registry, project):
    project = _file(project)
    return _freeze(registry, project, read_record(project))


def _freeze(registry, project, plan, stage=None):
    _fields(plan, "field_id source kind mode operator adjusted exposed design reference scope",
            "limits standards conditions min_checks observation fieldbook handoff terrain_exception sections section_limits surface_min_checks gcp_radius_m gcp_radius_policy removal_scope intake")
    trial_compare.validate(plan)
    for key in ("field_id", "source", "operator"):
        _label(plan[key], key)
    if (plan["mode"] not in ("synthetic", "reproduction", "independent")
            or any(type(plan[k]) is not bool for k in ("adjusted", "exposed"))):
        raise ValueError("시험 종류와 원표 사전 열람·조정 이력을 확인하세요")
    if "min_checks" in plan and (type(plan["min_checks"]) is not int or plan["min_checks"] < 3):
        raise ValueError("지표별 최소 표본은 3 이상이어야 합니다")
    for k in ("standards", "conditions"):
        if k in plan:
            _label(plan[k], k)
    if ("sections" in plan) != ("section_limits" in plan):
        raise ValueError("기준 횡단과 검토 허용값을 함께 지정하세요")
    root = project.parent
    files = _files(root, {k: plan[k] for k in ("design", "reference", "fieldbook", "handoff", "sections", "intake")
                          if k in plan})
    src = Path(files["design"]["path"])
    design = read_record(src)
    kind = plan["kind"]
    if design.get("schema_version") != f"KPG-{kind}/1" or "reference" in design:
        raise ValueError("정답 야장을 분리한 도로·단지 설계 입력이 필요합니다")
    keys = ("alignment", "terrain", "pavement_boundary") if kind == "road" else ("terrain",)
    if "terrain" not in design or any(not isinstance(design[k], dict) or "path" not in design[k]
                                        for k in keys if k in design):
        raise ValueError("설계 입력에 연결한 지형 및 원본 경로를 확인하세요")
    files.update(_files(src.parent, {k: design[k]["path"] for k in keys if k in design}))
    if "intake" in files:
        from .site_intake import validate
        if kind != "site" or plan["mode"] == "independent":
            raise ValueError("원표 근거는 단지 재현 또는 합성 시험 전용입니다")
        intake = validate(Path(files["intake"]["path"]), Path(files["reference"]["path"]))
        if intake["spec"].get("synthetic") and plan["mode"] != "synthetic":
            raise ValueError("합성 단지의 실자료 재현 등록을 차단합니다")
        for name in ("terrain", "sections"):
            if name not in files or files[name]["sha256"] != intake["files"][name]["sha256"]:
                raise ValueError("원표 검토판의 기준 지형 또는 횡단이 다릅니다")
        files.update({"intake_"+k: v for k, v in intake["files"].items()})
    if "fieldbook" in files and kind != "road":
        raise ValueError("야장 겹침 비교는 도로용입니다")
    if "handoff" in files:
        path = Path(files["handoff"]["path"])
        from .trial_handoff import preview
        preview(path)
        release = read_record(path)
        files.update(_files(path.parent, {"existing": "input/existing.dxf"}))
        if (release.get("format") != "KPG-handoff/1" or not release.get("ready")
                or release["operator"] != plan["operator"] or release["reviewer"] == plan["operator"]
                or release["input_sha256"] != files["existing"]["sha256"]):
            raise ValueError("검수한 현황 사본과 참여자가 일치하지 않습니다")
    for tag in ("terrain", "pavement_boundary"):
        if tag in files and (tag == "pavement_boundary" or design[tag].get("kind") == "lines"):
            if files[tag]["sha256"] != files.get("existing", {}).get("sha256"):
                raise ValueError("현황 DXF는 보관자가 검수한 사본을 지정하세요")
    if design.get("quantity_policy", {}).get("transition_mode", "existing_only") != "existing_only":
        raise ValueError("재현·독립 비교판에는 existing_only가 필요합니다")
    if "terrain_exception" in plan:
        exception = plan["terrain_exception"]
        _fields(exception, "reviewer reason")
        for k, v in exception.items():
            _label(v, k)
    sources = {kind if k == "design" else k: v["sha256"] for k, v in files.items()
               if k in (*keys, "design")}
    with transaction(registry) as book:
        choice = None
        if stage:
            from . import trial_stages
            trial, number, choice, output = stage
            start, chosen, live = trial_stages.selection(book, trial, number, choice["reason"])
            if choice != live or any(k in files and files[k] != v for k, v in start["files"].items()
                                     if k != "terrain") or start["files"]["terrain"]["sha256"] != files["terrain"]["sha256"]:
                raise ValueError("설계 선정 중 고정 자료가 변경됐습니다")
        roles = plan["operator"].casefold() != book.config["keeper"].casefold()
        observed = _observation(book, plan, files["terrain"]["sha256"])
        prior = [e["data"] for e in book.events if e["action"] == "freeze"]
        known = any(e["plan"]["field_id"].casefold() == plan["field_id"].casefold()
                    or e["files"]["reference"]["sha256"] == files["reference"]["sha256"]
                    or e["files"]["terrain"]["sha256"] == files["terrain"]["sha256"] for e in prior)
        mode = "adjusted" if stage and start["previous"] else plan["mode"]
        if mode == "independent" and kind == "road" and not stage:
            raise ValueError("신규 독립 도로는 과업과 설계의 두 단계 고정이 필요합니다")
        if mode == "independent":
            if known or not roles or plan["adjusted"] or plan["exposed"]:
                mode = "adjusted"
            elif not any(e["action"] == "site_review" for e in book.events):
                raise ValueError("기존 단지 재현 1건의 담당자 검토 후 독립 본시험을 등록하세요")
        if mode == "independent" and not observed:
            raise ValueError("독립 시험은 최신 관측 접수와 지형 대조가 필요합니다")
        if mode == "independent" and (design.get("terrain", {}).get("kind") != "tin_link"
                                      or "sections" not in files or "standards" not in plan
                                      or "conditions" not in plan):
            raise ValueError("독립 시험 지형·기준 단면·과업 조건이 준비되지 않았습니다")
        if mode == "independent" and (design.get("horizontal_crs") != book.config["horizontal_crs"]
                                      or design.get("vertical_datum") != book.config["vertical_datum"]
                                      or design.get("length_unit") != "m"):
            raise ValueError("사전 설계와 대장 좌표·표고 기준 불일치")
        _check(files)
        proof = trial_receipts.receipt(book, book.latest(plan["observation"]["bundle"])) if observed else None
        event = book.add(trial if stage else uuid4().hex, "freeze", dict(
            plan=plan, mode=mode, files=files, sources=sources, observation_receipt=proof,
            design=design, observed=observed, choice=choice))
        if stage:
            return trial_stages.recalculate(book, trial, start, chosen, output)
        return event


def _trial(book, trial, receipts=()):
    for path in receipts:
        trial_receipts.verify(book, read_record(Path(path)))
    events = book.records(trial)
    frozen = [e for e in events if e["action"] == "freeze"]
    if len(frozen) != 1:
        raise ValueError("보관자 대장의 사전 등록 번호가 필요합니다")
    for event in events:
        for key in ("observation_receipt", "previous_receipt"):
            if event["data"].get(key):
                trial_receipts.verify(book, event["data"][key])
    return frozen[0]["data"], [e for e in events if e["action"] == "submit"], any(
        e["action"] == "open" for e in events)


def _minutes(rows):
    """같은 방법·단계·작업 종류의 겹치는 시간과 전체 경과시간을 각각 합집합으로 센다."""
    if not isinstance(rows, list):
        raise ValueError("작업시간 기록은 구간 목록입니다")
    groups = {}
    for row in rows:
        _fields(row, "method stage activity start_min end_min")
        if (row["method"] not in ("KPG", "RP", "수작업") or
                row["stage"] not in ("종횡단", "계획", "물량", "검수") or
                row["activity"] not in ("작업", "기계대기", "보완측량", "수정")):
            raise ValueError("방법, 공정 또는 작업 구분을 확인하세요")
        a, b = (trial_compare._number(row[k]) for k in ("start_min", "end_min"))
        if not 0 <= a < b:
            raise ValueError("작업 시작·종료 시각을 확인하세요")
        for group in (row["method"], "/".join(row[k] for k in ("method", "stage", "activity"))):
            groups.setdefault(group, []).append((a, b))
    result = {}
    for group, ranges in groups.items():
        end, total = 0, 0
        for a, b in sorted(ranges):
            total += max(0, b-max(a, end))
            end = max(b, end)
        result[group] = dict(active_min=total, elapsed_min=end-min(a for a, b in ranges))
    return result


def _content(frozen, data):
    policy = {k: v for k, v in frozen["plan"].items() if k not in frozen["files"]}
    return fingerprint([policy, frozen["mode"], {k: r["sha256"] for k, r in frozen["files"].items()}, data])


def submit(registry, trial, source, work=None, *, receipts=()):
    path, digest, data = design_audit._source(source)
    with transaction(registry) as book:
        frozen, previous, opened = _trial(book, trial, receipts)
        _check(frozen["files"])
        _observation(book, frozen["plan"], frozen["files"]["terrain"]["sha256"])
        if frozen.get("choice"):
            from .trial_stages import check_submission
            check_submission(book, trial, path, digest)
        if "intake_result" in frozen["files"] and frozen["files"]["intake_result"]["sha256"] != digest:
            raise ValueError("원표 대조에 사용한 설계 결과와 제출판이 다릅니다")
        kind = frozen["plan"]["kind"]
        if (data["format"] != f"KPG-{kind}-result/1" or data.get("source_sha256") != frozen["sources"]
                or fingerprint(data.get("input")) != fingerprint(frozen["design"])):
            raise ValueError("제출 결과의 입력과 사전 등록 설계가 다릅니다")
        try:
            design_audit._groups(data)
        except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
            raise ValueError("제출한 단면과 구간 수량을 확인하세요") from exc
        if frozen["mode"] == "independent":
            from .design_document import Document
            expected = Document(Path(frozen["files"]["design"]["path"])).baseline
            key = "rows" if kind == "site" else "sections"
            if fingerprint(expected[key]) != fingerprint(data[key]):
                raise ValueError("제출 단면이 고정 조건의 재계산과 일치하지 않습니다")
        files = {"result": dict(path=str(path), sha256=digest)}
        times = []
        if work:
            files.update(_files(Path.cwd(), {"work": str(work)}))
            sheet = read_record(Path(work))
            times = sheet.get("intervals")
            artifacts = sheet.get("artifacts", [])
            if not isinstance(artifacts, list) or not all(isinstance(a, str) and a for a in artifacts):
                raise ValueError("추가 제출 파일은 경로 목록으로 지정하세요")
            files.update(_files(Path(work).parent, {f"attachment-{i}": a for i, a in enumerate(artifacts)}))
            for tag in ("experience", "prior_knowledge", "sequence"):
                _label(sheet.get(tag), tag)
        # 경로는 보관자 대장에만 두고 계산 내용 지문에서 뺀다.
        content = _content(frozen, data)
        category = ("최초판" if not previous else "재제출" if previous[0]["data"]["content"] == content
                    else "정정판" if opened else "추가판")
        _check(files)
        previous_event = previous[-1] if previous else book.records(trial)[-1]
        return book.add(trial, "submit", dict(files=files, content=content, edition=category,
                                               previous_receipt=trial_receipts.receipt(book, previous_event),
                                               submission=len(previous)+1, minutes=_minutes(times)))


def _adjustments(path):
    out = {}
    if path:
        data = read_record(path)
        _fields(data, "exclude")
        if not isinstance(data["exclude"], list):
            raise ValueError("조정 구간은 목록으로 지정하세요")
        for row in data["exclude"]:
            _fields(row, "line interval item reason")
            if type(row["interval"]) is not int or row["item"] not in trial_compare.ITEMS:
                raise ValueError("조정할 공종과 구간 번호를 확인하세요")
            key = _label(row["line"], "노선"), row["interval"], row["item"]
            if key in out:
                raise ValueError("조정 구간이 중복됐습니다")
            out[key] = _label(row["reason"], "제외 사유")
    return out


def _scope_matches(plan, audit, design):
    items = trial_limits.applicable(plan, audit["reference_rows"], design)
    expected = [(line, item, r["station_m"], r["face"]) for line, rows in plan["scope"].items()
                for item in items for r in rows]
    actual = [(r["alignment_id"], r["item"], r["station_m"], r["face"]) for r in audit["reference_rows"]
              if r["face"] != "total" and r["item"] in items]
    from collections import Counter
    return Counter(expected) == Counter(actual)


def unseal(registry, trial, output, submission=1, adjustments=None, *, receipts=(), adjusted_only=False):
    with transaction(registry) as book:
        frozen, entries, opened = _trial(book, trial, receipts)
        if not 1 <= submission <= len(entries) or not opened and (submission != 1 or adjustments):
            raise ValueError("최초판 접수·개봉 전에는 정정판을 대조할 수 없습니다")
        plan = frozen["plan"]
        first = entries[0]["data"]
        entry = entries[submission-1]["data"]
        files = frozen["files"]
        _check(files)
        _check(first["files"])
        _check(entry["files"])
        observed = _observation(book, plan, files["terrain"]["sha256"])
        independent = frozen["mode"] == "independent"
        witnessed = independent and trial_receipts.witness(book, entries[-1], receipts)
        downgraded = adjusted_only or any(e["action"] == "open" and e["data"].get("adjusted_only")
                                          for e in book.records(trial))
        if independent and not witnessed and not downgraded:
            raise ValueError("입력자가 별도로 보관한 마지막 제출 접수증이 필요합니다. 독립 개봉 보류")
        source = Path(entry["files"]["result"]["path"])
        ref = Path(files["reference"]["path"])
        changes = _adjustments(adjustments)

        def build(folder):
            _, audit = design_audit.run(source, ref, folder)
            data = read_record(source, 192*1024**2)
            if _content(frozen, data) != entry["content"]:
                raise ValueError("접수한 계산 내용 지문과 다릅니다")
            if (data.get("work_item_totals") or {}).get("removal_m3") and not any(
                    row["item"] == "removal" for row in audit["rows"]):
                groups = design_audit._groups(data)[0]
                for (line, item), rows in groups.items():
                    if item == "removal":
                        audit["rows"].extend(dict(alignment_id=line, item=item, station_m=row["station_m"],
                            face=row["face"], kpg_volume_m3=row["volume_m3"], issue="철거 기준 미입력")
                            for row in rows)
            summaries, intervals = trial_compare.score(plan, audit["rows"], changes, design=data["input"])
            if "fieldbook" in files:
                from .design_overlay import draw_comparison
                draw_comparison(folder/"sections", Path(files["fieldbook"]["path"]),
                                data["input"]["alignment_id"], data["sections"])
            holds, sections = [], []
            if "sections" in files:
                from .trial_sections import compare
                sections = compare(data, read_record(Path(files["sections"]["path"]), 192*1024**2),
                                   plan["section_limits"])
                if any(s["holds"] for s in sections):
                    holds.append("횡단 실좌표·경계·표고 대조 보류")
            elif frozen["mode"] == "independent":
                holds.append("기준 횡단 미검토")
            if not sections:
                for row in data.get("sections", data.get("rows", [])):
                    sections.append(dict(line=row.get("block_id", data["input"].get("alignment_id")),
                                         station_m=row["station_m"], face=row["face"], holds=["기준 횡단 미입력"],
                                         computed={k: row[k] for k in ("ground", "design", "stripped") if row.get(k)}))
            if plan["kind"] == "site":
                actual = {r["block_id"]: r["area_m2"] for r in data["summaries"]}
                if any(r["line"] not in actual or abs(actual[r["line"]]-r["total"]) > 1e-6
                       for r in summaries) or set(plan["scope"]) != actual.keys():
                    holds.append("블록 면적과 사전 대상 면적 불일치")
            if not _scope_matches(plan, audit, data["input"]):
                holds.append("원표와 사전 대상 단면 목록 불일치")
            if not observed or downgraded:
                holds.append("독립성 미확인")
            legacy = unverified(data.get("terrain_review")) or frozen["design"]["terrain"]["kind"] == "tin"
            if legacy and not plan.get("terrain_exception"):
                holds.append("원본 유효면 미확인 · 검토자와 사유 필요")
            if not plan.get("standards") or not plan.get("conditions"):
                holds.append("과업 기준 또는 설계 조건 미검토")
            if not data.get("quantity_complete") or data.get("review_notice"):
                holds.append("결측 또는 설계 입력 근거 검토 필요")
            if audit["issue_count"] or any(s["status"] != "수치 충족" for s in summaries):
                holds.append("구간별 검산·비교율 보류")
            mode = "adjusted" if downgraded or submission != 1 or changes else frozen["mode"]
            names = dict(synthetic="합성", reproduction="원표 재현", independent="독립 시험 후보", adjusted="조정용")
            samples = (book.latest(plan["observation"]["bundle"])["data"]["context"]["samples"]
                       if observed else [])
            result = dict(format="KPG-trial/1", trial=trial, submission=submission,
                          classification=names[mode], edition="조정판" if changes else entry["edition"],
                          receipt=trial_receipts.receipt(book, entries[submission-1]),
                          choice=frozen.get("choice"),
                          witness_number=entries[-1]["number"] if witnessed else None,
                          first_receipt=entries[0]["sha256"], content_sha256=entry["content"],
                          minutes=entry["minutes"], holds=holds, summaries=summaries, intervals=intervals,
                          sections=sections, limits=plan.get("limits", {}), removal_scope=plan.get("removal_scope"),
                          samples=samples,
                          stages={"횡단": "검토 대기" if sections and not any(s["holds"] for s in sections) else "미검토" if "sections" not in files else "보류",
                                  "토적표": "보류" if holds or mode != "independent" else "담당자 검토 대기",
                                  "지표 정확도": "수치 검토" if samples and all(r["review"] == "수치 검토" for r in samples)
                                  else "미검증",
                                  "실측 생략": "미검토", "배포": "Windows 실기 대기", "도면 발행": "ZWCAD 실기 대기"},
                          field_approved=False)
            trial_compare.write(folder, result)
            _save(folder/"trial.json", result)
            _check(files)
            _check(first["files"])
            _check(entry["files"])
            book.add(trial, "open", dict(submission=submission, result_sha256=fingerprint(result),
                                         first=not opened, adjustments=bool(changes), holds=holds,
                                         adjusted_only=downgraded, witness_number=result["witness_number"],
                                         complete=audit["quantity_complete"] and _scope_matches(plan, audit, data["input"])
                                         and "블록 면적과 사전 대상 면적 불일치" not in holds
                                         and not any(r["reason"] for r in intervals)))
            return result

        return _publish(output, "design-trial", build)


def review_site(registry, trial, reviewer, reason):
    with transaction(registry) as book:
        frozen, entries, _ = _trial(book, trial)
        plan = frozen["plan"]
        first = next((e for e in book.records(trial) if e["action"] == "open"), None)
        if (frozen["mode"] != "reproduction" or plan["kind"] != "site" or not first
                or first["data"].get("adjusted_only") or not first["data"]["complete"] or reviewer.casefold() == plan["operator"].casefold()):
            raise ValueError("기존 단지 재현 최초판 전 구간 대조와 별도 담당자 검토가 필요합니다")
        _check(frozen["files"])
        _check(entries[0]["data"]["files"])
        return book.add(trial, "site_review", dict(reviewer=_label(reviewer, "검토자"),
                                                    reason=_label(reason, "차이 검토 근거"),
                                                    result_sha256=first["data"]["result_sha256"]))
