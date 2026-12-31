"""관보 토적표의 원본 입력, 실행별 보존 및 판 간 비교."""
from pathlib import Path

from designcore import ledger, ledger_balance, ledger_changes
from designcore.project import parse_json
from designcore.revisions import fingerprint

from . import __version__
from .design_task import _digest, _file, _publish, _save, _verify_inputs


_REQUIRED = {"format", "project_id", "name", "kind", "revision", "horizontal_crs",
             "vertical_datum", "policy", "sections"}
_OPTIONAL = {"base_revision", "change_note", "pipe", "materials", "no_pipe_evidence", "source_issues"}
_FORMAT = "KPG-ledger-result/1"


def _read(path, tracked):
    path = _file(Path(path))
    if path.stat().st_size > 192 * 1024**2:
        raise ValueError("토적표 입력은 192 MiB까지 지원합니다")
    raw = path.read_bytes()
    data = parse_json(raw.decode("utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("토적표 프로젝트 또는 KPG 설계 결과를 지정하세요")
    tracked[path] = _digest(raw)
    return data, tracked[path]


def _source(path, raw, folder, partial=False):
    if raw.get("format") == "KPG-ledger/1":
        return raw
    from .ledger_sources import convert

    version = raw.get("schema_version")
    if version in ("KPG-road/1", "KPG-site/1", "designcore/1", "designcore/2"):
        from . import design_road, design_site, design_task
        module = {"KPG-road/1": design_road, "KPG-site/1": design_site}.get(version, design_task)
        # 원설계의 산출물과 그 참조 자료의 지문도 같은 실행 폴더에 남긴다.
        _, raw = module.run(path, folder / "design")
    return convert(raw, partial=partial)


def _calculate(p):
    from .design_ground import _known
    if (not isinstance(p, dict) or not _REQUIRED <= p.keys() <= _REQUIRED | _OPTIONAL
            or p.get("format") != "KPG-ledger/1" or p["kind"] not in ("road", "site")):
        raise ValueError("토적표의 필수 항목, 형식 또는 과업 종류를 확인하세요")
    for field in ("project_id", "name", "revision", "horizontal_crs", "vertical_datum", "base_revision"):
        text = p.get(field)
        if field == "base_revision" and text is None:
            continue
        # 설계 입력의 과업명과 WKT 좌표계는 designcore/2의 text 길이를 보존한다.
        limit = 160 if field in ("revision", "base_revision") else 2048
        if (not isinstance(text, str) or not text.strip() or len(text) > limit
                or any(not c.isprintable() and c not in "\r\n\t" for c in text)
                or limit == 160 and not text.isprintable()):
            raise ValueError(f"토적표 {field}에 1~{limit}자의 이름을 사용하세요")
    notes = p.get("source_issues", [])
    if (not isinstance(notes, list) or any(not isinstance(s, str) or not s.strip() for s in notes)
            or not isinstance(p.get("change_note", ""), str) or p["revision"] == p.get("base_revision")):
        raise ValueError("원본 검토 기록과 판번호를 확인하세요")
    try:
        table = ledger.calculate(p["sections"], p["policy"], kind=p["kind"])
        settlement = ledger_balance.settle(p, table)
    except (ArithmeticError, TypeError, KeyError, AttributeError, IndexError) as exc:
        raise ValueError("토적표의 단면, 계산 조건 및 공제 항목을 확인하세요") from exc
    issues = list(notes)
    for key, label in (("standard", "적용 기준"), ("edition", "판본"), ("contract", "과업 조건"),
                       ("reviewer", "검토자"), ("horizontal_crs", "평면 좌표계"), ("vertical_datum", "표고 기준")):
        value = p.get(key, p["policy"].get(key))
        if not _known(value) or value == "미검토":
            issues.append(label+" 미검토")
    issues.extend(table["issues"])
    issues.extend(settlement["issues"])
    return {**table, **settlement, "issues": list(dict.fromkeys(issues))}


def _previous(path, tracked):
    prev, digest = _read(path, tracked)
    if prev.get("format") != _FORMAT or prev.get("result_sha256") != fingerprint(
            {k: v for k, v in prev.items() if k != "result_sha256"}):
        raise ValueError("이전 토적표 결과의 형식 또는 지문이 다릅니다")
    expected = _calculate(prev.get("project"))
    issues = prev.get("issues")
    if (not isinstance(issues, list) or not all(isinstance(note, str) for note in issues)
            or not set(expected["issues"]).issubset(issues)
            or prev.get("status") != ("review" if issues else "calculated")):
        raise ValueError("이전 판의 검토 판정과 사유가 일치하지 않습니다")
    for name in ("rows", "totals", "display_totals", "pipe", "balance", "backfill_m3"):
        if name not in prev or fingerprint(expected[name]) != fingerprint(prev[name]):
            raise ValueError("이전 판의 재계산 결과가 다릅니다")
    return prev, digest


def run(path, output, previous=None, *, site_review=None, partial=False):
    from .ledger_workbook import write

    path = Path(path)
    tracked = {}
    raw, digest = _read(path, tracked)
    before, old_digest = _previous(previous, tracked) if previous else (None, None)

    def publish(folder):
        project = _source(path, raw, folder, partial)
        report = dict(format=_FORMAT, version=__version__, project=project,
                      input_sha256=digest, previous_sha256=old_digest,
                      changes=None, **_calculate(project))
        if before is not None:
            changes = ledger_changes.compare(before, report)
            changes["before_revision"] = before["project"]["revision"]
            changes["before_totals"] = before["totals"]
            report["changes"] = changes
            report["issues"].extend(changes["issues"])
        elif project.get("base_revision"):
            report["issues"].append("기준 판번호가 있지만 이전 결과가 없어 변경 비교 미검토")
        report["status"] = "review" if report["issues"] else "calculated"
        report["result_sha256"] = fingerprint(report)
        _save(folder / "project.json", project)
        _save(folder / "ledger.json", report)
        name = "ledger_partial.xlsx" if partial and any("interval_hold" in s for s in project["sections"]) else "ledger.xlsx"
        write(folder / name, dict(report, site_review=site_review) if site_review else report)
        _verify_inputs(tracked)
        return report

    return _publish(output, "design-ledger", publish)


def command(args):
    folder, report = run(args.project, args.output, args.previous, partial=args.partial)
    from .terrain_link import UNVERIFIED
    path, = folder.glob("ledger*.xlsx")
    print(f"관보 토적표  {path}")
    for note in report["project"].get("source_issues", ()):
        if note.startswith(("부분 산정", "빠진 구간")):
            print(note)
    if UNVERIFIED in report["project"].get("source_issues", ()):
        print(UNVERIFIED)
    for key, label in (("cut_m3", "절토"), ("fill_m3", "성토"), ("net_m3", "순토량(환산계수 미적용)")):
        value = report["display_totals"][key]
        print(label, "미산정" if value is None else f"{value:,.6f} ㎥")
    if report["issues"]:
        print(f"검토 사항 {len(report['issues'])}건. 검산표와 설계조건을 확인하세요.")
        return 3
    return 0
