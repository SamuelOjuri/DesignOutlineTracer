/** Offline browser adapter for `python -m backend.roi_reference outline-tiles`. */
import { mkdirSync, mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { chromium } from "@playwright/test";
import { createServer } from "vite";

const { documentPath, output, ...request } = JSON.parse(readFileSync(0, "utf8"));
const server = await createServer({
  configFile: false, envFile: false, appType: "custom", logLevel: "silent",
  cacheDir: "node_modules/.vite/outline-tiles",
  plugins: [{
    name: "local-render-page",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        if (req.url !== "/") return next();
        res.setHeader("Content-Type", "text/html");
        res.end('<input type="file">');
      });
    },
  }],
  optimizeDeps: { entries: ["src/utils/outlineReviewTiles.ts"] },
  resolve: { alias: { "@": resolve("src") } },
  // Each invocation is a single capture. Do not scan or watch the project tree.
  server: { host: "127.0.0.1", port: 0, hmr: false, watch: null, open: false },
});
let browser;
try {
  await server.listen();
  const url = server.resolvedUrls.local[0];
  browser = await chromium.launch();
  const page = await browser.newPage({ serviceWorkers: "block" });
  await page.route("**/*", route => {
    const req = route.request();
    if (req.method() === "GET" && req.url().startsWith(url)) return route.continue();
    return route.abort();
  });
  await page.goto(url);
  await page.setInputFiles("input", documentPath);
  const { images, ...record } = await page.evaluate(async ({ sha256, pageIndex, roi, tiles, context, reviewVersion }) => {
    const { getDocument, readPdfFile, startPdfSourceRender } = await import("/src/utils/pdfSource.ts");
    const { renderOutlineReviewTiles } = await import("/src/utils/outlineReviewTiles.ts");
    const file = document.querySelector("input").files[0];
    const blobs = [];
    let segments;
    if (!context) {
      const { documentId, data } = await readPdfFile(file);
      if (documentId !== `document_${sha256}`) throw new Error("PDF source hash mismatch");
      const loading = getDocument({ data });
      try {
        const pdf = await loading.promise;
        const page = await pdf.getPage(pageIndex + 1);
        const render = startPdfSourceRender(page, documentId, file.name, pageIndex);
        await render.task.promise;
        const { source_blob, ...metadata } = await render.capture();
        blobs.push(source_blob);
        context = metadata;
        if (!tiles.length) {
          const { extractPdfVectorSegments } = await import("/src/utils/pdfVectorSegments.ts");
          segments = extractPdfVectorSegments(await page.getOperatorList(), render.viewport.transform,
            render.canvas.width, render.canvas.height);
        }
      } finally {
        await loading.destroy();
      }
    }
    const start = performance.now();
    const { evidence, pngs } = tiles.length
      ? await renderOutlineReviewTiles(context, file, roi, tiles, new AbortController().signal, reviewVersion)
      : { evidence: [], pngs: new Map() };
    const render_ms = performance.now() - start;
    const images = [...blobs, ...pngs.values()].map(async blob => {
      const reader = new FileReader();
      const result = new Promise((resolve, reject) => {
        reader.onload = () => resolve(reader.result.split(",")[1]);
        reader.onerror = () => reject(reader.error);
      });
      reader.readAsDataURL(blob);
      return result;
    });
    return { context, tiles, evidence, segments, render_ms, images: await Promise.all(images) };
  }, request);
  mkdirSync(output, { recursive: true });
  const directory = mkdtempSync(join(output, "pdfjs-"));
  // Index by request position: distinct tile IDs can collide on a case-insensitive filesystem.
  const names = request.context ? [] : ["source"];
  names.push(...record.evidence.flatMap((t, i) => t.status === "available" ? [`tile-${i + 1}`] : []));
  images.forEach((bytes, i) => writeFileSync(join(directory, `${names[i]}.png`), Buffer.from(bytes, "base64")));
  writeFileSync(join(directory, "evidence.json"), JSON.stringify({ schema_version: "outline-review-tiles-1", ...record }));
  process.stdout.write(JSON.stringify({ directory }));
} finally {
  await browser?.close();
  await server.close();
}
