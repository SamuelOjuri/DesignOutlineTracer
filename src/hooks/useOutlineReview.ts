import { useCallback, useEffect, useRef, useState } from "react";
import { roiClient, RoiApiError } from "@/integrations/roi/client";
import type { OutlineResponse } from "@/types/outline";
import type { OutlineReviewApplication, OutlineReviewResult, OutlineReviewStart } from "@/types/outlineReview";
import type { PageSession } from "@/types/roi";
import { prepareReviewEvidence } from "@/utils/outlineReviewTiles";
import { outlineReviewError } from "@/utils/outlineSession";

type Selection = OutlineReviewApplication["selection"];
interface ReviewInput {
  start: OutlineReviewStart;
  original: OutlineResponse;
  file?: File;
  currentPage: () => PageSession | null;
  invalidate: () => void;
}

export interface OutlineReviewState {
  start: OutlineReviewStart;
  original: OutlineResponse;
  progress?: string;
  fallback?: "stopped" | "failed" | "expired";
  result?: OutlineReviewResult;
  selection: Selection | null;
}

// Never use the much longer detection request timeout as the review budget.
const REVIEW_TIMEOUT_MS = 90_000;

/** One explicit generation owns one review, including all PDF renders and continuations. */
export function useOutlineReview(contextKey: string, client = roiClient) {
  const [review, setReview] = useState<OutlineReviewState>();
  const active = useRef<{ cancel: () => void } | null>(null);
  const stop = useCallback(() => {
    if (!active.current) return;
    active.current.cancel();
    setReview(previous => previous && { ...previous, progress: undefined, fallback: "stopped", selection: "original" });
  }, []);
  const reset = useCallback(() => {
    active.current?.cancel();
    setReview(undefined);
  }, []);
  useEffect(() => {
    setReview(undefined);
    return () => active.current?.cancel();
  }, [contextKey]);

  const begin = async ({ start, original, file, currentPage, invalidate }: ReviewInput) => {
    const controller = new AbortController();
    const { signal } = controller;
    const base = { start, original };
    let timer: ReturnType<typeof setTimeout>;
    const cancel = () => {
      active.current = null;
      clearTimeout(timer);
      controller.abort();
      // POST may already be running on the server. DELETE needs its own live signal.
      void client.cancelOutlineReview(original.page_id, start.request_id, new AbortController().signal)
        .catch(() => undefined);
    };
    active.current = { cancel };
    let deadline = Date.now() + REVIEW_TIMEOUT_MS;
    const expire = () => {
      cancel();
      setReview({ ...base, fallback: "expired", selection: "original" });
    };
    const current = () => {
      if (signal.aborted) return null;
      const page = currentPage();
      if (!page) { cancel(); return null; }
      if (Date.now() >= deadline) { expire(); return null; }
      return page;
    };
    const progress = (message: string) => setReview({ ...base, progress: message, selection: null });
    timer = setTimeout(expire, REVIEW_TIMEOUT_MS);
    progress("Checking boundary continuity…");
    try {
      // The client binds every response to the request ID and full review identity.
      let response = await client.startOutlineReview(start, signal);
      while (response.status === "needs_evidence") {
        deadline = Math.min(deadline, response.expires_at_ms);
        const page = current();
        if (!page) return;
        clearTimeout(timer);
        timer = setTimeout(expire, deadline - Date.now());
        progress(response.step === 1 ? "Preparing drawing details…" : "Inspecting another section…");
        const batch = await prepareReviewEvidence(page.source, file, start, response, signal);
        if (!current()) return;
        progress("Comparing boundary paths…");
        response = await client.continueOutlineReview(batch, signal);
      }
      const page = current();
      if (!page) return;
      active.current = null;
      clearTimeout(timer);
      // A valid wire response must still describe this proposal and its actual rings.
      if (outlineReviewError(page, original, response)) {
        setReview({ ...base, fallback: "failed", selection: "original" });
        return;
      }
      setReview({ ...base, result: response, selection: response.status === "revised" ? null : "original" });
    } catch (error) {
      if (!current()) return;
      cancel();
      if (error instanceof RoiApiError && ["review_context_mismatch", "page_not_found"].includes(error.code)) {
        setReview(undefined);
        invalidate();
      } else {
        setReview({ ...base, fallback: "failed", selection: "original" });
      }
    }
  };

  const select = (selection: Selection) => setReview(previous =>
    previous?.result?.status === "revised" ? { ...previous, selection } : previous);
  return { review, begin, select, stop, reset };
}
