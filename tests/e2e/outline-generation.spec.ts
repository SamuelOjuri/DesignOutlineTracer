import { createHash } from "node:crypto";
import type { Page } from "@playwright/test";
import { test, expect } from "./fixtures";
import { createPenetrationPlanPdf, createRedrawPlanPdf, createReviewTilePdf } from "../fixtures/roofPlan";
import { mockOutlineReviews, original, reviewed } from "../fixtures/outlineReview";
import type { OutlineRequest, OutlineResponse } from "../../src/types/outline";
import type { AvailableReviewTile } from "../../src/types/outlineReview";
import type { PageContext } from "../../src/types/roi";

test("review detail maps real ink on a cropped, rotated second page and preserves source and stroke identity", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/new-build");
  const input = page.locator('input[type="file"]');
  await input.setInputFiles(await createReviewTilePdf());
  await expect(page.getByText("1 / 2", { exact: true })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "\u2192", exact: true }).click();
  await expect(page.getByText("2 / 2", { exact: true })).toBeVisible({ timeout: 30_000 });
  const retained = await input.evaluateHandle((node: HTMLInputElement) => node.files![0]);
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await expect(input).toHaveCount(0);

  const result = await page.evaluate(async file => {
    const sourcePath = "/src/utils/pdfSource.ts", tilesPath = "/src/utils/outlineReviewTiles.ts";
    const { getDocument, readPdfFile, startPdfSourceRender } = await import(sourcePath);
    const { renderOutlineReviewTiles } = await import(tilesPath);
    const { data, documentId } = await readPdfFile(file);
    const loading = getDocument({ data });
    const pdf = await loading.promise;
    const original = startPdfSourceRender(await pdf.getPage(2), documentId, file.name, 1);
    await original.task.promise;
    const source = await original.capture();
    await loading.destroy();
    original.canvas.getContext("2d").fillRect(0, 0, source.source_width, source.source_height);
    const hash = async (blob: Blob) => Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", await blob.arrayBuffer())),
      n => n.toString(16).padStart(2, "0")).join("");
    const first = { tile_id: "first", max_side_px: 513, max_strokes: 4000, max_png_bytes: 1000000,
      source_bounds: { left: 75.125, top: 140.25, right: 180.75, bottom: 220.625 } };
    const overlap = { ...first, tile_id: "overlap", max_side_px: 768,
      source_bounds: { left: 110.5, top: 170.75, right: 151.375, bottom: 279.25 } };
    const render = (pdfFile: File) => renderOutlineReviewTiles(source, pdfFile, [0, 0, 1000, 1000],
      [first, overlap], new AbortController().signal, "outline-review-2");
    const batch = await render(file);
    const repeated = await render(file);
    const wrong = await render(new File(["different"], file.name, { type: file.type }));
    const measured = await Promise.all(batch.evidence.map(async (tile: AvailableReviewTile) => {
      const png: Blob = batch.pngs.get(tile.tile_id);
      const bitmap = await createImageBitmap(png);
      const canvas = document.createElement("canvas");
      canvas.width = bitmap.width;
      canvas.height = bitmap.height;
      const ctx = canvas.getContext("2d")!;
      ctx.drawImage(bitmap, 0, 0);
      bitmap.close();
      const { data } = ctx.getImageData(0, 0, canvas.width, canvas.height);
      let x = 0, y = 0, count = 0;
      for (let i = 0; i < data.length; i += 4) {
        if (data[i] > data[i + 1] + 128) {
          x += (i / 4) % canvas.width + 0.5;
          y += Math.floor(i / 4 / canvas.width) + 0.5;
          count++;
        }
      }
      const inverse = new DOMMatrix([...tile.tile_to_source]);
      const point = inverse.transformPoint({ x: x / count, y: y / count });
      const forward = new DOMMatrix([...tile.source_to_tile]);
      const errors = [[129.5, 200.5], [tile.source_bounds.left, tile.source_bounds.top],
        [tile.source_bounds.right, tile.source_bounds.bottom]].map(([x, y]) => {
        const roundTrip = inverse.transformPoint(forward.transformPoint({ x, y }));
        return Math.hypot(roundTrip.x - x, roundTrip.y - y);
      });
      return { inkError: Math.hypot(point.x - 129.5, point.y - 200.5), errors,
        width: canvas.width, height: canvas.height, png_bytes: png.size, png_sha256: await hash(png) };
    }));
    return { measured, evidence: batch.evidence as AvailableReviewTile[], repeated: repeated.evidence,
      wrong: wrong.evidence, originalHash: source.source_image_hash, afterHash: await hash(source.source_blob),
      dimensions: [source.source_width, source.source_height] };
  }, retained);
  expect(result.dimensions).toEqual([320, 480]);
  expect(result.afterHash).toBe(result.originalHash);
  expect(result.repeated).toEqual(result.evidence);
  expect(result.wrong).toEqual(["first", "overlap"].map(tile_id => ({ status: "unavailable", tile_id, reason: "file_unavailable" })));
  for (const [i, measurement] of result.measured.entries()) {
    const { inkError, errors, ...png } = measurement;
    expect(Math.max(inkError, ...errors)).toBeLessThanOrEqual(0.5);
    expect(result.evidence[i]).toMatchObject({ status: "available", vector_status: "complete", ...png });
    expect(Math.max(png.width, png.height)).toBe([513, 768][i]);
  }
  const [first, overlap] = result.evidence;
  expect(first.labels).toEqual([expect.objectContaining({ start: { x: 119, y: 179.5 }, unit: "mm", value: 250 })]);
  expect(overlap.labels).toEqual(first.labels);
  expect(JSON.stringify(result.evidence)).not.toContain("Private");
  expect(first.strokes).toHaveLength(3);
  expect(overlap.strokes).toEqual(first.strokes.slice(1));
  expect(overlap.strokes[0]).toMatchObject({ start: { x: 29, y: 200.5 }, end: { x: 279, y: 200.5 },
    start_clipped: false, end_clipped: false });
  expect(overlap.strokes[1]).toMatchObject({ start: { x: 129.5, y: 200.5 }, end: { x: 129.5, y: 201.5 } });
});

async function enterOutlineEditor(page: Page, secondPage = false) {
  if (!secondPage) await page.goto("/new-build");
  await page.locator('input[type="file"]').setInputFiles(await createPenetrationPlanPdf());
  await expect(page.getByText("1 / 2", { exact: true })).toBeVisible({ timeout: 30_000 });
  if (secondPage) {
    await page.getByRole("button", { name: "\u2192", exact: true }).click();
    await expect(page.getByText("2 / 2", { exact: true })).toBeVisible({ timeout: 30_000 });
  }
  await page.getByRole("button", { name: "Next", exact: true }).click();
  for (const [left, top, right, bottom] of [[0.08, 0.25, 0.5, 0.85], [0.62, 0.07, 0.88, 0.28]]) {
    await page.getByRole("button", { name: "Manual region", exact: true }).click();
    const bounds = (await page.getByTestId("roi-source-canvas").boundingBox())!;
    await page.mouse.move(bounds.x + bounds.width * left, bounds.y + bounds.height * top);
    await page.mouse.down();
    await page.mouse.move(bounds.x + bounds.width * right, bounds.y + bounds.height * bottom);
    await page.mouse.up();
    await page.getByLabel("Region label", { exact: true }).fill("roof_roi");
    await page.getByRole("button", { name: "Apply correction", exact: true }).click();
  }
  await page.getByRole("button", { name: "Set Outlines", exact: true }).click();
}

test.describe("Automatic outline review", { tag: "@outline-review" }, () => {
  const generate = (page: Page) => page.getByRole("button", { name: "Generate Roof area 1 outline", exact: true });
  const apply = (page: Page) => page.getByRole("button", { name: "Use outline", exact: true });
  const accepted = (page: Page) => page.getByTestId("accepted-outline-overlay").locator("[data-accepted-outline]");
  const selectFirst = (page: Page) => page.getByLabel("Select roof area to outline").selectOption({ index: 0 });

  async function applyNeighbour(page: Page) {
    await page.getByRole("button", { name: "Generate Roof area 2 outline", exact: true }).click();
    await expect(page.getByText("All four sides follow the drawing.")).toBeVisible();
    await expect(page.getByRole("radio", { name: "Reviewed" })).toHaveCount(0);
    await apply(page).click();
    await expect(accepted(page)).toHaveCount(1);
    await expect(generate(page)).toBeVisible();
  }

  async function switchToSecondPage(page: Page) {
    const previous = page.getByRole("button", { name: "Previous", exact: true });
    await previous.click();
    await previous.click();
    await enterOutlineEditor(page, true);
  }

  test("binds a separate confirmed distance to the review and invalidates stale comparisons", async ({ page }) => {
    const api = await mockOutlineReviews(page);
    await enterOutlineEditor(page);
    await selectFirst(page);
    await page.getByRole("button", { name: "Calibrate dimensions (optional)" }).click();
    const canvas = page.getByLabel("Calibration drawing");
    const bounds = (await canvas.boundingBox())!;
    await canvas.click({ position: { x: bounds.width / 3, y: bounds.height / 3 } });
    await canvas.click({ position: { x: bounds.width / 2, y: bounds.height / 3 } });
    await page.getByLabel("Known distance").fill("500");
    await page.getByLabel("Tolerance (mm)").fill("3");
    const confirm = page.getByRole("button", { name: "Use calibration for review" });
    await expect(confirm).toBeDisabled();
    await page.getByLabel(/I confirm this distance/).check();
    await confirm.click();
    await generate(page).click();
    await expect(page.getByRole("radio", { name: "Reviewed" })).toBeVisible();
    expect(api.starts[0].calibration).toMatchObject({ distance: 500, unit: "mm", tolerance_mm: 3,
      roi_id: api.starts[0].outline.roi.id, confirmed_single_scale: true });
    expect(api.starts[0].outline).not.toHaveProperty("calibration");
    await page.getByText("Boundary evidence", { exact: true }).click();
    await expect(page.getByText("Start join drawn · End join drawn")).toBeVisible();
    await expect(page.getByText(/196 px drawn · 4 px inferred/)).toBeVisible();
    await page.getByRole("button", { name: "Clear calibration" }).click();
    await expect(page.getByTestId("outline-proposal-overlay")).toHaveCount(0);
    await expect(accepted(page)).toHaveCount(0);
  });

  test("compares and zooms without editing, discards, replaces only the selected roof and undoes once", async ({ page }, testInfo) => {
    test.setTimeout(120_000);
    const api = await mockOutlineReviews(page);
    await enterOutlineEditor(page);
    await applyNeighbour(page);
    const roofs = accepted(page);
    const neighbour = (await roofs.first().getAttribute("points"))!;
    const first = page.getByRole("radio", { name: "Original", exact: true });
    const second = page.getByRole("radio", { name: "Reviewed", exact: true });
    const overlay = page.getByTestId("outline-proposal-overlay");
    await generate(page).click();
    await expect(second).toBeVisible();
    expect(api.batches.map(batch => batch.step)).toEqual([1, 2]);
    await expect(apply(page)).toBeDisabled();
    await expect(overlay.locator("[data-outline-edge]")).toHaveCount(original.length);
    await expect(page.getByText("Check which face encloses the return.")).toBeVisible();
    await expect(overlay.locator('[data-review-span="defer"]')).toHaveCount(1);
    for (const kind of ["added", "removed"]) await expect(overlay.locator(`[data-scope-difference="${kind}"]`)).toBeVisible();
    const source = page.getByTestId("paint-source-canvas");
    const fit = (await source.boundingBox())!;
    await page.getByRole("button", { name: /Zoom to issue/i }).first().click();
    await expect.poll(async () => (await source.boundingBox())!.width).toBeGreaterThan(fit.width);
    const zoom = await source.boundingBox();
    await second.check();
    await expect(overlay.locator("[data-outline-edge]")).toHaveCount(reviewed.length);
    await expect(overlay.locator('[data-review-span="inferred"]')).toHaveCount(1);
    expect(await source.boundingBox()).toEqual(zoom);
    const preview = testInfo.outputPath("compared-roof.png");
    await page.screenshot({ path: preview });
    await testInfo.attach("compared-roof", { path: preview, contentType: "image/png" });
    await first.check();
    await expect(overlay.locator("[data-outline-edge]")).toHaveCount(original.length);
    expect(await source.boundingBox()).toEqual(zoom);
    await expect(roofs).toHaveCount(1);
    await apply(page).click();
    await expect(roofs).toHaveCount(2);
    await expect(page.getByText(/Applied original proposal/)).toBeVisible();
    const originalPoints = (await roofs.nth(1).getAttribute("points"))!;
    expect(originalPoints.split(" ")).toHaveLength(original.length);

    await generate(page).click();
    await second.check();
    const replacements = page.getByRole("group", { name: "Existing outlines to replace" }).getByRole("checkbox");
    await expect(replacements).toHaveCount(1);
    await expect(replacements).not.toBeChecked();
    await apply(page).click();
    await expect(page.getByText(/overlaps an existing roof/)).toBeVisible();
    await replacements.check();
    await page.getByRole("button", { name: "Discard proposal" }).click();
    await expect(overlay).toHaveCount(0);
    await expect(roofs.nth(1)).toHaveAttribute("points", originalPoints);

    await generate(page).click();
    await second.check();
    await expect(replacements).not.toBeChecked();
    await replacements.check();
    await apply(page).click();
    await expect(overlay).toHaveCount(0);
    await expect(roofs).toHaveCount(2);
    await expect(roofs.first()).toHaveAttribute("points", neighbour);
    await expect(page.getByText(/Applied reviewed proposal/)).toBeVisible();
    expect((await roofs.nth(1).getAttribute("points"))!.split(" ").sort())
      .toEqual(reviewed.map(p => `${p.x},${p.y}`).sort());
    const undo = page.getByRole("button", { name: "Undo generated outline" });
    await undo.click();
    await expect(page.getByText(/Applied original proposal/)).toBeVisible();
    await expect(roofs.nth(1)).toHaveAttribute("points", originalPoints);
    await expect(roofs.first()).toHaveAttribute("points", neighbour);
    await expect(undo).toHaveCount(0);
    expect(api.starts).toHaveLength(4);
  });

  test("stops an in-flight review and preserves the original when a new review has the wrong identity", async ({ page }) => {
    const api = await mockOutlineReviews(page, true);
    await enterOutlineEditor(page);
    await selectFirst(page);
    await generate(page).click();
    await expect.poll(() => api.batches.length).toBe(2);
    const overlay = page.getByTestId("outline-proposal-overlay");
    await expect(overlay.locator("[data-outline-edge]")).toHaveCount(original.length);
    await expect(apply(page)).toBeDisabled();
    await page.getByRole("button", { name: /Stop review/ }).click();
    await expect.poll(() => api.cancellations).toEqual([api.starts[0].request_id]);
    await api.release();
    await expect(page.getByText(/Review stopped/)).toBeVisible();
    await expect(apply(page)).toBeEnabled();
    await page.getByText("Boundary guidance (optional)").click();
    await page.getByLabel("Boundary guidance", { exact: true }).fill("Follow the upper face.");
    await expect(overlay).toHaveCount(0);
    api.invalidIdentity = true;
    await generate(page).click();
    await expect(page.getByText(/Review unavailable/)).toBeVisible();
    await expect(page.getByRole("radio", { name: "Reviewed" })).toHaveCount(0);
    expect(api.batches).toHaveLength(2);
    await apply(page).click();
    await expect(accepted(page)).toHaveCount(1);
    expect((await accepted(page).getAttribute("points"))!.split(" ")).toHaveLength(original.length);
  });

  test("a late decision cannot replace an edited roof or reappear after undo", async ({ page }) => {
    const api = await mockOutlineReviews(page, true);
    await enterOutlineEditor(page);
    await applyNeighbour(page);
    const roof = accepted(page);
    const before = (await roof.getAttribute("points"))!;
    await generate(page).click();
    await expect.poll(() => api.batches.length).toBe(2);
    await page.getByRole("button", { name: "Adjust", exact: true }).click();
    const bounds = (await page.getByTestId("paint-source-canvas").boundingBox())!;
    await page.mouse.move(bounds.x + 390 / 600 * bounds.width, bounds.y + 40 / 400 * bounds.height);
    await page.mouse.down();
    await page.mouse.move(bounds.x + 410 / 600 * bounds.width, bounds.y + 60 / 400 * bounds.height, { steps: 4 });
    await page.mouse.up();
    await expect(roof).not.toHaveAttribute("points", before);
    const edited = (await roof.getAttribute("points"))!;
    await expect.poll(() => api.cancellations).toEqual([api.starts[1].request_id]);
    await api.release();
    await expect(page.getByTestId("outline-proposal-overlay")).toHaveCount(0);
    await expect(roof).toHaveAttribute("points", edited);
    await page.getByRole("button", { name: "Undo", exact: true }).click();
    await expect(roof).toHaveAttribute("points", before);
    await expect(apply(page)).toHaveCount(0);
  });

  test("a late decision from the first page cannot replace the second page's proposal", async ({ page }) => {
    const api = await mockOutlineReviews(page, true);
    await enterOutlineEditor(page);
    await selectFirst(page);
    await generate(page).click();
    await expect.poll(() => api.batches.length).toBe(2);
    await switchToSecondPage(page);
    await expect.poll(() => api.cancellations).toEqual([api.starts[0].request_id]);
    await page.getByRole("button", { name: "Generate Roof area 2 outline", exact: true }).click();
    const reason = page.getByText("All four sides follow the drawing.");
    await expect(reason).toBeVisible();
    expect(api.starts[1].outline.page_id).not.toBe(api.starts[0].outline.page_id);
    await api.release();
    await expect(reason).toBeVisible();
    await expect(page.getByRole("radio", { name: "Reviewed" })).toHaveCount(0);
    await apply(page).click();
    await expect(accepted(page)).toHaveCount(1);
    expect((await accepted(page).getAttribute("points"))!.split(" ")).toHaveLength(4);
  });

  test("changing page while encoding a requested tile cancels the review without sending it", async ({ page }) => {
    const api = await mockOutlineReviews(page);
    await enterOutlineEditor(page);
    await selectFirst(page);
    const encoding = await page.evaluateHandle(() => {
      const gate = { paused: false, release: () => {} };
      const toBlob = HTMLCanvasElement.prototype.toBlob;
      HTMLCanvasElement.prototype.toBlob = function(callback, ...args) {
        if (this.width !== 512) return toBlob.call(this, callback, ...args);
        HTMLCanvasElement.prototype.toBlob = toBlob;
        toBlob.call(this, png => { gate.paused = true; gate.release = () => callback(png); }, ...args);
      };
      return gate;
    });
    await generate(page).click();
    await expect.poll(() => encoding.evaluate(gate => gate.paused)).toBe(true);
    await switchToSecondPage(page);
    await expect.poll(() => api.cancellations).toEqual([api.starts[0].request_id]);
    await encoding.evaluate(gate => gate.release());
    await expect(page.getByTestId("outline-proposal-overlay")).toHaveCount(0);
    await expect(apply(page)).toHaveCount(0);
    await applyNeighbour(page);
    expect(api.starts[1].outline.page_id).not.toBe(api.starts[0].outline.page_id);
    expect(api.batches).toHaveLength(0);
    await expect(accepted(page)).toHaveCount(1);
  });
});

test("generates a reviewable stepped outline, applies without filling its notch, and undoes atomically", async ({ page }, testInfo) => {
  const requests: OutlineRequest[] = [];
  const uploads: Buffer[] = [];
  let context: PageContext | undefined;
  const points = [{ x: 60, y: 320 }, { x: 140, y: 320 }, { x: 140, y: 200 },
    { x: 260, y: 200 }, { x: 260, y: 120 }, { x: 60, y: 120 }];
  const steppedSide = [{ x: 390, y: 40 }, { x: 504, y: 40 }, { x: 504, y: 46 },
    { x: 512, y: 46 }, { x: 511, y: 70 }, { x: 510, y: 100 }, { x: 390, y: 100 }];
  await page.route("http://127.0.0.1:4199/api/roi/v1/**", async route => {
    const request = route.request();
    expect(request.url(), "Disabled outline review must send no requests, including preflights").not.toContain("/outline-reviews");
    const headers = { "access-control-allow-origin": "*", "access-control-allow-headers": "authorization, content-type",
      "access-control-allow-methods": "POST, OPTIONS" };
    if (request.method() === "OPTIONS") return route.fulfill({ status: 204, headers });
    if (request.url().endsWith("/pages")) {
      const body = await new Response(new Uint8Array(request.postDataBuffer()!), {
        headers: { "content-type": request.headers()["content-type"] },
      }).formData();
      context = JSON.parse(String(body.get("context"))) as PageContext;
      const bytes = Buffer.from(await (body.get("image") as File).arrayBuffer());
      expect(createHash("sha256").update(bytes).digest("hex")).toBe(context.source_image_hash);
      uploads.push(bytes);
      return route.fulfill({ headers, json: { page: context, upload_id: "outline-upload", expires_in_seconds: 900 } });
    }
    expect(request.url()).toMatch(/\/outlines$/);
    const payload = request.postDataJSON() as OutlineRequest;
    requests.push(payload);
    const proposalPoints = payload.roi.id === secondRoiId
      ? steppedSide
      : points;
    const response: OutlineResponse = {
      schema_version: "outline-1", page_id: payload.page_id, request_id: payload.request_id,
      source_image_hash: payload.source_image_hash, roi_revision: payload.roi_revision,
      geometry_revision: payload.geometry_revision, roi_id: payload.roi.id, roi_annotation_revision: payload.roi.revision,
      boundary_policy: payload.boundary_policy, status: "needs_review",
      proposals: [{ id: `outline-${requests.length}`, points: proposalPoints, proposed_points: proposalPoints, warnings: [],
        edges: proposalPoints.map((_, index) => ({ index, support: index === 2 ? 0.3 : 1, source: "vector", ambiguous: index === 2 })) }],
      warnings: ["ambiguous_edges"],
      crop: { x: 20, y: 70, width: 300, height: 290, inference_width: 300, inference_height: 290 },
      run: { model: "gemini-4-argon", prompt_version: "roof-outline-v1", algorithm_version: "synthetic-fit",
        settings: {}, duration_ms: 10, cached: false, provider_attempts: 1 },
    };
    if (payload.construction) {
      response.run.algorithm_version = "source-supported-outline-v9";
      response.run.settings.fitting_revision = 11;
      response.warnings = response.proposals[0].warnings = ["dimension_projection_limit"];
      response.proposals[0].checks = [{
        edge: 2, vertex: 3, start: .75, end: 1, code: "dimension_projection_limit",
        category: "continuation", source: "dimension", reason: "The wall stops short of this join.",
        action: "Check the return at the corner.",
      }];
    }
    return route.fulfill({ headers, json: response });
  });
  await enterOutlineEditor(page);
  const regionSelect = page.getByRole("combobox", { name: "Select roof area to outline", exact: true });
  await expect(regionSelect.getByRole("option")).toHaveText(["Roof area 1", "Roof area 2"]);
  const secondRoiId = await regionSelect.inputValue();
  const targetLabel = page.getByTestId("annotation-overlay").locator('[aria-current="true"]');
  await expect(targetLabel).toHaveText("Roof area 2");
  await expect(page.getByRole("button", { name: "Generate Roof area 2 outline", exact: true })).toBeVisible();
  await testInfo.attach("outline-target", { body: await page.screenshot(), contentType: "image/png" });
  await regionSelect.selectOption({ label: "Roof area 1" });
  const firstRoiId = await regionSelect.inputValue();
  await expect(targetLabel).toHaveText("Roof area 1");
  const next = page.getByRole("button", { name: "Next", exact: true });
  await expect(page.getByRole("button", { name: "Straighten", exact: true })).toHaveCount(0);
  await expect(next).toBeDisabled();
  expect(requests).toHaveLength(0);
  await page.getByLabel("Boundary to follow", { exact: true }).selectOption("inner_parapet");
  await page.getByRole("button", { name: "Generate Roof area 1 outline", exact: true }).click();
  const overlay = page.getByTestId("outline-proposal-overlay");
  await expect(overlay).toBeVisible();
  await expect(next).toBeDisabled();
  expect(requests).toHaveLength(1);
  expect(requests[0].roi.id).toBe(firstRoiId);
  expect(requests[0].vector_segments.length).toBeGreaterThan(0);
  expect(requests[0].source_image_hash).toBe(context!.source_image_hash);
  if (process.env.VITE_OUTLINE_V9_ENABLED !== undefined) {
    expect(Boolean(requests[0].construction)).toBe(process.env.VITE_OUTLINE_V9_ENABLED === "true");
  }
  if (requests[0].construction) {
    const mark = overlay.locator('[data-check-edge="2"]');
    await expect(mark.locator("line[stroke-dasharray]")).toHaveAttribute("x1", "230");
    await expect(mark.locator("line[stroke-dasharray]")).toHaveAttribute("x2", "260");
    await expect(mark.locator("[data-check-vertex]")).toHaveAttribute("cy", "200");
    await expect(overlay.locator("[data-outline-edge][stroke-dasharray]")).toHaveCount(0);
    const before = (await overlay.boundingBox())!.width;
    await page.getByRole("button", { name: /Zoom to Corner 4/ }).click();
    await expect.poll(async () => (await overlay.boundingBox())!.width).toBeGreaterThan(before);
    await expect(mark.locator("[data-check-vertex]")).toBeInViewport();
    expect(requests).toHaveLength(1);
    await page.getByRole("button", { name: "Fit to screen", exact: true }).click();
  } else {
    await expect(overlay.locator('[data-uncertain="true"]')).toHaveCount(1);
  }
  await page.getByRole("button", { name: "Zoom in", exact: true }).click();
  const sourceBounds = (await page.getByTestId("paint-source-canvas").boundingBox())!;
  const overlayBounds = (await overlay.boundingBox())!;
  for (const key of ["x", "y", "width", "height"] as const) expect(Math.abs(sourceBounds[key] - overlayBounds[key])).toBeLessThan(1);
  await testInfo.attach("outline-proposal", { body: await page.screenshot(), contentType: "image/png" });
  await page.getByRole("button", { name: "Use outline", exact: true }).click();
  await expect(overlay).toHaveCount(0);
  await expect(next).toBeEnabled();
  // The next roof area that still needs an outline is selected automatically.
  await expect(regionSelect).toHaveValue(secondRoiId);
  await expect(targetLabel).toHaveText("Roof area 2");
  await expect(regionSelect.getByRole("option")).toHaveText(["Roof area 1 (outlined)", "Roof area 2"]);
  await expect(page.getByTestId("outline-progress")).toHaveText("1 of 2 roof areas outlined. Still to outline: Roof area 2.");
  await expect(page.getByRole("button", { name: "Adjust", exact: true })).toBeEnabled();
  const accepted = page.getByTestId("accepted-outline-overlay");
  await expect(accepted).toBeVisible();
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(0);
  const selection = await accepted.evaluate(async (element: SVGSVGElement) => {
    // Sample the browser-rendered SVG: the notch and subsequently cut holes must stay transparent.
    const copy = element.cloneNode(true) as SVGSVGElement;
    copy.setAttribute("width", String(element.viewBox.baseVal.width));
    copy.setAttribute("height", String(element.viewBox.baseVal.height));
    const url = URL.createObjectURL(new Blob([new XMLSerializer().serializeToString(copy)], { type: "image/svg+xml" }));
    try {
      const image = new Image(); image.src = url; await image.decode();
      const canvas = document.createElement("canvas"); canvas.width = image.width; canvas.height = image.height;
      const context = canvas.getContext("2d")!; context.drawImage(image, 0, 0);
      const inside = Array.from(context.getImageData(80, 250, 1, 1).data);
      return { inside, notch: context.getImageData(200, 270, 1, 1).data[3] };
    } finally { URL.revokeObjectURL(url); }
  });
  expect(selection.inside[2]).toBeGreaterThan(selection.inside[0] + 100);
  expect(selection.inside[3]).toBeGreaterThanOrEqual(14);
  expect(selection.inside[3]).toBeLessThanOrEqual(16);
  expect(selection.notch).toBe(0);
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("stroke", "#2563eb");
  const acceptedPoints = await accepted.locator("[data-accepted-outline]").getAttribute("points");
  await page.getByRole("button", { name: "Zoom in", exact: true }).click();
  const zoomedSource = (await page.getByTestId("paint-source-canvas").boundingBox())!;
  const zoomedOverlay = (await accepted.boundingBox())!;
  for (const key of ["x", "y", "width", "height"] as const) expect(Math.abs(zoomedSource[key] - zoomedOverlay[key])).toBeLessThan(1);
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("points", acceptedPoints!);
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("stroke-width", "2");
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("vector-effect", "non-scaling-stroke");
  await testInfo.attach("accepted-outline", { body: await page.screenshot(), contentType: "image/png" });
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(points.length);
  const adjust = page.getByRole("button", { name: "Adjust", exact: true });
  const adjustTools = page.getByRole("group", { name: "Adjust tools", exact: true });
  const straighten = adjustTools.getByRole("button", { name: "Straighten", exact: true });
  await expect(adjustTools.getByRole("button", { name: "Snap to line", exact: true })).toBeVisible();
  await testInfo.attach("accepted-outline-adjust", { body: await page.screenshot(), contentType: "image/png" });
  await straighten.click();
  await expect(adjust).toHaveAttribute("aria-pressed", "true");
  await expect(straighten).toHaveAttribute("aria-pressed", "true");
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(0);
  await testInfo.attach("adjust-straighten", { body: await page.screenshot(), contentType: "image/png" });
  await straighten.click();
  await expect(straighten).toHaveAttribute("aria-pressed", "false");
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(points.length);
  await straighten.click();
  await page.keyboard.press("Escape");
  await expect(straighten).toHaveAttribute("aria-pressed", "false");
  await expect(adjust).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Select", exact: true }).click();
  await expect(adjustTools).toHaveCount(0);
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(0);
  await page.getByRole("button", { name: "Undo generated outline", exact: true }).click();
  await expect(accepted).toHaveCount(0);
  await expect(next).toBeDisabled();
  await expect(regionSelect).toHaveValue(firstRoiId);
  await page.getByRole("button", { name: "Generate Roof area 1 outline", exact: true }).click();
  await expect(overlay).toBeVisible();
  expect(uploads).toHaveLength(1);
  expect(requests[1].source_image_hash).toBe(context!.source_image_hash);
  await page.getByLabel("Boundary to follow", { exact: true }).selectOption("roof_deck");
  await expect(overlay).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Use outline", exact: true })).toHaveCount(0);
  await regionSelect.selectOption({ label: "Roof area 2" });
  await expect(targetLabel).toHaveText("Roof area 2");
  await page.getByRole("button", { name: "Generate Roof area 2 outline", exact: true }).click();
  await expect(overlay).toBeVisible();
  expect(requests).toHaveLength(3);
  expect(requests[2].roi.id).toBe(secondRoiId);
  await page.getByRole("button", { name: "Use outline", exact: true }).click();
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  await page.getByRole("button", { name: "Snap to line", exact: true }).click();
  const fitSurface = page.getByTestId("side-fit-overlay");
  const clickFit = async (x: number, y: number) => {
    const box = (await fitSurface.boundingBox())!;
    await page.mouse.click(box.x + x / 600 * box.width, box.y + y / 400 * box.height);
  };
  await clickFit(504, 40);
  await clickFit(510, 100);
  await clickFit(510, 75);
  await expect(page.getByTestId("side-fit-target")).toHaveAttribute("data-source", "vector");
  await expect(page.getByTestId("side-fit-preview")).toHaveAttribute("points", "390,40 510,40 510,100 390,100");
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(7);
  await straighten.click();
  await expect(fitSurface).toHaveCount(0);
  await expect(adjust).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("button", { name: "Snap to line", exact: true }).click();
  await expect(straighten).toHaveAttribute("aria-pressed", "false");
  await clickFit(504, 40);
  await clickFit(510, 100);
  await clickFit(510, 75);
  await expect(page.getByTestId("side-fit-preview")).toHaveAttribute("points", "390,40 510,40 510,100 390,100");
  await testInfo.attach("fit-side-preview", { body: await page.screenshot(), contentType: "image/png" });
  await page.getByRole("button", { name: "Apply fit", exact: true }).click();
  // Snap to line stays on for the next side; only the finished selection is cleared.
  await expect(page.getByTestId("side-fit-section")).toHaveCount(0);
  await expect(fitSurface).toBeVisible();
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("points", "390,40 510,40 510,100 390,100");
  await expect(accepted.locator("[data-outline-vertex]")).toHaveCount(4);
  await testInfo.attach("fit-side-applied", { body: await page.screenshot(), contentType: "image/png" });
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("points", steppedSide.map(p => `${p.x},${p.y}`).join(" "));
  // Drag the stepped side onto the drawn edge: the preview follows the pointer and release applies it.
  const fitPoint = async (x: number, y: number): Promise<[number, number]> => {
    const box = (await fitSurface.boundingBox())!;
    return [box.x + x / 600 * box.width, box.y + y / 400 * box.height];
  };
  await page.mouse.move(...await fitPoint(511.5, 58));
  await expect(page.getByTestId("side-fit-grab")).toHaveAttribute("points", "512,46 511,70 510,100");
  await page.mouse.down();
  await page.mouse.move(...await fitPoint(530, 75), { steps: 4 });
  await expect(page.getByTestId("side-fit-target")).toHaveCount(0);
  await page.mouse.move(...await fitPoint(510, 75), { steps: 4 });
  await expect(page.getByTestId("side-fit-target")).toHaveAttribute("data-source", "vector");
  const draggedSide = "390,40 504,40 504,46 510,46 510,100 390,100";
  await expect(page.getByTestId("side-fit-preview")).toHaveAttribute("points", draggedSide);
  await testInfo.attach("fit-side-drag-preview", { body: await page.screenshot(), contentType: "image/png" });
  await page.mouse.up();
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("points", draggedSide);
  await expect(page.getByTestId("side-fit-section")).toHaveCount(0);
  await expect(fitSurface).toBeVisible();
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(accepted.locator("[data-accepted-outline]")).toHaveAttribute("points", steppedSide.map(p => `${p.x},${p.y}`).join(" "));
  await clickFit(504, 40);
  await page.keyboard.press("Escape");
  await expect(fitSurface).toHaveCount(0);
  expect(requests).toHaveLength(3); // Fitting uses the uploaded drawing locally, without another model request.
});

type RedrawPlan = Awaited<ReturnType<typeof createRedrawPlanPdf>>;

/** Serve the fixture's outline for every request; `hold` can keep one request open until the test releases it. */
async function routeRedrawOutline(page: Page, plan: RedrawPlan, requests: OutlineRequest[],
  hold: (index: number) => Promise<void> | undefined = () => undefined) {
  await page.route("http://127.0.0.1:4199/api/roi/v1/**", async route => {
    const request = route.request();
    const headers = { "access-control-allow-origin": "*", "access-control-allow-headers": "authorization, content-type",
      "access-control-allow-methods": "POST, OPTIONS" };
    if (request.method() === "OPTIONS") return route.fulfill({ status: 204, headers });
    if (request.url().endsWith("/pages")) {
      const form = await new Response(new Uint8Array(request.postDataBuffer()!), {
        headers: { "content-type": request.headers()["content-type"] },
      }).formData();
      return route.fulfill({ headers, json: { page: JSON.parse(String(form.get("context"))), upload_id: "redraw-upload", expires_in_seconds: 900 } });
    }
    expect(request.url()).toMatch(/\/outlines$/);
    const payload = request.postDataJSON() as OutlineRequest;
    requests.push(payload);
    const held = hold(requests.length - 1);
    if (held) {
      await held;
      // The browser has normally cancelled this request already.
      return route.abort().catch(() => undefined);
    }
    const response: OutlineResponse = {
      schema_version: "outline-1", page_id: payload.page_id, request_id: payload.request_id,
      source_image_hash: payload.source_image_hash, roi_revision: payload.roi_revision,
      geometry_revision: payload.geometry_revision, roi_id: payload.roi.id, roi_annotation_revision: payload.roi.revision,
      boundary_policy: payload.boundary_policy, status: "needs_review",
      proposals: [{ id: "missing-return", points: plan.original, proposed_points: plan.original, warnings: [],
        edges: plan.original.map((_, index) => ({ index, support: 1, source: "vector", ambiguous: false })) }],
      warnings: [], crop: { x: 0, y: 0, width: 600, height: 400, inference_width: 600, inference_height: 400 },
      run: { model: "synthetic", prompt_version: "roof-outline-v1", algorithm_version: "redraw-fixture",
        settings: {}, duration_ms: 1, cached: false, provider_attempts: 1 },
    };
    return route.fulfill({ headers, json: response });
  });
}

/** Upload the fixture, accept one manual roof area and apply its generated outline. */
async function applyGeneratedRedrawOutline(page: Page, plan: RedrawPlan) {
  await page.goto("/new-build");
  await page.locator('input[type="file"]').setInputFiles(plan.file);
  await expect(page.getByRole("button", { name: "Next", exact: true })).toBeEnabled({ timeout: 30_000 });
  await page.getByRole("button", { name: "Next", exact: true }).click();
  await page.getByRole("button", { name: "Manual region", exact: true }).click();
  const bounds = (await page.getByTestId("roi-source-canvas").boundingBox())!;
  await page.mouse.move(bounds.x + bounds.width * 0.05, bounds.y + bounds.height * 0.05);
  await page.mouse.down();
  await page.mouse.move(bounds.x + bounds.width * 0.95, bounds.y + bounds.height * 0.95);
  await page.mouse.up();
  await page.getByLabel("Region label", { exact: true }).fill("roof_roi");
  await page.getByRole("button", { name: "Apply correction", exact: true }).click();
  await page.getByRole("button", { name: "Set Outlines", exact: true }).click();
  await page.getByRole("button", { name: "Generate Roof area 1 outline", exact: true }).click();
  await page.getByRole("button", { name: "Use outline", exact: true }).click();
}

test("inserts an Adjust edge vertex and snaps it to a native PDF corner with one Undo after zoom and scroll", async ({ page }, testInfo) => {
  const plan = await createRedrawPlanPdf();
  const requests: OutlineRequest[] = [];
  await routeRedrawOutline(page, plan, requests);
  await applyGeneratedRedrawOutline(page, plan);
  const endpoint = requests[0].vector_segments.flatMap(segment => [segment.start, segment.end])
    .find(point => Math.hypot(point.x - plan.corner.x, point.y - plan.corner.y) < 0.0001)!;
  expect(endpoint).toBeDefined();
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  const zoom = page.getByRole("button", { name: "Zoom in", exact: true });
  for (let count = 0; count < 10 && await zoom.isEnabled(); count++) await zoom.click();
  const source = page.getByTestId("paint-source-canvas");
  const scrolled = await source.evaluate(element => {
    const container = element.parentElement!.parentElement!;
    container.scrollLeft = container.scrollWidth;
    container.scrollTop = container.scrollHeight;
    return { x: container.scrollLeft, y: container.scrollTop };
  });
  expect(scrolled.x).toBeGreaterThan(0);
  expect(scrolled.y).toBeGreaterThan(0);
  const screenPoint = async ({ x, y }: { x: number; y: number }) => {
    const box = (await source.boundingBox())!;
    return { x: box.x + x / 600 * box.width, y: box.y + y / 400 * box.height };
  };
  const accepted = page.getByTestId("accepted-outline-overlay").locator("[data-accepted-outline]");
  const before = (await accepted.getAttribute("points"))!;
  const undo = page.getByRole("button", { name: "Undo", exact: true });
  const midpoint = { x: (plan.original[1].x + plan.original[2].x) / 2,
    y: (plan.original[1].y + plan.original[2].y) / 2 };
  const hover = await screenPoint(midpoint);
  await page.mouse.move(hover.x, hover.y);
  const insert = page.getByRole("button", { name: "Add vertex on this edge", exact: true });
  await expect(insert).toBeVisible();
  await expect(page.getByTestId("outline-insert-vertex")).toBeVisible();
  await page.screenshot({ path: testInfo.outputPath("outline-insert-handle.png") });
  await insert.click();
  const inserted = (await accepted.getAttribute("points"))!.split(" ").map(pair => pair.split(",").map(Number));
  expect(inserted).toHaveLength(plan.original.length + 1);
  expect(inserted.some(([x, y]) => Math.hypot(x - midpoint.x, y - midpoint.y) < 1e-9)).toBe(true);
  await expect(undo).toBeEnabled();
  const start = await screenPoint(midpoint);
  await page.mouse.move(start.x, start.y);
  await page.mouse.down();
  const target = await screenPoint(endpoint);
  await page.mouse.move(target.x + 2, target.y - 1, { steps: 5 });
  const snap = page.getByTestId("adjust-pdf-snap");
  await expect(snap).toHaveAttribute("data-snap", "endpoint");
  await expect(snap).toHaveAttribute("cx", String(endpoint.x));
  await expect(snap).toHaveAttribute("cy", String(endpoint.y));
  const previewPath = testInfo.outputPath("inserted-outline-vertex-pdf-placement.png");
  await page.screenshot({ path: previewPath });
  await testInfo.attach("inserted-outline-vertex-pdf-placement", { path: previewPath, contentType: "image/png" });
  await page.mouse.up();
  const placed = (await accepted.getAttribute("points"))!.split(" ").map(pair => pair.split(",").map(Number));
  expect(placed).toHaveLength(plan.original.length + 1);
  expect(placed).toContainEqual([endpoint.x, endpoint.y]);
  await undo.click();
  await expect(accepted).toHaveAttribute("points", before);
  await expect(undo).toBeDisabled();
  expect(requests).toHaveLength(1); // Insertion, placement and Undo use the existing drawing and native vectors.
});

test("selects and deletes an Adjust vertex with Delete or Backspace at zoom and scroll, with safe focus and Undo", async ({ page }, testInfo) => {
  const plan = await createRedrawPlanPdf();
  const requests: OutlineRequest[] = [];
  await routeRedrawOutline(page, plan, requests);
  await applyGeneratedRedrawOutline(page, plan);
  const adjust = page.getByRole("button", { name: "Adjust", exact: true });
  await adjust.click();
  const zoom = page.getByRole("button", { name: "Zoom in", exact: true });
  for (let count = 0; count < 10 && await zoom.isEnabled(); count++) await zoom.click();
  const source = page.getByTestId("paint-source-canvas");
  const scroll = await source.evaluate(element => {
    const container = element.parentElement!.parentElement!;
    container.scrollLeft = container.scrollWidth;
    container.scrollTop = container.scrollHeight;
    return { x: container.scrollLeft, y: container.scrollTop };
  });
  expect(scroll.x).toBeGreaterThan(0);
  expect(scroll.y).toBeGreaterThan(0);
  const canvas = page.getByTestId("paint-interaction-canvas");
  const overlay = page.getByTestId("accepted-outline-overlay");
  const accepted = overlay.locator("[data-accepted-outline]");
  const selected = overlay.locator("[data-outline-vertex][data-selected=true]");
  const before = (await accepted.getAttribute("points"))!;
  const savedPoints = before.split(" ").map(pair => pair.split(",").map(Number));
  const clickedPoint = plan.original[2];
  // Applying a proposal may rotate the ring's starting vertex; target the saved drawing order.
  const clickedIndex = savedPoints.findIndex(([x, y]) => Math.hypot(x - clickedPoint.x, y - clickedPoint.y) < 1e-7);
  expect(clickedIndex).toBeGreaterThanOrEqual(0);
  const undo = page.getByRole("button", { name: "Undo", exact: true });
  const clickCorner = async () => {
    const bounds = (await source.boundingBox())!;
    await page.mouse.click(bounds.x + clickedPoint.x / 600 * bounds.width, bounds.y + clickedPoint.y / 400 * bounds.height);
    await expect(canvas).toBeFocused();
    await expect(selected).toHaveAttribute("data-outline-vertex", `0-${clickedIndex}`);
    await expect(selected).toHaveAttribute("stroke", "#B000B5");
    await expect(selected).toHaveAttribute("fill", "none");
    await expect(accepted).toHaveAttribute("points", before);
    await expect(undo).toBeDisabled();
  };
  const withoutCorner = savedPoints.filter((_, index) => index !== clickedIndex).map(([x, y]) => `${x},${y}`).join(" ");
  for (const key of ["Delete", "Backspace"]) {
    await clickCorner();
    if (key === "Delete") await testInfo.attach("selected-adjust-vertex", { body: await page.screenshot(), contentType: "image/png" });
    // Send keys to the actual focus target so this catches a broken click-to-focus path.
    await page.keyboard.press(key);
    await expect(accepted).toHaveAttribute("points", withoutCorner);
    await expect(selected).toHaveCount(0);
    await expect(undo).toBeEnabled();
    await undo.click();
    await expect(accepted).toHaveAttribute("points", before);
    await expect(undo).toBeDisabled();
  }

  await clickCorner();
  await page.keyboard.press("Escape");
  await expect(selected).toHaveCount(0);
  await page.keyboard.press("Delete");
  await expect(accepted).toHaveAttribute("points", before);
  await expect(undo).toBeDisabled();

  await clickCorner();
  await page.getByRole("combobox", { name: "Select roof area to outline", exact: true }).focus();
  await expect(selected).toHaveCount(0);
  await page.keyboard.press("Backspace");
  await expect(accepted).toHaveAttribute("points", before);
  await expect(undo).toBeDisabled();

  for (const tool of ["Straighten", "Snap to line", "Redraw"]) {
    await adjust.click();
    await clickCorner();
    await page.getByRole("button", { name: tool, exact: true }).click();
    await expect(selected).toHaveCount(0);
    await page.keyboard.press("Delete");
    await expect(accepted).toHaveAttribute("points", before);
    await expect(undo).toBeDisabled();
  }
  expect(requests).toHaveLength(1);
});

test("snaps an Adjust vertex to a native PDF endpoint after zoom and scroll, with Alt bypass and one Undo", async ({ page }, testInfo) => {
  const plan = await createRedrawPlanPdf();
  const requests: OutlineRequest[] = [];
  await routeRedrawOutline(page, plan, requests);
  await applyGeneratedRedrawOutline(page, plan);
  expect(requests).toHaveLength(1);
  const endpoint = requests[0].vector_segments.flatMap(segment => [segment.start, segment.end])
    .find(point => Math.hypot(point.x - plan.corner.x, point.y - plan.corner.y) < 0.0001)!;
  expect(endpoint).toBeDefined();
  expect(endpoint.x).not.toBe(Math.round(endpoint.x));
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  const zoom = page.getByRole("button", { name: "Zoom in", exact: true });
  for (let count = 0; count < 10 && await zoom.isEnabled(); count++) await zoom.click();
  const source = page.getByTestId("paint-source-canvas");
  const scroll = await source.evaluate(element => {
    const container = element.parentElement!.parentElement!;
    container.scrollLeft = container.scrollWidth;
    container.scrollTop = container.scrollHeight;
    return { x: container.scrollLeft, y: container.scrollTop };
  });
  expect(scroll.x).toBeGreaterThan(0);
  expect(scroll.y).toBeGreaterThan(0);
  const screenPoint = async ({ x, y }: { x: number; y: number }) => {
    const box = (await source.boundingBox())!;
    return { x: box.x + x / 600 * box.width, y: box.y + y / 400 * box.height };
  };
  const accepted = page.getByTestId("accepted-outline-overlay").locator("[data-accepted-outline]");
  const before = (await accepted.getAttribute("points"))!;
  const undo = page.getByRole("button", { name: "Undo", exact: true });
  const grab = await screenPoint(plan.original[2]);
  await page.mouse.click(grab.x + 2, grab.y - 1);
  await expect(accepted).toHaveAttribute("points", before);
  await expect(undo).toBeDisabled();
  await expect(page.getByTestId("adjust-pdf-snap")).toHaveCount(0);

  // Grab slightly off-centre, then release near (rather than precisely on) the drawn corner.
  await page.mouse.move(grab.x + 2, grab.y - 1);
  await page.mouse.down();
  const target = await screenPoint(endpoint);
  await page.mouse.move(target.x + 3, target.y - 2, { steps: 5 });
  const snap = page.getByTestId("adjust-pdf-snap");
  await expect(snap).toHaveAttribute("data-snap", "endpoint");
  await expect(snap).toHaveAttribute("cx", String(endpoint.x));
  await expect(snap).toHaveAttribute("cy", String(endpoint.y));
  await expect(page.getByTestId("adjust-pdf-vector")).toHaveCount(2);
  await expect(undo).toBeDisabled();
  const previewPath = testInfo.outputPath("adjust-native-pdf-endpoint-preview.png");
  await page.screenshot({ path: previewPath });
  await testInfo.attach("adjust-native-pdf-endpoint-preview", { path: previewPath, contentType: "image/png" });
  await page.mouse.up();
  await expect(snap).toHaveCount(0);
  await expect(undo).toBeEnabled();
  const snapped = (await accepted.getAttribute("points"))!.split(" ").map(pair => pair.split(",").map(Number));
  expect(snapped).toContainEqual([endpoint.x, endpoint.y]);
  await undo.click();
  await expect(accepted).toHaveAttribute("points", before);
  await expect(undo).toBeDisabled();

  const freeGrab = await screenPoint(plan.original[2]);
  await page.mouse.move(freeGrab.x, freeGrab.y);
  await page.mouse.down();
  await page.keyboard.down("Alt");
  const free = await screenPoint(endpoint);
  await page.mouse.move(free.x + 3, free.y - 2, { steps: 5 });
  await expect(snap).toHaveCount(0);
  await page.mouse.up();
  await page.keyboard.up("Alt");
  await expect(undo).toBeEnabled();
  const unsnapped = (await accepted.getAttribute("points"))!.split(" ").map(pair => pair.split(",").map(Number));
  expect(unsnapped).not.toContainEqual([endpoint.x, endpoint.y]);
  await undo.click();
  await expect(accepted).toHaveAttribute("points", before);
  expect(requests).toHaveLength(1); // Snapping and Undo use native PDF vectors without another service call.
});

for (const existingEndVertex of [false, true]) {
test(existingEndVertex
  ? "finishes a redraw at an existing outline vertex with one button and restores it with one undo"
  : "finishes a missing rotated return at an outline edge with one button and restores it with one undo", async ({ page }, testInfo) => {
  const plan = await createRedrawPlanPdf(existingEndVertex);
  const requests: OutlineRequest[] = [];
  await routeRedrawOutline(page, plan, requests);
  await applyGeneratedRedrawOutline(page, plan);
  expect(requests).toHaveLength(1);
  expect(requests[0].vector_segments.length).toBeGreaterThanOrEqual(6);
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  await page.getByRole("button", { name: "Zoom in", exact: true }).click();
  await page.getByRole("button", { name: "Redraw", exact: true }).click();
  const surface = page.getByTestId("polyline-redraw-overlay");
  const accepted = page.getByTestId("accepted-outline-overlay").locator("[data-accepted-outline]");
  const before = await accepted.getAttribute("points");
  const screenPoint = async ({ x, y }: { x: number; y: number }) => {
    const box = (await surface.boundingBox())!;
    return { x: box.x + x / 600 * box.width, y: box.y + y / 400 * box.height };
  };
  const start = await screenPoint(plan.start);
  await page.mouse.click(start.x, start.y);
  const finish = page.getByRole("button", { name: "Finish redraw", exact: true });
  await expect(finish).toBeDisabled();
  await expect(page.getByRole("button", { name: "Finish on outline", exact: true })).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Apply redraw", exact: true })).toHaveCount(0);
  const corner = await screenPoint(plan.corner);
  await page.mouse.move(corner.x + 1, corner.y - 1);
  await expect(page.getByTestId("polyline-redraw-cursor")).toHaveAttribute("data-snap", "endpoint");
  await page.mouse.click(corner.x + 1, corner.y - 1);
  const end = await screenPoint(plan.end);
  await page.mouse.move(end.x, end.y);
  await expect(page.getByTestId("polyline-redraw-cursor")).toHaveAttribute("data-snap", "finish");
  await expect(finish).toBeDisabled(); // Hovering cannot select a finishing point or apply the redraw.
  await page.mouse.click(end.x, end.y);
  await expect(finish).toBeEnabled();
  const preview = page.getByTestId("polyline-redraw-preview");
  await expect(preview).toBeVisible();
  await expect(page.getByTestId("polyline-redraw-section")).toBeVisible();
  const previewPoints = await preview.getAttribute("points");
  await finish.hover();
  await expect(preview).toHaveAttribute("points", previewPoints!);
  await expect(accepted).toHaveAttribute("points", before!);
  await expect(page.getByRole("button", { name: "Undo", exact: true })).toBeDisabled();
  await testInfo.attach("rotated-return-redraw-preview", { body: await page.screenshot(), contentType: "image/png" });
  await finish.click();
  await expect(accepted).not.toHaveAttribute("points", before!);
  const actual = (await accepted.getAttribute("points"))!.split(" ").map(pair => pair.split(",").map(Number));
  expect(actual).toHaveLength(plan.corrected.length);
  if (existingEndVertex) expect(actual).toContainEqual([plan.original[3].x, plan.original[3].y]);
  for (const point of plan.corrected) {
    expect(actual.some(([x, y]) => Math.hypot(x - point.x, y - point.y) < 0.0001)).toBe(true);
  }
  await testInfo.attach("rotated-return-redraw-applied", { body: await page.screenshot(), contentType: "image/png" });
  await page.getByRole("button", { name: "Undo", exact: true }).click();
  await expect(accepted).toHaveAttribute("points", before!);
  await expect(page.getByRole("button", { name: "Undo", exact: true })).toBeDisabled();
  await expect(page.getByRole("button", { name: "Generate Roof area 1 outline", exact: true })).toBeVisible();
  expect(requests).toHaveLength(1); // Redrawing and undo never call a model or backend.
});
}

test("holds Finish redraw while outline generation runs, then applies it after the generation is cancelled", async ({ page }) => {
  const plan = await createRedrawPlanPdf(true);
  const requests: OutlineRequest[] = [];
  let release = () => {};
  const held = new Promise<void>(resolve => { release = resolve; });
  await routeRedrawOutline(page, plan, requests, index => index === 1 ? held : undefined);
  await applyGeneratedRedrawOutline(page, plan);
  await page.getByRole("button", { name: "Generate Roof area 1 outline", exact: true }).click();
  await expect(page.getByRole("button", { name: "Generating outline...", exact: true })).toBeDisabled();
  await page.getByRole("button", { name: "Adjust", exact: true }).click();
  await page.getByRole("button", { name: "Zoom in", exact: true }).click();
  await page.getByRole("button", { name: "Redraw", exact: true }).click();
  const surface = page.getByTestId("polyline-redraw-overlay");
  const accepted = page.getByTestId("accepted-outline-overlay").locator("[data-accepted-outline]");
  const before = await accepted.getAttribute("points");
  const screenPoint = async ({ x, y }: { x: number; y: number }) => {
    const box = (await surface.boundingBox())!;
    return { x: box.x + x / 600 * box.width, y: box.y + y / 400 * box.height };
  };
  // Redraw controls appear after the first click and move the canvas, so map each point just before using it.
  const start = await screenPoint(plan.start);
  await page.mouse.click(start.x, start.y);
  const corner = await screenPoint(plan.corner);
  await page.mouse.move(corner.x + 1, corner.y - 1);
  await expect(page.getByTestId("polyline-redraw-cursor")).toHaveAttribute("data-snap", "endpoint");
  await page.mouse.click(corner.x + 1, corner.y - 1);
  const end = await screenPoint(plan.end);
  await page.mouse.move(end.x + 1, end.y - 1);
  await expect(page.getByTestId("polyline-redraw-cursor")).toHaveAttribute("data-snap", "finish");
  await page.mouse.click(end.x + 1, end.y - 1);
  const finish = page.getByRole("button", { name: "Finish redraw", exact: true });
  await expect(finish).toBeDisabled();
  await expect(page.getByTestId("polyline-redraw-preview")).toBeVisible();
  await expect(page.getByText("Finish or cancel outline generation before applying this redraw.")).toBeVisible();
  await expect(accepted).toHaveAttribute("points", before!);
  await expect(page.getByRole("button", { name: "Undo", exact: true })).toBeDisabled();

  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  await expect(page.getByText("Generation cancelled. Your drawing is unchanged.")).toBeVisible();
  await expect(finish).toBeEnabled();
  await finish.click();
  await expect(accepted).not.toHaveAttribute("points", before!);
  const actual = (await accepted.getAttribute("points"))!.split(" ").map(pair => pair.split(",").map(Number));
  for (const point of plan.corrected) {
    expect(actual.some(([x, y]) => Math.hypot(x - point.x, y - point.y) < 0.0001)).toBe(true);
  }
  release();
  expect(requests).toHaveLength(2);
});
