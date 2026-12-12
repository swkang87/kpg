"""입력 식별과 계산판 분기. 원본과 이미 만든 판의 설정은 변경하지 않는다."""
from copy import deepcopy
from hashlib import sha256
import json


def fingerprint(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return sha256(encoded.encode("utf-8")).hexdigest()


def input_fingerprint(project):
    """절대경로·표시 순서와 정책은 제외하고 자료 내용과 그 해석에 필요한 조건을 남긴다."""
    sources = [{k: v for k, v in spec.items() if k != "path"} for spec in project["sources"]]
    if any("sha256" not in item for item in sources):
        raise ValueError("입력 자료 지문이 없습니다")
    sources.sort(key=lambda s: s["source_id"])
    return fingerprint({"mode": project["mode"], "sources": sources})


def _label(base, suffix):
    # 새 이름도 v2의 128자 제한 안에 들어가도록 한다.
    if len(base) > 126:
        base = base[:108] + "-" + fingerprint(base)[:16]
    return f"{base}-{suffix}"


def split(project):
    """같은 야장에서 재현판과 개선판을 만든다. 채택한 파생 단면은 개선판에서만 쓴다."""
    before, after = deepcopy(project), deepcopy(project)
    before.update(revision=_label(project["revision"], "R"), revision_kind="reproduction",
                  scenario_role="reproduction")
    before["quantity_policy"]["transition_mode"] = "existing_only"
    before.pop("accepted_transitions", None)
    after.update(revision=_label(project["revision"], "I"), revision_kind="improvement",
                 scenario_role="alternative")
    after["quantity_policy"]["transition_mode"] = "warn_and_suggest"
    # 특정 시나리오에서 작성한 변경 사유를 반대쪽 판에 옮기지 않는다.
    if project.get("scenario_role") is not None:
        other = after if project["scenario_role"] == "reproduction" else before
        other.pop("change_note", None)
    return before, after


def resolve(project, transition_mode=None):
    """예전 단일 실행 옵션을 유지하되 명시한 재현판의 전환 정책은 변경할 수 없다."""
    resolved = deepcopy(project)
    policy = resolved["quantity_policy"]
    mode = policy["transition_mode"] if transition_mode is None else transition_mode
    if mode not in ("warn_and_suggest", "existing_only"):
        raise ValueError("지원하지 않는 전환점 정책입니다")
    if resolved.get("revision_kind") == "reproduction" and mode != "existing_only":
        raise ValueError("재현판의 정책은 existing_only로 고정합니다")
    if mode == "existing_only" and resolved.get("accepted_transitions"):
        raise ValueError("existing_only에서는 전환점을 채택할 수 없습니다. 두 판을 만들려면 design-pair를 사용하세요")
    kind = resolved.setdefault("revision_kind", "reproduction" if mode == "existing_only" else "improvement")
    if mode != policy["transition_mode"]:
        resolved["revision"] = _label(project["revision"], "R" if kind == "reproduction" else "I")
    policy["transition_mode"] = mode
    return resolved
