"""보완 전후 공통점과 보완 영향권 밖 표본을 구별한다."""
from collections import Counter

from scipy.spatial import cKDTree

from .design_ground_stats import INDEPENDENT, SURFACES, _stats


def _group(faces, changed):
    if not faces:
        return "결측"
    inside = set(faces) & changed
    if not inside:
        return "밖"
    return "안" if len(inside) == len(faces) else "경계"


def influence(mesh, edits, source, final, policy, registered):
    previous = (mesh.link or {}).get("revisions", [])
    patches = [p for revision in previous for p in revision["patches"]]
    changed = {i for p in patches + edits for i in p["faces"]}
    control = [(r["e_m"], r["n_m"]) for r in source if r["role"] == "gcp" and not r.get("pending")]
    index = cKDTree(control) if control else None
    radius = policy.get("gcp_radius_m")
    details = []
    for a, b in zip(source, final, strict=True):
        if a["role"] not in INDEPENDENT:
            continue
        near = float(index.query([a["e_m"], a["n_m"]])[0]) if index else None
        common = a["delta_m"] is not None and b["delta_m"] is not None
        details.append(dict(id=a["id"], observation_id=a["observation_id"], surface=a["surface"],
                            faces=a["faces"], influence=_group(a["faces"], changed) if common else "결측",
                            before_m=a["delta_m"], after_m=b["delta_m"], step_id=a["step_id"],
                            step_error_m=b["step_error_m"], nearest_gcp_m=near,
                            in_gcp_radius=near <= radius if radius is not None and near is not None else None))
    summaries = []
    for kind in SURFACES:
        rows = [r for r in details if r["surface"] == kind]
        counts = Counter(r["influence"] for r in rows)
        common = [r for r in rows if r["influence"] != "결측"]
        outside = [r for r in common if r["influence"] == "밖"]
        pairs = Counter(r["step_id"] for r in outside if r["step_id"])
        steps = [abs(r["step_error_m"]) for r in outside if r["step_error_m"] is not None
                 and pairs[r["step_id"]] == 2]
        eligible = len(outside) if registered else 0
        minimum = policy.get("surface_min_checks", {}).get(kind, policy["min_checks"])
        enough = eligible >= minimum and len(pairs) == len(steps)
        summaries.append(dict(
            surface=kind, minimum=minimum, inside=counts["안"], boundary=counts["경계"], outside=counts["밖"],
            missing=counts["결측"], independent_outside=eligible, valid_steps=len(steps),
            max_step_abs_m=max(steps, default=None), review="수치 검토" if enough else "미검증",
            before=_stats([r["before_m"] for r in common]), after=_stats([r["after_m"] for r in common]),
            outside_stats=_stats([r["after_m"] for r in outside]),
            gcp_stats=_stats([r["after_m"] for r in common if r["in_gcp_radius"]]) if radius is not None else None,
        ))
    return details, summaries
