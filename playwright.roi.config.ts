import { defineConfig } from "@playwright/test";
import baseline from "./playwright.config";

const port = Number(process.env.PLAYWRIGHT_ROI_PORT ?? 4181);
const reviewPort = Number(process.env.PLAYWRIGHT_OUTLINE_REVIEW_PORT ?? 4182);
if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error("Invalid PLAYWRIGHT_ROI_PORT");
if (!Number.isInteger(reviewPort) || reviewPort < 1024 || reviewPort > 65535 || reviewPort === port) {
  throw new Error("PLAYWRIGHT_OUTLINE_REVIEW_PORT must be a separate valid port");
}
const url = (port: number) => `http://127.0.0.1:${port}`;
const server = (port: number, review: boolean) => ({
  command: `npm run dev -- --host 127.0.0.1 --port ${port} --strictPort`,
  url: url(port),
  reuseExistingServer: false,
  env: { PLAYWRIGHT_ROI_SERVER: review ? "review" : "base",
    VITE_ROI_ENABLED: "true", VITE_OUTLINE_REVIEW_ENABLED: String(review), VITE_ROI_API_BASE_URL: "http://127.0.0.1:4199" },
});
const desktop = baseline.projects![0];

export default defineConfig({
  ...baseline,
  testIgnore: [],
  testMatch: ["**/roi-review.spec.ts", "**/outline-generation.spec.ts", "**/outlet-detection.spec.ts"],
  projects: [
    { ...desktop, use: { ...desktop.use, baseURL: url(port) }, grepInvert: /@outline-review/ },
    { ...desktop, name: "chromium-desktop-outline-review", use: { ...desktop.use, baseURL: url(reviewPort) }, grep: /@outline-review/ },
  ],
  webServer: [server(port, false), server(reviewPort, true)],
});
