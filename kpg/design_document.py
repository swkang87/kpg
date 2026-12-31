"""편집 중 원본과 지형을 유지하고 선택한 판을 별도 폴더에 계산해 보관한다."""
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from uuid import uuid4

from designcore.alignment import build_road_alignment
from designcore.project import parse_json
from designcore.quantity import calculate
from designcore.quantity_warnings import scan, validate_limits
from designcore.road_items import build_items

from . import design_alignment, design_checks, design_road as road
from .design_task import _digest, _file, _publish, _save, _verify_inputs
from .report import sha256, write_csv


@dataclass
class State:
    project: dict
    alignment: dict | None = None


def _plan(line):
    # 화면만 현으로 그린다. 실제 단면 위치는 원호를 직접 평가한다.
    marks = {line.start_sta_m, line.end_sta_m, *getattr(line, "corner_stations", ())}
    for curve in line.curves:
        n = max(2, int(abs(curve.angle_deg)/2)+1)
        if hasattr(curve, "ts_m"):
            for a, b in ((curve.ts_m, curve.bc_m), (curve.ec_m, curve.st_m)):
                marks.update(a+(b-a)*i/16 for i in range(1, 16))
            marks.update((curve.ts_m, curve.st_m))
        marks.update((curve.bc_m, curve.ec_m))
        marks.update(curve.bc_m+(curve.ec_m-curve.bc_m)*i/n for i in range(1, n))
    return [[p.e_m, p.n_m] for p in map(line.at, sorted(marks))]


def _road_preview(data, line, interval, terrain, boundary, previous=None, *, section_cache=None):
    road._validate(data)
    sections, rows = road._generate(data, line, interval, terrain, boundary,
                                    build_items(data.get("work_items", {})), section_cache=section_cache)
    result = calculate(sections, "existing_only")
    fields = ("length_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3", "issue")
    road._assign_quantities(rows, ({k: getattr(r, k) for k in fields} for r in result.rows))
    last = result.rows[-1]
    complete = last.cumulative_cut_m3 is not None and not any(map(road.terrain_span.blocked, rows))
    from .ground_quality import review
    from .terrain_link import describe
    return dict(terrain_review=review(describe(terrain), rows), sections=rows, plan_xy=_plan(line), reviews=design_checks.review_rows(data, line, rows, previous),
                quantity_complete=complete,
                cut_m3=last.cumulative_cut_m3 if complete else None, fill_m3=last.cumulative_fill_m3 if complete else None)


def _key(row):
    return row.get("block_id", ""), row["station_m"], row["face"]


def rows_of(record):
    return record["rows"] if "rows" in record else record["sections"]


def _delta(a, b):
    return b-a if a is not None and b is not None else None


def differences(before, after):
    """양 끝 측점이 모두 일치할 때만 그 구간의 체적 차이를 비교한다."""
    from designcore.site_parts import identity, same_axis
    site = "rows" in before and "input" in before and "blocks" in before["input"]
    aligned = not site or same_axis(before, after)

    def index(rows):
        last, indexed = {}, {}
        for row in rows:
            key = _key(row)
            indexed[key] = (last.get(key[0]), row)
            last[key[0]] = key
        return indexed

    a, b = index(rows_of(before)), index(rows_of(after))
    for key in sorted(a.keys() | b.keys(), key=lambda k: (k[0], k[1], {"before": 0, "single": 1, "after": 2}[k[2]])):
        start_a, old = a.get(key, (None, {}))
        start_b, new = b.get(key, (None, {}))
        same = aligned and (not site or not old or not new or identity(old) == identity(new))
        matched = same and start_a == start_b and start_a is not None
        if site and matched:
            matched = (identity(a[start_a][1]) == identity(b[start_b][1])
                       and old["length_m"] == new["length_m"])
        status = ("추가" if not old else "삭제" if not new else
                  "측선 변경" if not same else
                  "구간 변경" if (start_a or start_b) and not matched else "대응")
        if old.get("issue") or new.get("issue"):
            status += " / 미산정"
        name, station, face = key
        item = dict(block_id=("'" + name if name.startswith(("=", "+", "-", "@")) else name),
                    station_m=station, face=face, status=status,
                    start_before_m=start_a[1] if start_a else None,
                    start_after_m=start_b[1] if start_b else None)
        for field in ("cut_m2", "fill_m2", "cut_m3", "fill_m3"):
            x, y = old.get(field), new.get(field)
            item["before_"+field], item["after_"+field] = x, y
            item["delta_"+field] = _delta(x, y) if matched or (same and field.endswith("_m2")) else None
        yield item


class Document:
    """한 도로 또는 단지의 편집 세션. 입력 파일이 달라지면 다시 열어야 한다."""

    def __init__(self, source):
        self.history_entries = []
        self.source = _file(Path(source))
        raw = self.source.read_bytes()
        self.tracked = {self.source: _digest(raw)}
        data = parse_json(raw.decode("utf-8-sig"))
        if not isinstance(data, dict) or data.get("schema_version") not in ("KPG-road/1", "KPG-site/1"):
            raise ValueError("도로 또는 단지의 입력 JSON을 선택하세요. 출력 기록은 열 수 없습니다.")
        self.site = data["schema_version"] == "KPG-site/1"
        alignment = None
        if self.site:
            spec = data.get("terrain")
            path, _ = road._source(self.source.parent, spec, self.tracked)
            self.terrain = road._terrain(path, spec, data)
        else:
            road._validate(data)
            (self.line, self.interval, self.terrain, self.boundary,
             _, _) = road._read_sources(self.source, data, self.tracked)
            path = self.source.parent / data["alignment"]["path"]
            if path.suffix.lower() != ".dxf":
                alignment = design_alignment._project(path.read_bytes())
        self.files = {key: _file(self.source.parent / data[key]["path"])
                      for key in ("alignment", "terrain", "reference", "pavement_boundary") if key in data}
        if not self.site:
            from .design_overlay import load_reference
            self.overlay_reference = load_reference(self.files.get("reference"))
        self.initial = State(data, alignment)
        self.baseline = self.preview(self.initial)

    def preview(self, state):
        data = state.project
        _verify_inputs(self.tracked)
        for key in ("terrain", "pavement_boundary", "reference", "alignment"):
            if data.get(key) != self.initial.project.get(key):
                raise ValueError("참조 파일을 바꾸려면 설계 JSON을 다시 여세요.")
        if self.site:
            from .design_site import preview
            return preview(self.source, data, terrain=self.terrain)
        if (state.alignment is None) != (self.initial.alignment is None):
            raise ValueError("평면선형 입력 형식이 변경되었습니다.")
        line, step = self.line, self.interval
        if state.alignment != self.initial.alignment:
            plan = design_alignment._project(json.dumps(state.alignment, allow_nan=False).encode())
            line = build_road_alignment(plan["ips"], plan["start_sta_m"])
            step = plan["station_interval_m"]
        previous = None
        if (hasattr(self, "baseline") and data.get("geometry_reviews") ==
                self.initial.project.get("geometry_reviews")):
            previous = self.baseline["reviews"]
        return _road_preview(data, line, step, self.terrain, self.boundary, previous)

    def review(self, state, uid, **fields):
        """한 항목을 확인한 새 상태. 호출 전 상태는 실행 취소용으로 그대로 둔다."""
        if self.site:
            raise ValueError("단지에는 도로 선형 검토를 적용할 수 없습니다")
        records = self.preview(state)["reviews"]
        updated = deepcopy(state)
        design_checks.acknowledge(updated.project, records, uid, **fields)
        road._validate(updated.project)
        return updated

    def _write_sources(self, folder, state, expected, note=""):
        folder.mkdir()
        data = deepcopy(state.project)
        if not self.site:
            design_checks.retain(data, expected["reviews"])
        if state != self.initial:
            if not self.site:
                data.update(scenario_role="alternative", base_revision=self.initial.project["revision"],
                            change_note=note or "설계 편집기에서 변경한 대안입니다. changes.csv를 확인하세요.")
            stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
            data["revision"] = f"EDIT-{stamp}-{uuid4().hex[:6]}"
        for key, source in self.files.items():
            if key == "alignment" and state.alignment is not None:
                path = folder / "alignment.json"
                _save(path, state.alignment)
            else:
                suffix = ".dxf" if source.suffix.lower() == ".dxf" else ".csv"
                if key == "terrain" and data[key]["kind"] == "tin_link":
                    suffix = ".kpgtin"
                path = folder / (key+suffix)
                shutil.copyfile(source, path)
                if sha256(path) != self.tracked[source]:
                    raise ValueError("참조 파일 복사 중 원본이 변경되었습니다.")
            data[key].update(path=path.name, sha256=sha256(path))
        path = folder / ("site.json" if self.site else "road.json")
        _save(path, data)
        return path, data

    @staticmethod
    def warnings(state, record, limits=None):
        return scan({**record, "input": state.project}, limits)

    def save(self, state, parent, *, limits=None, note="", work_start=None):
        from .design_history import commit_history, save_history
        from .editor_ledger import export

        if not isinstance(note, str) or len(note) > 240 or (note and not note.isprintable()):
            raise ValueError("변경 사유는 한 줄 240자 이내로 입력하세요")
        note = note.strip()
        limits = validate_limits(limits)
        expected = self.preview(state)
        warnings = self.warnings(state, expected, limits)
        if self.site:
            from .design_site import run
        else:
            run = road.run

        def build(folder):
            path, data = self._write_sources(folder / "input", state, expected, note)
            output, result = run(path, folder)
            output.rename(folder / "output")
            if hasattr(self, "background"):
                dest = folder/"input"/"existing.dxf"
                shutil.copyfile(self.background, dest)
                if sha256(dest) != self.tracked[self.background]:
                    raise ValueError("원본 현황 DXF를 다시 확인하세요.")
            if self.site:
                from .site_profile import export as export_profile
                export_profile(folder/"output", data, self.terrain)
            # 파일 재계산과 화면 수량이 어긋나는 판을 남기지 않는다.
            keys = ("station_m", "face", "block_id", "length_m", "cut_m2", "fill_m2", "cut_m3", "fill_m3", "issue")
            totals = result if self.site else (result["summaries"] or [{}])[0]
            if (result.get("reviews") != expected.get("reviews")
                    or result["quantity_complete"] != expected["quantity_complete"]
                    or any(totals.get(k) != expected[k] for k in ("cut_m3", "fill_m3"))
                    or len(rows_of(result)) != len(rows_of(expected))
                    or any(a.get(k) != b.get(k) for a, b in zip(rows_of(expected), rows_of(result))
                           for k in keys)):
                raise ValueError("화면과 저장한 설계의 재계산 결과가 다릅니다.")
            report = dict(format="KPG-edit/1", note=note,
                          source_sha256=getattr(self, "original_source_sha256", self.tracked[self.source]),
                          revision=data["revision"], original_revision=self.initial.project["revision"],
                          original_files={k: self.tracked[p] for k, p in self.files.items()},
                          geometry_checks_reset="geometry_checks" in self.initial.project
                                                and "geometry_checks" not in data)
            if not self.site:
                review_changes = design_checks.changes(self.baseline["reviews"], expected["reviews"])
                report["review_changes"] = review_changes
                _save(folder / "output" / "review_changes.json", review_changes)
            for key in ("cut_m3", "fill_m3"):
                x, y = self.baseline[key], expected[key]
                report[key] = dict(before=x, after=y, delta=_delta(x, y))
            report["warning_count"] = len(warnings)
            report["ledger"] = export(folder, self, result, note, warnings)
            _save(folder / "output" / "quantity_warnings.json", dict(limits=limits, warnings=warnings))
            _save(folder / "changes.json", report)
            changes = list(differences(self.baseline, expected))
            if changes:
                write_csv(folder / "changes.csv", tuple(changes[0]), changes)
            if work_start:
                from time import perf_counter
                from .design_audit_io import _csv_report
                a, b = work_start
                times = {"설계명": data["name"], "입력과 첫 계산(초)": round(b-a, 1),
                         "편집과 출력(초)": round(perf_counter()-b, 1), "변경 사유와 막힌 점": note}
                _csv_report(folder/"output"/"work_time.csv", list(times), [times])
            save_history(folder, self, state, report, limits)
            _verify_inputs(self.tracked)
            return report

        folder, report = _publish(parent, "design-edit", build)
        commit_history(self, folder)
        return folder, report
