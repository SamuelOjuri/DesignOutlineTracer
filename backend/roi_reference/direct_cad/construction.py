"""Section-based operations on the same reversible sketch as manual CAD."""
from math import dist

from .cad import verify
from .walls import JOIN


class Construction:
    operations = {"inspect_wall_face", "compare_wall_faces", "inspect_junction", "read_dimensions",
                  "construct_corner", "trace_wall", "continue_boundary", "verify_boundary"}

    def __init__(self, sketch, policy="inner_parapet", *, phase7=True):
        self.sketch = sketch
        self.policy = policy
        self.phase7 = phase7
        self.drawing = sketch.drawing
        self.index = self.drawing.walls
        self.known = set()

    def reveal(self, evidence):
        for item in evidence["items"]:
            self.known.add(item["id"])
            for name in ("parallel", "joins", "transitions"):
                self.known.update(row[0] for row in item[name])
            self.known.update(row[1] for row in item["transitions"])
        return evidence

    def reveal_checks(self, check):
        verification = check.get("verification", {})
        for section in verification.get("sections", []):
            if section["face"] is not None:
                self.known.add(section["face"])
            if "alternative" in section:
                self.known.add(section["alternative"]["face"])
        for item in verification.get("precision_checks", []):
            self.known.add(item["alternative_face"])
            if "parallel" in item:
                self.known.add(item["parallel"]["face"])
        return check

    def lookup(self, key):
        if type(key) is not int or key not in self.known:
            raise ValueError("inspect_wall_first")
        return self.index.positions[key]

    def run_support(self, face, a, b):
        return self.index.run_support(face, a, b) if self.phase7 else face.run_support(a, b)

    def apply(self, action):
        op = action["op"]
        path = self.sketch.path
        if op == "verify_boundary":
            check = verify(self.drawing, path, self.sketch.closed, policy=self.policy, phase7=self.phase7)
            if "face" in action or "edge" in action:
                face = self.index.faces[self.lookup(action.get("face"))]
                edge = action.get("edge")
                if type(edge) is not int or not 0 <= edge < len(check["edges"]):
                    raise ValueError("unknown_edge")
                check["selection"] = self.run_support(face, path[edge], path[(edge+1) % len(path)])
            return self.reveal_checks(check)

        i = self.lookup(action.get("face"))
        face = self.index.faces[i]
        if op == "read_dimensions":
            dims = self.drawing.dimensions
            members = set(face.members)
            rows = [r for r in dims.readings if members.intersection(r.faces)]
            items = [r.summary(dims.lines) for r in rows[:8]]
            self.sketch.visible.update(f[0] for item in items for f in item["faces"])
            return dict(status=dims.status, items=items, omitted=len(rows)-len(items),
                        calibration=dims.calibration)
        if op in ("inspect_wall_face", "compare_wall_faces"):
            ids = [i]
            result = {}
            if op == "compare_wall_faces":
                j = self.lookup(action.get("other"))
                pair = next((p for p in self.index.parallels(i) if p[0] == action["other"]), None)
                if pair is None:
                    raise ValueError("not_parallel_neighbours")
                result.update(offset=pair[1], overlap=pair[2])
                ids.append(j)
            items = [self.index.describe(k, self.index.lines[k].bounds) for k in ids]
            return self.reveal(dict(result, items=items))

        if op in ("inspect_junction", "construct_corner") or "other" in action:
            j = self.lookup(action.get("other"))
            join = next((row for row in self.index.joins(i) if row[0] == j), None)
            if join is not None:
                _, p, gap, missing, through, past = join
                note = dict(point=list(p), projection=[gap, missing], continuation=[through, past])
            else:
                measured = self.index.measured_join(face.key, action["other"]) if self.phase7 else None
                if not measured:
                    raise ValueError("unsupported_junction")
                if measured["status"] != "projected" and op != "inspect_junction":
                    raise ValueError("measured_projection_over_limit")
                p = measured["point"]
                note = dict(measured, point=list(p),
                            continuation=[face.support(p)[1], self.index.faces[j].support(p)[1]])
                note["measurement"] = note.pop("status")
            if op == "inspect_junction":
                x, y = p
                window = (x-JOIN, y-JOIN, x+JOIN, y+JOIN)
                return self.reveal(dict(note, items=[self.index.describe(k, window) for k in (i, j)]))
        else:
            if action.get("end") not in ("start", "end"):
                raise ValueError("choose_face_end_or_other")
            p = getattr(face, action["end"])
            note = dict(projection=[0])

        inferred = max(note["projection"]) > JOIN
        if path:
            support = self.run_support(face, path[-1], p)
            if not support["supported"]:
                raise ValueError("unsupported_wall_run")
            note["run"] = support
            inferred |= support["projection"] > JOIN or bool(support["gaps"])
            if op == "continue_boundary" and not (support["gaps"] or support.get("measured_projection")):
                raise ValueError("no_interruption")
        elif op == "continue_boundary":
            raise ValueError("start_boundary_first")
        why = action.get("why")
        if inferred and (not isinstance(why, str) or not why.strip() or len(why) > 1000):
            raise ValueError("explain_wall_inference")
        if len(path) >= 3 and dist(p, path[0]) < 1e-7:
            edit = dict(op="close")
        else:
            edit = dict(op="add" if path else "start", xy=list(p))
        return {**self.sketch.apply(edit), **note}

