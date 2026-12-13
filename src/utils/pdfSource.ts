import { GlobalWorkerOptions, version, type PDFPageProxy } from "pdfjs-dist";
import pdfWorkerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { capturePdfPage, readBlobBytes, sha256 } from "./roiSource";

GlobalWorkerOptions.workerSrc = pdfWorkerUrl;
export { getDocument } from "pdfjs-dist";
export const PDF_RENDER_VERSION = `pdfjs-${version}-png-v1`;

/** PDF.js may transfer ownership of data. Always read a fresh buffer from the retained File. */
export async function readPdfFile(file: File) {
  const data = await readBlobBytes(file);
  return { data, documentId: `document_${await sha256(data)}` };
}

/** Shared by upload and the offline PDF.js capture harness. */
export function startPdfSourceRender(page: PDFPageProxy, documentId: string, fileName: string, pageIndex: number) {
  const viewport = page.getViewport({ scale: 2 });
  const canvas = document.createElement("canvas");
  canvas.width = viewport.width;
  canvas.height = viewport.height;
  const canvasContext = canvas.getContext("2d");
  if (!canvasContext) throw new Error("Unable to create PDF canvas");
  const task = page.render({ canvasContext, viewport });
  const capture = () => capturePdfPage(canvas, {
    document_id: documentId, file_name: fileName, page_index: pageIndex,
    render_scale: viewport.scale, render_rotation: viewport.rotation,
    render_version: PDF_RENDER_VERSION, pdf_view_box: viewport.viewBox,
  });
  return { canvas, viewport, task, capture };
}
