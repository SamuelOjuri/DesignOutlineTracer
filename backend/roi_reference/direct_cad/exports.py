"""Unitless, editable evaluation drafts. Never include the signed-off rings."""
from base64 import b64encode
from json import dumps
from zipfile import ZipFile, ZIP_DEFLATED


def dxf(rings, height):
    # The production exporter requires a physical scale. Use unitless R12
    # POLYLINEs here, with the origin at the lower left of the full sheet.
    values = [0, "SECTION", 2, "HEADER", 9, "$ACADVER", 1, "AC1009", 0, "ENDSEC",
              0, "SECTION", 2, "ENTITIES"]
    for ring in rings:
        values.extend([0, "POLYLINE", 8, "DRAFT_PIXEL_UNITS", 66, 1, 10, 0, 20, 0, 30, 0, 70, 1])
        for x, y in ring:
            values.extend([0, "VERTEX", 8, "DRAFT_PIXEL_UNITS", 10, x, 20, height-y, 30, 0])
        values.extend([0, "SEQEND", 8, "DRAFT_PIXEL_UNITS"])
    values.extend([0, "ENDSEC", 0, "EOF"])
    return ("\r\n".join(map(str, values))+"\r\n").encode("ascii")


def export_drafts(directory, report):
    links = {}
    with ZipFile(directory / "drafts.zip", "w", ZIP_DEFLATED) as archive:
        archive.writestr("README.txt", "Development drafts only. Designer confirmation required.\n"
                         "No physical scale. One DXF unit equals one source pixel at PDF.js scale 2.\n"
                         "Each JSON records source coordinates x right, y down and zero-based edge indices.\n"
                         "For DXF the sheet origin is bottom left. X = x and Y = sheet height - y.\n"
                         "An edge goes from its vertex to the next vertex, including closure.\n"
                         "Only delivered, valid proposals are included. No approved geometry.\n")
        for cid, case in report["cases"].items():
            for n, pair in enumerate(case["attempts"], 1):
                for method in ("v9" if "v9" in pair else "direct", "v8"):
                    row = pair[method]
                    if not row["valid"]:
                        continue
                    name = f"{cid}-{method}-{n}"
                    content = dxf(row["rings"], case["size"][1])
                    links[name] = b64encode(content).decode()
                    archive.writestr(name+".dxf", content)
                    export = {k: row[k] for k in ("rings", "flags", "warnings", "status", "evidence")}
                    if row.get("verification"):
                        export["verification"] = row["verification"]
                    export.update(sheet_px=case["size"], method=method, mode=report["mode"],
                                  unit="source_px", approved=False)
                    archive.writestr(name+".json", dumps(export, indent=2))
    return links
