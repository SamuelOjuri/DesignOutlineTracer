import { webcrypto } from "node:crypto";
import { afterEach, describe, expect, it, vi } from "vitest";
import valid from "../../../tests/fixtures/outline-review-valid.json";
import { createRoiClient } from "./client";
import { outlineReviewContinueSchema, outlineReviewStartSchema } from "./outlineReviewContracts";

const baseUrl = "http://127.0.0.1:8091";
const endpoint = baseUrl + "/api/roi/v1/pages/page-1/outline-reviews";
const start = outlineReviewStartSchema.parse(valid.start);
const metadata = outlineReviewContinueSchema.parse(valid.available);
const png = new Blob([new Uint8Array(valid.available.evidence[0].png_bytes)], { type: "image/png" });
const pngs = new Map([["tile-1", png]]);

function setup(roi = true, review = true) {
  vi.stubGlobal("crypto", webcrypto);
  vi.stubEnv("VITE_OUTLINE_REVIEW_ENABLED", String(review));
  const fetcher = vi.fn<typeof fetch>();
  return { fetcher, client: createRoiClient({ enabled: roi, baseUrl, fetch: fetcher }) };
}

afterEach(() => {
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("outline review transport", () => {
  it("uses one ROI session for the original input, separate PNG parts and cancellation", async () => {
    const { client, fetcher } = setup();
    fetcher.mockResolvedValueOnce(Response.json(valid.needs_evidence))
      .mockResolvedValueOnce(Response.json(valid.revised))
      .mockResolvedValueOnce(new Response(null, { status: 204 }));
    await expect(client.startOutlineReview(start)).resolves.toEqual(valid.needs_evidence);
    await expect(client.continueOutlineReview({ metadata, pngs })).resolves.toEqual(valid.revised);
    await client.cancelOutlineReview("page-1", "review-1");
    expect(fetcher.mock.calls.map(([url, init]) => [url, init.method])).toEqual([
      [endpoint, "POST"], [endpoint + "/review-1/continue", "POST"], [endpoint + "/review-1", "DELETE"],
    ]);
    const [first, second, last] = fetcher.mock.calls.map(([, init]) => init);
    expect(JSON.parse(first.body as string)).toEqual(start);
    expect(first.headers).toHaveProperty("Content-Type", "application/json");
    expect(second.headers).not.toHaveProperty("Content-Type");
    expect(last.body).toBeUndefined();
    const token = new Headers(first.headers).get("Authorization");
    expect(token).toMatch(/^Bearer [a-f0-9]{64}$/);
    for (const init of [second, last]) expect(new Headers(init.headers).get("Authorization")).toBe(token);
    const form = second.body as FormData;
    expect(JSON.parse(form.get("metadata") as string)).toEqual(metadata);
    expect(form.get("tile-1")).toMatchObject({ type: "image/png", size: png.size });
  });

  it("sends a metadata-only multipart form when the requested PDF is unavailable", async () => {
    const { client, fetcher } = setup();
    fetcher.mockResolvedValueOnce(Response.json(valid.inconclusive));
    const unavailable = outlineReviewContinueSchema.parse(valid.unavailable);
    await expect(client.continueOutlineReview({ metadata: unavailable, pngs: new Map() })).resolves.toEqual(valid.inconclusive);
    const form = fetcher.mock.calls[0][1].body as FormData;
    expect([...form.keys()]).toEqual(["metadata"]);
    expect(JSON.parse(form.get("metadata") as string)).toEqual(unavailable);
  });

  it.each([[false, true], [true, false]])("requires both opt-ins before any traffic (%s, %s)", async (roi, review) => {
    const { client, fetcher } = setup(roi, review);
    for (const send of [() => client.startOutlineReview(start), () => client.continueOutlineReview({ metadata, pngs }),
      () => client.cancelOutlineReview("page-1", "review-1")]) {
      await expect(send()).rejects.toMatchObject({ code: "feature_disabled" });
    }
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("rejects missing, substituted and extra files, invalid identifiers and pre-aborted dispatch", async () => {
    const { client, fetcher } = setup();
    for (const parts of [new Map<string, Blob>(), new Map([["tile-1", png.slice(1, png.size, "image/png")]]),
      new Map([["tile-1", png.slice(0, png.size, "image/jpeg")]]), new Map(pngs).set("extra", png)]) {
      await expect(client.continueOutlineReview({ metadata, pngs: parts })).rejects.toMatchObject({ code: "review_parts_mismatch" });
    }
    await expect(client.cancelOutlineReview("page-1", "../other")).rejects.toMatchObject({ code: "invalid_contract" });
    await expect(client.startOutlineReview(start, AbortSignal.abort())).rejects.toMatchObject({ name: "AbortError" });
    expect(fetcher).not.toHaveBeenCalled();
  });

  it("rejects a different upload and a reused continuation ID", async () => {
    const { client, fetcher } = setup();
    fetcher.mockResolvedValueOnce(Response.json({ ...valid.needs_evidence, identity: { ...metadata.identity, upload_id: "other" } }))
      .mockResolvedValueOnce(Response.json({ ...valid.needs_evidence, request_id: metadata.request_id, step: 2 }));
    await expect(client.startOutlineReview(start)).rejects.toMatchObject({ code: "invalid_response" });
    await expect(client.continueOutlineReview({ metadata, pngs })).rejects.toMatchObject({ code: "invalid_response" });
  });

  it("reuses the identical multipart continuation on a service restart", async () => {
    vi.useFakeTimers();
    const { client, fetcher } = setup();
    fetcher.mockResolvedValueOnce(Response.json({ error: { code: "storage_starting", retryable: true } },
      { status: 503, headers: { "Retry-After": "1" } })).mockResolvedValueOnce(Response.json(valid.unchanged));
    const request = client.continueOutlineReview({ metadata, pngs });
    await vi.advanceTimersByTimeAsync(1000);
    await expect(request).resolves.toEqual(valid.unchanged);
    expect(fetcher.mock.calls[1][1].body).toBe(fetcher.mock.calls[0][1].body);
  });
});
