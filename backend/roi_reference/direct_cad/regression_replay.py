"""Phase 12 drawing-only replay. Never instantiate a live provider or read a scoring reference."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from backend.app import outline_geometry as geometry
from backend.app.config import Settings
from backend.app.gemini import OUTLINE_SYSTEM_PROMPT, ProviderResult
from backend.app.images import prepare_image
from backend.app.outline_models import ConstructionEvidence, OutlineInput, OutlineProposal
from backend.app.outline_service import OutlineService
from backend.app.outline_v9 import Evidence
from backend.app.outline_verification import _safe
from backend.app.service import RoiService

from ..outline_benchmark import PRIVATE, load_captures
from ..outline_review_renderer import PdfJsRenderer
from .benchmark import ArchivedFirstPass, CONTEXT, REPEATS, verify_run
from .provider import Replay, read
from .source import REGIONS, ROOT, Region


# The two published controls contain the pre-Phase-10 v9 fit of the *same* v8 reply.
PHASE8 = "live-6wqjfopi"
SINGLE = "live-2qtcvdy6"
EARLIER = "live-ygbvgza5"
CONTROLS = {PHASE8: "offline-1l9h8j3k", SINGLE: "offline-rrw6rydn"}
UNSCORED = Region("tp17256", "TP17256_25.01_A",
                  "085d368839af24b3ff89836f7aa878ce9beea9aa7422de91d967fc838f7c507b", (0, 0, 1000, 1000))


def verify_inputs():
    protocols = {name: verify_run(ROOT / name) for name in (PHASE8, SINGLE, EARLIER, *CONTROLS.values())}
    primary = protocols[SINGLE]
    for name, protocol in protocols.items():
        if (protocol["pages"] != primary["pages"] or protocol["settings"] != primary["settings"]
                or protocol["repeats"] != REPEATS
                or protocol["mode"] != ("offline" if name in CONTROLS.values() else "live")):
            raise ValueError(f"unpaired_capture {name}")
    for live, control in CONTROLS.items():
        if protocols[control]["replayed"] != live or not protocols[control]["v9"]["same_reply"]:
            raise ValueError(f"unpaired_control {control}")
    return primary


class OfflineProvider:
    """The service has only this one route to a reply, including on a cache miss."""
    ready = True

    def start(self, replay):
        self.replay = replay
        self.calls = 0
        self.error = None

    async def generate_with_context(self, crop, prompt, schema, overview):
        self.calls += 1
        if self.calls != 1:
            raise ValueError("duplicate_generation")
        try:
            text = await self.replay(OUTLINE_SYSTEM_PROMPT, prompt, [("", crop), (CONTEXT, overview)])
        except ValueError as exc:
            self.error = exc
            raise
        return ProviderResult(text)

    async def close(self):
        pass


def points(proposal, field="points"):
    return [[p["x"], p["y"]] for p in proposal[field]]


async def service_fit(service, request, arm, replay):
    """Share the page and cache between arms. A repeat gets a fresh service."""
    provider = service.provider
    provider.start(replay)
    service.settings = service.settings.model_copy(update={"outline_v9_prompt": "v9" if arm == "v9" else "v8"})
    request = request.model_copy(update={"request_id": arm})
    if arm == "v8":
        request = request.model_copy(update={"construction": None})
    outlines = OutlineService(service)
    try:
        result = await outlines.generate("offline", request)
    except Exception:
        # Production masks exceptions from providers. Retain the replay mismatch locally.
        if provider.error:
            raise provider.error from None
        raise
    cached = await outlines.generate("offline", request.model_copy(update={"request_id": arm+"_again"}))
    if (provider.calls != 1 or result.run.cached or result.run.provider_attempts != 1
            or not cached.run.cached or cached.run.provider_attempts != 0
            or cached.model_dump(exclude={"run", "request_id"}) != result.model_dump(exclude={"run", "request_id"})
            or result.run.algorithm_version != ("source-supported-outline-v8" if arm == "v8"
                                                 else "source-supported-outline-v9")
            or result.run.prompt_version != ("roof-outline-v9" if arm == "v9" else "roof-outline-v1")):
        raise ValueError(f"generation_or_cache_drift {arm}")
    return result.model_dump(include={"status", "warnings", "proposals", "measured_alternative"},
                             exclude={"proposals": {"__all__": {"id"}}})


def saved_reply(batch, cid, n, arm):
    method = "v9" if arm == "v9" else "v8"
    row = read(ROOT / batch / f"{cid}-{n}-{method}/result.json")
    record, = row["records"]
    if (record["finish"] != "STOP" or not record["dispatched"] or not record["reply"]
            or record != read(ROOT / batch / f"{cid}-{n}-{method}/call-1.json")):
        raise ValueError(f"incomplete_reply {batch} {cid} {n} {method}")
    if arm == "v8_prompt_v9_fit" and batch in CONTROLS:
        row = read(ROOT / CONTROLS[batch] / f"{cid}-{n}-v9/result.json")
        if row["records"] != [dict(dispatched=False, source_slot=record["slot"])]:
            raise ValueError("wrong_control_reply")
    return Replay([record]), row


async def replay_region(i, region, page, protocol):
    cid = region.case_id
    if page.context.source_image_hash != protocol["pages"][cid]:
        raise ValueError(f"render_changed {cid}")
    settings = Settings(**protocol["settings"], outline_v9_enabled=True)
    image = prepare_image(page.png, settings)
    request = OutlineInput(schema_version="outline-1", request_id="offline", page_id=page.context.page_id,
                           source_image_hash=image.source_hash, roi_revision=1, geometry_revision=0,
                           roi=dict(id=cid, revision=1, box_2d=region.roi), boundary_policy=region.boundary_policy,
                           vector_segments=page.vectors, construction=page.native["construction"])
    rows = []
    for batch in (PHASE8, SINGLE, EARLIER, "review"):
        for n in range(1, REPEATS+1):
            service = RoiService(settings, OfflineProvider())
            try:
                service.upload("offline", page.context, image)
                arms = ["v8", "v8_prompt_v9_fit"] + (["v9"] if batch == SINGLE else [])
                for arm in arms:
                    if batch == "review":
                        replay, saved = ArchivedFirstPass(i, n), None
                    else:
                        replay, saved = saved_reply(batch, cid, n, arm)
                    result = await service_fit(service, request, arm, replay)
                    if arm == "v8" and saved and any(result[k] != saved[k] for k in ("status", "proposals", "warnings")):
                        raise ValueError(f"v8_drift {cid} {batch} {n}")
                    rows.append(dict(batch=batch, case_id=cid, attempt=n, arm=arm, result=result,
                                     baseline=saved["rings"] if saved else None))
            except Exception as exc:
                exc.add_note(f"Development replay {cid} {batch} repeat {n}")
                raise
            finally:
                await service.close()
    return rows


# Before the request/receipt protocol, only the crop and raw text were retained.
# Pin the November and December fixture pairs, independently of later captures.
ARCHIVE_HASHES = {
    "251004-terrace": "878e85bdd81788765d6032aec6e48e4ba60b9160c08d8c45ae7dd20bbbe2e812",
    "tp17202-north": "62189fb54daf587d6bfedc9efb1c2396817333c218dfefc26ce24c22a18221da",
    "tp17202-south": "048bb0a31361de3c475f3a9f2e2b01f7c5b80574e342527a1430753fd3dd01c1",
    "tp17221-roof": "8d59b5f03873935446d938cee44adb5a08fbeaa5dddd95040660dd72de10be62",
}
DATES = ("2026-11-02", "2026-12-08")


def archive_rows(region, page):
    """Geometry compatibility only. No claim that a legacy model saw today's prompt or pixels."""
    cid = region.case_id
    folder = PRIVATE / "captures" / cid
    files = sorted(p for date in DATES for p in folder.glob(date.replace("-", "")+"T*")
                   if p.suffix in (".txt", ".json"))
    if sha256(b"".join(sha256(p.read_bytes()).digest() for p in files)).hexdigest() != ARCHIVE_HASHES[cid]:
        raise ValueError(f"archive_changed {cid}")
    prepared = geometry.prepare_outline_crop(page.png, region.roi)
    index = Evidence(region.roi, prepared.source.page_size, page.vectors,
                     ConstructionEvidence.model_validate(page.native["construction"]))
    def fit(polygons, construction):
        return geometry.refine_outline_polygons(page.png, region.roi, prepared.crop, polygons, page.vectors,
                                                 source=prepared.source, cleanup="shapely",
                                                 boundary_policy=region.boundary_policy, construction=construction)

    rows = []
    for record in load_captures(cid):
        if not record["captured_at"].startswith(DATES):
            continue
        if record["case_id"] != cid or record["crop"] != prepared.crop:
            raise ValueError(f"archive_crop_mismatch {cid}")
        row = dict(batch="archive", case_id=cid, attempt=record["captured_at"], arm="legacy_v9_fit")
        rows.append(row)
        if record["finish_reason"] != "STOP" or record["outcome"] != "parsed":
            row["failure"] = record["error"]["category"]
            continue
        row["baseline"] = [points(p) for p in fit(record["polygons"], None)["proposals"]]
        row["result"] = fit(record["polygons"], index)
        for proposal in row["result"]["proposals"]:
            OutlineProposal(id="archive", **proposal)
    return rows


def unscored_page(page):
    """Use the real TP17256 page with artificial inputs. No approved ROI or reference is assumed."""
    prepared = geometry.prepare_outline_crop(page.png, UNSCORED.roi)
    index = Evidence(UNSCORED.roi, prepared.source.page_size, page.vectors,
                     ConstructionEvidence.model_validate(page.native["construction"]))

    def fit(polygons):
        return geometry.refine_outline_polygons(page.png, UNSCORED.roi, prepared.crop, polygons, page.vectors,
                                                source=prepared.source, cleanup="shapely", construction=index)

    if not page.vectors or fit([]) != dict(status="no_outline", proposals=[], warnings=[]):
        raise ValueError("unexpected_tp17256_scope")
    # Spread five disjoint boxes across the full page, including its non-zero PDF origin.
    boxes = [[dict(x=x+dx, y=y) for dx, y in ((0, 400), (100, 400), (100, 600), (0, 600))]
             for x in range(100, 901, 180)]
    result = fit(boxes)
    rings = [points(p) for p in result["proposals"]]
    if len(rings) != len(boxes) or not geometry._disjoint(rings) or "measured_alternative" in result:
        raise ValueError("tp17256_component_change")
    for p in result["proposals"]:
        OutlineProposal(id="component", **p)
        if not _safe(points(p), points(p, "proposed_points"), index.bounds, 5*geometry._max_shift(index.bounds)):
            raise ValueError("tp17256_unsafe_fit")
    return dict(case_id=UNSCORED.case_id, page=page.context.source_image_hash, synthetic_components=len(rings))


async def replay_all():
    protocol = verify_inputs()
    rows, bounds = [], {}
    with TemporaryDirectory() as temp:
        for i, region in enumerate((*REGIONS, UNSCORED), 1):
            print("Replaying", region.case_id, flush=True)
            page = PdfJsRenderer(region.document, region.source_sha256, region.page_index, list(region.roi),
                                 Path(temp), dimension_evidence=True)
            if region == UNSCORED:
                unscored = unscored_page(page)
                continue
            bounds[region.case_id] = geometry._bounds(region.roi, page.context.source_width, page.context.source_height)
            rows.extend(await replay_region(i, region, page, protocol))
            rows.extend(archive_rows(region, page))
    failures = Counter(row["failure"] for row in rows if "failure" in row)
    if failures != {"json_syntax": 3, "json_structure": 1, "empty_text": 3} or len(rows) != 108+62:
        raise ValueError(f"unexpected_replay_coverage {len(rows)} {failures}")
    return dict(rows=rows, bounds=bounds, unscored=unscored, archive_failures=failures)
