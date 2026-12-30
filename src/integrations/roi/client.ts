import { z } from "zod";
import type { DetectionRequest, DetectionRun, PenetrationScope, RenderedPdfPage, RoiAnnotation } from "@/types/roi";
import type { VectorSegment } from "@/types/outline";
import type { SourceSize } from "@/utils/roiCoordinates";
import { validPenetrationRing } from "@/utils/penetrationGeometry";
import type { OutlineRequest, OutlineResponse } from "@/types/outline";
import { outlineRequestSchema, outlineResponseSchema } from "./outlineContracts";
import type { OutlineReviewContinue, OutlineReviewResponse, OutlineReviewStart } from "@/types/outlineReview";
import {
  MAX_REVIEW_BYTES, outlineReviewContinueSchema, outlineReviewStartSchema, parseOutlineReviewResponse,
} from "./outlineReviewContracts";
import type { OutletRequest, OutletResponse } from "@/types/outlet";
import { outletRequestSchema, validateOutletResponse } from "./outlets";
import { SERVICE_RESTART_CODES, SERVICE_RESTART_RETRY_WINDOW_MS } from "./serviceRestart";
import {
  detectionSchema, healthSchema, identifier, pageContextSchema, parentSchema, receiptSchema, requestSchema, subtypes,
  penetrationScopesSchema, penetrationVectorsSchema,
} from "./contracts";

export class RoiApiError extends Error {
  constructor(public readonly code: string, public readonly status = 0, public readonly retryable = false,
    public readonly retryAfterMs?: number) {
    super(`ROI request failed: ${code}`);
    this.name = "RoiApiError";
  }
}

/** Retry briefly while a redeployed API instance takes over durable storage. */
const DEFAULT_RESTART_RETRY_DELAY_MS = 2_000;
const MAX_RESTART_RETRY_DELAY_MS = 10_000;

export function isServiceRestart(error: unknown): error is RoiApiError {
  return error instanceof RoiApiError && error.status === 503 && SERVICE_RESTART_CODES.has(error.code);
}

function retryAfterMs(response: Response): number {
  const seconds = Number(response.headers.get("Retry-After"));
  return Number.isFinite(seconds) && seconds > 0
    ? Math.min(seconds * 1000, MAX_RESTART_RETRY_DELAY_MS) : DEFAULT_RESTART_RETRY_DELAY_MS;
}

function wait(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => { clearTimeout(timer); reject(new DOMException("Request aborted", "AbortError")); };
    const timer = setTimeout(() => { signal?.removeEventListener("abort", abort); resolve(); }, ms);
    if (signal?.aborted) abort();
    else signal?.addEventListener("abort", abort, { once: true });
  });
}

export interface RoiDetectionResult {
  schema_version: "1";
  page_id: string;
  request_id: string;
  task: DetectionRequest["task"];
  status: DetectionRun["status"];
  roi_revision: number | null;
  model: string;
  prompt_version: string;
  annotations: RoiAnnotation[];
  warnings: string[];
  run: DetectionRun & { cached: boolean; provider_attempts: number };
}

interface ClientOptions {
  enabled?: boolean;
  baseUrl?: string;
  fetch?: typeof fetch;
  timeoutMs?: number;
}

interface DetectionOptions {
  acceptedRois?: readonly RoiAnnotation[];
  signal?: AbortSignal;
  followUpOf?: string;
  scopes?: readonly PenetrationScope[];
  vectorSegments?: readonly VectorSegment[];
  sourceSize?: SourceSize;
}

function validate<Schema extends z.ZodTypeAny>(schema: Schema, value: unknown): z.output<Schema> {
  const result = schema.safeParse(value);
  if (!result.success) throw new RoiApiError("invalid_contract");
  return result.data;
}

async function readJson(response: Response): Promise<unknown> {
  const reader = response.body?.getReader();
  if (!reader) throw new RoiApiError("invalid_response");
  const decoder = new TextDecoder("utf-8", { fatal: true });
  let text = "";
  let size = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      size += value.byteLength;
      if (size > 1024 * 1024) throw new RoiApiError("response_too_large");
      text += decoder.decode(value, { stream: true });
    }
    text += decoder.decode();
    return JSON.parse(text);
  } catch (error) {
    if (error instanceof RoiApiError) throw error;
    throw new RoiApiError("invalid_response");
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

export function createRoiClient(options: ClientOptions = {}) {
  const enabled = options.enabled ?? import.meta.env.VITE_ROI_ENABLED === "true";
  const outlineReviewEnabled = enabled && import.meta.env.VITE_OUTLINE_REVIEW_ENABLED === "true";
  const baseUrl = options.baseUrl ?? import.meta.env.VITE_ROI_API_BASE_URL;
  const fetcher = options.fetch ?? globalThis.fetch;
  let sessionToken: string | undefined;
  const sourceSizes = new Map<string, SourceSize>();
  const uploadReceipts = new Map<string, { context: string; blob: Blob; receipt: z.output<typeof receiptSchema>; expires: number }>();
  const uploadVersions = new Map<string, number>();
  function forgetUpload(pageId: string) {
    uploadReceipts.delete(pageId);
    sourceSizes.delete(pageId);
    uploadVersions.set(pageId, (uploadVersions.get(pageId) ?? 0) + 1);
  }
  let restartWaits = 0;
  const restartListeners = new Set<() => void>();
  const notifyRestart = (delta: number) => {
    restartWaits += delta;
    restartListeners.forEach((listener) => listener());
  };

  function ensureEnabled() {
    if (!enabled) throw new RoiApiError("feature_disabled");
  }

  function endpoint(path: string) {
    ensureEnabled();
    try {
      const url = new URL(baseUrl);
      const loopback = ["localhost", "127.0.0.1", "[::1]"].includes(url.hostname);
      // Hosted APIs use HTTPS; HTTP remains available for the local development service.
      if ((url.protocol !== "https:" && !(url.protocol === "http:" && loopback))
        || url.username || url.password || url.search || url.hash || url.pathname !== "/"
        || !/^https?:\/\/[^/?#@\\\s]+\/?$/i.test(baseUrl)) {
        throw new Error("invalid_base_url");
      }
      return `${url.origin}/api/roi/v1${path}`;
    } catch {
      throw new RoiApiError("invalid_configuration");
    }
  }

  function detectionTimeoutMs() {
    const timeout = options.timeoutMs ?? Number(import.meta.env.VITE_ROI_DETECTION_TIMEOUT_MS ?? 930_000);
    if (!Number.isInteger(timeout) || timeout <= 0 || timeout > 3_600_000) {
      throw new RoiApiError("invalid_configuration");
    }
    return timeout;
  }

  async function attempt(path: string, method: string, body: BodyInit | undefined, signal: AbortSignal | undefined,
    timeoutMs: number): Promise<unknown> {
    const url = endpoint(path);
    if (signal?.aborted) throw new DOMException("Request aborted", "AbortError");
    if (!sessionToken) {
      sessionToken = Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) => byte.toString(16).padStart(2, "0")).join("");
    }
    const controller = new AbortController();
    const abort = () => controller.abort();
    signal?.addEventListener("abort", abort, { once: true });
    let timedOut = false;
    const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
    try {
      const response = await fetcher(url, {
        method, body, signal: controller.signal, credentials: "omit", cache: "no-store", redirect: "error", referrerPolicy: "no-referrer",
        headers: { Authorization: `Bearer ${sessionToken}`, ...(typeof body === "string" ? { "Content-Type": "application/json" } : {}) },
      });
      if (response.status === 204 && method === "DELETE") return undefined;
      const payload = await readJson(response);
      if (!response.ok) {
        const parsed = z.object({ error: z.object({ code: z.string().max(80).regex(/^[a-z_]+$/), retryable: z.boolean() }).strict() })
          .strict().safeParse(payload);
        if (!parsed.success) throw new RoiApiError("request_failed", response.status);
        if (parsed.data.error.code === "page_not_found") {
          const pageId = /^\/pages\/([a-zA-Z0-9_-]+)(?:\/|$)/.exec(path)?.[1];
          if (pageId) forgetUpload(pageId);
        }
        throw new RoiApiError(parsed.data.error.code, response.status, parsed.data.error.retryable, retryAfterMs(response));
      }
      return payload;
    } catch (error) {
      if (signal?.aborted) throw new DOMException("Request aborted", "AbortError");
      if (timedOut) throw new RoiApiError("request_timeout");
      if (error instanceof RoiApiError) throw error;
      throw new RoiApiError("network_error");
    } finally {
      clearTimeout(timer);
      signal?.removeEventListener("abort", abort);
    }
  }

  // Retries resend the same body and request ID; the API replays or rejects a
  // request ID it has already started, so a retry cannot start a second paid call.
  async function send(path: string, method: string, body?: BodyInit, signal?: AbortSignal,
    timeoutMs = options.timeoutMs ?? 70_000): Promise<unknown> {
    const deadline = Date.now() + SERVICE_RESTART_RETRY_WINDOW_MS;
    let restarting = false;
    try {
      while (true) {
        try {
          return await attempt(path, method, body, signal, timeoutMs);
        } catch (error) {
          const delay = isServiceRestart(error) ? error.retryAfterMs ?? DEFAULT_RESTART_RETRY_DELAY_MS : 0;
          if (!delay || Date.now() + delay > deadline) throw error;
          if (!restarting) { restarting = true; notifyRestart(1); }
          await wait(delay, signal);
        }
      }
    } finally {
      if (restarting) notifyRestart(-1);
    }
  }

  function ensureReviewEnabled() {
    if (!outlineReviewEnabled) throw new RoiApiError("feature_disabled");
  }

  async function sendReview(request: OutlineReviewStart | OutlineReviewContinue, path: string,
    body: string | FormData, signal?: AbortSignal): Promise<OutlineReviewResponse> {
    const payload = await send(path, "POST", body, signal, detectionTimeoutMs());
    try {
      const reply = await parseOutlineReviewResponse(request, payload);
      signal?.throwIfAborted();
      return reply;
    } catch (error) {
      if (error instanceof z.ZodError) throw new RoiApiError("invalid_response");
      throw error;
    }
  }

  return {
    enabled,
    outlineReviewEnabled,
    /** True while any request is waiting for the API to finish restarting. */
    serviceRestarting: () => restartWaits > 0,
    subscribeServiceRestart(listener: () => void) {
      restartListeners.add(listener);
      return () => { restartListeners.delete(listener); };
    },
    async health(signal?: AbortSignal) {
      return validate(healthSchema, await send("/health", "GET", undefined, signal));
    },
    async uploadPage(page: RenderedPdfPage, signal?: AbortSignal) {
      ensureEnabled();
      if (signal?.aborted) throw new DOMException("Request aborted", "AbortError");
      const { source_blob } = page;
      // Render-only vector evidence is sent with an outline request, never page identity.
      const validated = validate(pageContextSchema, Object.fromEntries(Object.keys(pageContextSchema.shape)
        .map((key) => [key, page[key as keyof RenderedPdfPage]])));
      const context = JSON.stringify(validated);
      const started = Date.now();
      for (const [pageId, cached] of uploadReceipts) {
        if (cached.expires <= started) uploadReceipts.delete(pageId);
      }
      const cached = uploadReceipts.get(validated.page_id);
      if (cached?.context === context && cached.blob === source_blob) {
        // Return detached data; callers cannot change later upload identities or TTLs.
        return { ...validate(receiptSchema, cached.receipt), expires_in_seconds: (cached.expires - started) / 1000 };
      }
      const version = uploadVersions.get(validated.page_id) ?? 0;
      const body = new FormData();
      body.set("context", context);
      body.set("image", source_blob, "source-page.png");
      const receipt = validate(receiptSchema, await send("/pages", "POST", body, signal));
      if (signal?.aborted) throw new DOMException("Request aborted", "AbortError");
      if (JSON.stringify(receipt.page) !== JSON.stringify(validated)) throw new RoiApiError("response_identity_mismatch");
      if ((uploadVersions.get(validated.page_id) ?? 0) === version) {
        sourceSizes.set(page.page_id, { width: page.source_width, height: page.source_height });
        uploadReceipts.set(validated.page_id, { context, blob: source_blob, receipt: validate(receiptSchema, receipt),
          expires: started + receipt.expires_in_seconds * 1000 });
      }
      return receipt;
    },
    async detect(request: DetectionRequest, detectionOptions: DetectionOptions = {}): Promise<RoiDetectionResult> {
      ensureEnabled();
      const identity = validate(requestSchema, request);
      const rois = detectionOptions.acceptedRois ?? [];
      if (rois.length > 25 || rois.some((roi) => roi.page_id !== identity.page_id || roi.kind !== "roof_roi"
        || roi.review_status !== "accepted" || roi.validity !== "current")) throw new RoiApiError("invalid_parents");
      const parents = rois.map((roi) => validate(parentSchema, { id: roi.id, revision: roi.revision, box_2d: roi.box_2d }));
      const parentIds = new Set(parents.map((parent) => parent.id));
      if (parentIds.size !== parents.length || (identity.task === "roof_roi"
        ? parents.length !== 0 || identity.roi_revision !== null : parents.length === 0 || identity.roi_revision === null)) {
        throw new RoiApiError("invalid_parents");
      }
      const followUpOf = detectionOptions.followUpOf === undefined ? undefined : validate(identifier, detectionOptions.followUpOf);
      const scopes = detectionOptions.scopes === undefined ? undefined : validate(penetrationScopesSchema, detectionOptions.scopes);
      const vectors = detectionOptions.vectorSegments === undefined ? undefined : validate(penetrationVectorsSchema, detectionOptions.vectorSegments);
      const size = detectionOptions.sourceSize ?? sourceSizes.get(identity.page_id);
      if ((scopes || vectors) && identity.task !== "penetration") throw new RoiApiError("invalid_contract");
      if (scopes?.some(scope => !parentIds.has(scope.roi_id)
        || !validPenetrationRing(scope.outer, size, 512) || scope.holes.some(hole => !validPenetrationRing(hole, size, 512)))) throw new RoiApiError("invalid_contract");
      if (size && vectors?.some(vector => [vector.start, vector.end].some(p => p.x > size.width || p.y > size.height))) throw new RoiApiError("invalid_contract");
      const payload = { ...identity, accepted_rois: parents, ...(followUpOf ? { follow_up_of: followUpOf } : {}),
        ...(scopes?.length ? { scopes } : {}), ...(vectors?.length ? { vector_segments: vectors } : {}) };
      const result = validate(detectionSchema, await send(`/pages/${identity.page_id}/detections`, "POST", JSON.stringify(payload),
        detectionOptions.signal, detectionTimeoutMs()));
      if (result.page_id !== identity.page_id || result.request_id !== identity.request_id || result.task !== identity.task
        || result.roi_revision !== identity.roi_revision || result.status !== result.run.status || result.model !== result.run.model
        || result.prompt_version !== result.run.prompt_version
        || Object.entries(identity).some(([key, value]) => result.run[key] !== value)) throw new RoiApiError("response_identity_mismatch");
      if (new Set(result.annotations.map((annotation) => annotation.id)).size !== result.annotations.length
        || (result.status === "no_detections" && result.annotations.length !== 0)
        || (result.status === "complete" && result.annotations.length === 0)
        || (result.status === "partial" && result.warnings.length === 0)
        || result.annotations.some((annotation) => annotation.page_id !== identity.page_id || annotation.kind !== identity.task
          || (identity.task !== "penetration" && JSON.stringify(annotation.box_2d) !== JSON.stringify(annotation.proposed_box_2d))
          || (annotation.footprint && (identity.task !== "penetration" || !validPenetrationRing(annotation.footprint, size)))
          || (annotation.proposed_footprint && (identity.task !== "penetration" || !validPenetrationRing(annotation.proposed_footprint, size)))
          || (annotation.outline_id && scopes?.length && !scopes.some(scope => scope.outline_id === annotation.outline_id && scope.roi_id === annotation.roi_id))
          || (identity.task === "roof_roi" ? annotation.roi_id !== null || annotation.subtype !== undefined
            : !parentIds.has(annotation.roi_id) || !subtypes[identity.task].includes(annotation.subtype)))) {
        throw new RoiApiError("invalid_response");
      }
      return {
        schema_version: result.schema_version, page_id: result.page_id, request_id: result.request_id,
        task: result.task, status: result.status, roi_revision: result.roi_revision,
        model: result.model, prompt_version: result.prompt_version, warnings: result.warnings,
        annotations: result.annotations.map((annotation) => ({
          id: annotation.id, page_id: annotation.page_id, kind: annotation.kind, label: annotation.label, subtype: annotation.subtype,
          box_2d: [annotation.box_2d[0], annotation.box_2d[1], annotation.box_2d[2], annotation.box_2d[3]],
          proposed_box_2d: [annotation.proposed_box_2d[0], annotation.proposed_box_2d[1], annotation.proposed_box_2d[2], annotation.proposed_box_2d[3]],
          ...(annotation.footprint ? { footprint: annotation.footprint.map(p => ({ ...p })) } : {}),
          ...(annotation.proposed_footprint ? { proposed_footprint: annotation.proposed_footprint.map(p => ({ ...p })) } : {}),
          ...(annotation.footprint_source ? { footprint_source: annotation.footprint_source } : {}),
          ...(annotation.outline_id ? { outline_id: annotation.outline_id } : {}),
          roi_id: annotation.roi_id, origin: annotation.origin, review_status: annotation.review_status,
          validity: annotation.validity, revision: annotation.revision, edits: [], warnings: annotation.warnings,
        })),
        run: { page_id: identity.page_id, request_id: identity.request_id, task: identity.task,
          source_image_hash: identity.source_image_hash, roi_revision: identity.roi_revision, geometry_revision: identity.geometry_revision,
          model: result.run.model, prompt_version: result.run.prompt_version, schema_version: result.run.schema_version,
          settings: result.run.settings, started_at: result.run.started_at, duration_ms: result.run.duration_ms,
          status: result.run.status, warnings: result.run.warnings, cached: result.run.cached, provider_attempts: result.run.provider_attempts },
      };
    },
    async generateOutlets(request: OutletRequest, signal?: AbortSignal): Promise<OutletResponse> {
      ensureEnabled();
      const input = validate(outletRequestSchema, request);
      return validateOutletResponse(request, await send(`/pages/${input.page_id}/outlets`, "POST", JSON.stringify(input),
        signal, detectionTimeoutMs()));
    },
    async generateOutline(request: OutlineRequest, signal?: AbortSignal): Promise<OutlineResponse> {
      ensureEnabled();
      const input = validate(outlineRequestSchema, request);
      const result = validate(outlineResponseSchema, await send(`/pages/${input.page_id}/outlines`, "POST", JSON.stringify(input),
        signal, detectionTimeoutMs()));
      if (result.page_id !== input.page_id || result.request_id !== input.request_id
        || (input.construction && result.run.algorithm_version !== "source-supported-outline-v9")
        || (!input.construction && (result.measured_alternative || result.proposals.some(p => p.checks)))
        || result.source_image_hash !== input.source_image_hash || result.roi_revision !== input.roi_revision
        || result.geometry_revision !== input.geometry_revision || result.roi_id !== input.roi.id
        || result.roi_annotation_revision !== input.roi.revision || result.boundary_policy !== input.boundary_policy) {
        throw new RoiApiError("response_identity_mismatch");
      }
      return result as OutlineResponse;
    },
    async startOutlineReview(request: OutlineReviewStart, signal?: AbortSignal) {
      ensureReviewEnabled();
      const input = validate(outlineReviewStartSchema, request);
      const body = JSON.stringify(input);
      if (new TextEncoder().encode(body).byteLength > 1024 * 1024) throw new RoiApiError("request_too_large");
      return sendReview(input, `/pages/${input.outline.page_id}/outline-reviews`, body, signal);
    },
    async continueOutlineReview(batch: { metadata: OutlineReviewContinue; pngs: ReadonlyMap<string, Blob> }, signal?: AbortSignal) {
      ensureReviewEnabled();
      const input = validate(outlineReviewContinueSchema, batch.metadata);
      const { page_id, review_id } = input.identity;
      const metadata = JSON.stringify(input);
      const body = new FormData();
      body.set("metadata", metadata);
      let bytes = new TextEncoder().encode(metadata).byteLength;
      let files = 0;
      for (const tile of input.evidence) {
        if (tile.status !== "available") continue;
        const png = batch.pngs.get(tile.tile_id);
        if (tile.tile_id === "metadata" || !(png instanceof Blob) || png.type !== "image/png" || png.size !== tile.png_bytes) {
          throw new RoiApiError("review_parts_mismatch");
        }
        body.set(tile.tile_id, png, `${tile.tile_id}.png`);
        bytes += png.size;
        files++;
      }
      if (batch.pngs.size !== files) throw new RoiApiError("review_parts_mismatch");
      if (bytes > MAX_REVIEW_BYTES) throw new RoiApiError("request_too_large");
      return sendReview(input, `/pages/${page_id}/outline-reviews/${review_id}/continue`, body, signal);
    },
    async cancelOutlineReview(pageId: string, reviewId: string, signal?: AbortSignal) {
      ensureReviewEnabled();
      const path = `/pages/${validate(identifier, pageId)}/outline-reviews/${validate(identifier, reviewId)}`;
      await send(path, "DELETE", undefined, signal);
    },
    async deletePage(pageId: string, signal?: AbortSignal) {
      ensureEnabled();
      const validated = validate(identifier, pageId);
      forgetUpload(validated);
      await send(`/pages/${validated}`, "DELETE", undefined, signal);
    },
  };
}

export const roiClient = createRoiClient();
