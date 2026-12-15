import { defineConfig } from "vite";
import react from "@vitejs/plugin-react-swc";
import path from "path";
import { componentTagger } from "lovable-tagger";

// https://vitejs.dev/config/
export default defineConfig(({ mode }) => ({
  // Playwright's two simultaneous ROI servers must not replace each other's optimized chunks.
  cacheDir: process.env.PLAYWRIGHT_ROI_SERVER === "review" ? "node_modules/.vite/roi-review"
    : process.env.PLAYWRIGHT_ROI_SERVER === "base" ? "node_modules/.vite/roi-base" : undefined,
  server: {
    host: "::",
    port: 8080,
  },
  plugins: [
    react(),
    mode === 'development' &&
    componentTagger(),
  ].filter(Boolean),
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
}));
