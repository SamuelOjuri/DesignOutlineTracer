"""Evidence for a proposed perimeter. Never edit the sketch or consult a reference."""
from math import dist

from shapely.geometry import LineString

from .walls import JOIN, PROJECT, rounded


SUPPORTED = "supported"
CONFLICT = "conflicting_evidence"
INSUFFICIENT = "insufficient_evidence"
UNRESOLVED = "unresolved"
INVALID = "invalid_geometry"

# A missing measurement is recorded independently. It does not, by itself,
# warrant a designer query about an otherwise well located section.
FACES = {"inner_parapet": "insulation contact face", "outer_roof": "outer roof edge",
         "roof_deck": "structural deck edge"}


def _match(walls, a, b, phase7):
    """Find one stable section along the actual edge, including manual edits.

    Query the full index. The capped stroke samples in the observation can omit
    the ends of a long wall. A single supported stroke somewhere is insufficient.
    """
    hits = []
    for j in walls.tree.query(LineString([a, b]), predicate="dwithin", distance=JOIN):
        face = walls.faces[j]
        run = walls.run_support(face, a, b) if phase7 else face.run_support(a, b)
        if run["supported"]:
            hits.append((run["offset"], -run["ink"], face.key, face))
    return min(hits)[-1] if hits else None


def _alternative(walls, face, a, b, traced):
    """Distinguish plausible alternative terminations from incidental parallels.

    A competing run must reach both stations without an interruption. If the
    chosen line ends at both corners, a line running past them or stopping
    short does not explain the two turns equally well.
    """
    ends = [max(face.support(p)) for p in (a, b)]
    for key, offset, overlap in walls.parallels(walls.positions[face.key]):
        if key in traced or overlap < dist(a, b)-2*PROJECT:
            continue
        other = walls.faces[walls.positions[key]]
        run = other.run_support(a, b)
        if run["ink"] <= JOIN or run["gaps"] or run["projection"] > PROJECT:
            continue
        rival = [max(other.support(p)) for p in (a, b)]
        if all(y <= max(JOIN, x) for x, y in zip(ends, rival)):
            return dict(face=key, offset=offset)
    return None


def _junction(face, neighbour, p):
    if face is None or neighbour is None:
        return INSUFFICIENT
    gap, through = face.support(p)
    missing, past = neighbour.support(p)
    if max(gap, missing) > JOIN:
        return INSUFFICIENT
    if face is not neighbour and min(through, past) > JOIN:
        return CONFLICT
    return SUPPORTED


def _nearby_termination(walls, face, neighbour, p, far, opposite):
    """A supported T can have two closely spaced termination stations.

    Inspect where the through wall ends exactly on a parallel spanning the
    adjoining run. That line may continue well beyond the corner, so it is
    not necessarily an equally good alternative under the two-elbow test.
    """
    if not face or not neighbour or face is neighbour:
        return None
    gap, through = face.support(p)
    if not JOIN < through <= PROJECT or max(gap, *neighbour.support(p)) > JOIN:
        return None
    ends = {walls.faces[j].key: q for j, q, g, h, u, _ in walls.joins(walls.positions[face.key])
            if max(g, h, u) <= JOIN and abs(dist(p, q)-through) <= JOIN}
    if not ends:
        return None
    for key, _, _ in walls.parallels(walls.positions[neighbour.key]):
        if key not in ends:
            continue
        other = walls.faces[walls.positions[key]]
        span = other.run_support(p, far)
        if span["projection"] > JOIN or span["gaps"] or span["ink"] <= JOIN:
            continue
        # Report the actual separation at this junction, not the average
        # offset along a long, potentially skewed, neighbouring wall.
        check = dict(at=rounded(p), alternative_join=rounded(ends[key]), alternative_face=key,
                     offset_px=round(dist(p, ends[key]), 3),
                     reason="The wall runs past the turn to another parallel line. "
                     "Check the contact face at both ends and preserve supported returns.")
        for k, offset, _ in walls.parallels(walls.positions[face.key]):
            if abs(offset) > PROJECT:
                continue
            run = walls.faces[walls.positions[k]].run_support(p, opposite)
            if run["projection"] <= JOIN and run["ink"] > JOIN:
                check["parallel"] = dict(face=k, offset_px=offset, interrupted=bool(run["gaps"]))
                break
        return check
    return None


def _return(face, before, after, a, b):
    """A short connector is credible when both adjoining faces end at its elbows."""
    if not (face and before and after):
        return INSUFFICIENT
    ends = ((before, a), (face, a), (face, b), (after, b))
    if any(f.support(p)[1] > JOIN for f, p in ends):
        return CONFLICT
    if face.run_support(a, b)["gaps"] or any(f.support(p)[0] > JOIN for f, p in ends):
        return INSUFFICIENT
    return SUPPORTED


def _dimension_question(issues, labels):
    if any(issue["risk"] == "dimension_scale_conflict" for issue in issues):
        return "The figured dimensions imply different scales. Which dimensions, units and view govern this run?"
    label = labels[issues[0]["id"]]
    value = f"{label.value:g}" + ("" if label.unit == "unknown" else f" {label.unit}")
    return (f"The witness lines for {value} suggest a different wall position. "
            "Does the insulation continue along that wall or return around a projection here?")


def _midpoint(a, b):
    return [(x+y)/2 for x, y in zip(a, b)]


def _review(section, status, rule, point, reason):
    section["assessments"]["boundary_interpretation"] = status
    section.update(classification=status, rule=rule, at=rounded(point), reason=reason)
    return section


def _section(i, a, b, edge, face, neighbours, alternative, dimensions, labels, policy):
    before, after = neighbours
    joins = [_junction(face, before, a), _junction(face, after, b)]
    issues = [issue for issue in dimensions.get("issues", []) if issue["edge"] == i]
    spans = [s for s in dimensions.get("comparisons", []) if s["edge"] == i]
    # A dimension discrepancy is localised to the affected adjoining edge by
    # DimensionIndex. Don't also flag the entire transverse span.
    agreement = INSUFFICIENT
    if any(s["status"] == "aligned" for s in spans):
        agreement = SUPPORTED
    if issues or any(s["status"] == "review" for s in spans):
        agreement = CONFLICT
    interrupted = "interrupted_or_inferred_face" in edge["risks"]
    junction = CONFLICT if CONFLICT in joins else INSUFFICIENT if INSUFFICIENT in joins else SUPPORTED
    connector = "short_connector_check_face_change" in edge["risks"]
    if connector:
        junction = _return(face, before, after, a, b)
    assessment = dict(
        geometric_alignment=INSUFFICIENT if interrupted else SUPPORTED,
        construction_identification=CONFLICT if alternative else SUPPORTED if face else INSUFFICIENT,
        boundary_interpretation=SUPPORTED,
        junction_validity=junction,
        dimensional_agreement=agreement,
    )
    result = dict(edge=i, classification=SUPPORTED, assessments=assessment,
                  face=face.key if face else None, joins=joins)
    if spans or issues:
        result["dimension_ids"] = sorted({s["id"] for s in spans+issues})
    if alternative:
        result["alternative"] = alternative
    if face:
        ends = [face.support(p) for p in (a, b)]
        result["projection"] = rounded([gap for gap, _ in ends])
        result["continuation"] = rounded([past for _, past in ends])
        gaps = face.run_support(a, b)["gaps"]
        if gaps:
            result["gaps"] = [[rounded(face.at(u)), rounded(face.at(v))] for u, v in gaps]

    # Give the designer a single primary question per edge. Keep the five
    # independent findings and the underlying measurements for inspection.
    name = FACES[policy]
    midpoint = _midpoint(a, b)
    if issues:
        return _review(result, CONFLICT, "B08", issues[0]["join"], _dimension_question(issues, labels))
    if connector and junction == CONFLICT:
        return _review(result, CONFLICT, "B03", midpoint, "A wall continues past this short step. "
                       "Does a projection displace the insulation here or does the wall continue?")
    if CONFLICT in joins:
        return _review(result, CONFLICT, "B06", (a, b)[joins.index(CONFLICT)],
                       f"Both lines continue through this corner. Which junction actually turns the {name}?")
    if alternative:
        return _review(result, CONFLICT, "B01", midpoint, f"Two parallel lines could define the {name}. "
                       "Which face does the perimeter detail identify at both ends?")
    if connector and junction == INSUFFICIENT:
        return _review(result, INSUFFICIENT, "B03", midpoint, "The short step lacks two clear returns. "
                       "Does a projection displace the insulation here or does the wall continue?")
    if not face:
        if edge["ink"] >= .5 and interrupted:
            return _review(result, INSUFFICIENT, "B06", midpoint,
                           "The visible outline has no matching straight wall section. "
                           "Does the field follow the drawn shape or meet at a sharp corner?")
        return _review(result, INSUFFICIENT, "B04", midpoint, f"No continuous line locates this {name}. "
                       "Where does the field end across this section?")
    if max(gap for gap, _ in ends) > JOIN:
        p = max((a, b), key=lambda p: face.support(p)[0])
        return _review(result, INSUFFICIENT, "B04", p, f"The {name} stops short of this corner. "
                       "Does it continue to the proposed join or return before it?")
    if gaps:
        gap = max(result["gaps"], key=lambda pair: dist(*pair))
        return _review(result, INSUFFICIENT, "B04", _midpoint(*gap),
                       f"The {name} disappears and resumes in line. Does the insulation continue through the gap?")
    if interrupted:
        return _review(result, INSUFFICIENT, "B04", midpoint,
                       f"The proposed line only partly follows the {name}. Where should the run meet the wall?")
    if any(s["status"] == "projected" for s in spans):
        return _review(result, INSUFFICIENT, "B08", midpoint,
                       "The measured span only fits by extending a wall line. "
                       "Does the insulation reach that projected junction?")
    return result


def assess(drawing, path, check, policy, *, phase7=True):
    """Record the strongest actionable finding separately from the five tests."""
    if check["status"] not in ("valid", "open"):
        return dict(classification=INVALID, sections=[])
    closed = check["status"] == "valid"
    edges = check["edges"]
    if not edges:
        return dict(classification=INSUFFICIENT, sections=[])
    walls = drawing.walls
    labels = {r.label.id: r.label for r in drawing.dimensions.local}
    runs = list(zip(path, path[1:]+path[:int(closed)]))
    faces = [_match(walls, a, b, phase7) for a, b in runs]
    traced = {f.key for f in faces if f}
    sections, precision = [], []
    for i, (a, b) in enumerate(runs):
        face = faces[i]
        before = faces[i-1] if i or closed else None
        after = faces[(i+1) % len(faces)] if i+1 < len(faces) or closed else None
        alternative = _alternative(walls, face, a, b, traced) if face else None
        sections.append(_section(i, a, b, edges[i], face, (before, after), alternative,
                                 check.get("dimensions", {}), labels, policy))
        if phase7 and closed and sections[-1]["classification"] == SUPPORTED:
            for neighbour, p, far, opposite in ((before, a, path[i-1], b), (after, b, path[(i+2) % len(path)], a)):
                if item := _nearby_termination(walls, face, neighbour, p, far, opposite):
                    precision.append(dict(edge=i, **item))
    statuses = {s["classification"] for s in sections}
    status = CONFLICT if CONFLICT in statuses else INSUFFICIENT if INSUFFICIENT in statuses or not closed else SUPPORTED
    result = dict(classification=status, sections=sections)
    if precision:
        result["precision_checks"] = precision
    return result
