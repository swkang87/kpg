"""발행 근거를 단면, 구간, 역할별로 기록한다. 판번호와 물리 단면을 구별한다."""

from itertools import pairwise

from .revisions import fingerprint


def index_sections(rows, widths, *, axis_sha, terrain_sha, context):
    """측점 번호는 대응 후보만 찾는다. 접선 이동, 방향 반전, 지형 변경은 승계하지 않는다."""
    sections = {}
    edges = {}
    for row, width in zip(rows, widths, strict=True):
        key = row["station_id"] + "/" + row["face"]
        if key in sections:
            raise ValueError("중복 단면 키")
        e, n = row["e_m"], row["n_m"]
        x, y = row["right_e"], row["right_n"]
        ends = [[e + x * d, n + y * d] for d in (-row["left_width_m"], row["right_width_m"])]
        geometry = [e, n, x, y, ends]
        shape = {
            k: row.get(k)
            for k in ("ground", "design", "stripped", "surface", "work_items", "cut_m2", "fill_m2", "issue")
        }
        inputs = dict(
            measurement=width["source_sha256"],
            correction=fingerprint(width.get("correction")),
            removal=width["removal_sha256"],
            terrain=terrain_sha,
            context=context,
            crossline=fingerprint(geometry),
            shape=fingerprint(shape),
        )
        sections[key] = dict(axis_sha256=axis_sha, crossline=geometry, inputs=inputs, digest=fingerprint(inputs))
    for a, b in pairwise(rows):
        if a["station_m"] == b["station_m"]:
            continue
        first, last = (r["station_id"] + "/" + r["face"] for r in (a, b))
        parts = [sections[first]["digest"], sections[last]["digest"], b["station_m"] - a["station_m"]]
        if "terrain_span" in b:
            span = b["terrain_span"]
            if not span["terrain_sha256"]:
                raise ValueError("해당 구간의 지형 근거를 확인할 수 없습니다")
            parts.extend([span["terrain_sha256"], span["blocked"]])
        edges[first + " -> " + last] = fingerprint(parts)
    return sections, edges


def compare(prior, current):
    """삭제도 변경이다. 근거가 없어졌을 때 0으로 간주하지 않는다."""
    diff = {}
    for key in ("sections", "edges", "roles"):
        a, b = prior.get(key, {}), current.get(key, {})

        def token(v):
            return v["digest"] if key == "sections" else v

        same = sorted(h for h in a.keys() & b.keys() if token(a[h]) == token(b[h]))
        diff[key] = dict(unchanged=same, stale=sorted(a.keys() - set(same)), added=sorted(b.keys() - a.keys()))
    diff["stale"] = bool(prior and prior["digest"] != current["digest"])
    return diff
