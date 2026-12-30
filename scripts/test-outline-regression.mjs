/** Phase 12. Local test providers only. The private corpus is explicitly opt-in. */
import { spawnSync } from "node:child_process";
import { join } from "node:path";
import process from "node:process";

const args = process.argv.slice(2);
if (args.length > 1 || (args.length && args[0] !== "--development")) {
  throw new Error("Usage: npm run test:outlines [-- --development]");
}

function run(program, args, v9 = false) {
  const env = { ...process.env, ROI_ALLOW_LIVE: "false", VITE_OUTLINE_V9_ENABLED: String(v9) };
  const result = spawnSync(program, args, { stdio: "inherit", env });
  if (result.error) throw result.error;
  if (result.status !== 0) process.exit(result.status ?? 1);
}

const python = folder => join("backend", folder, ".venv", process.platform === "win32" ? "Scripts/python.exe" : "bin/python");
function suite(folder, tests, pattern) {
  run(python(folder), ["-B", "-m", "unittest", "discover", "-s", tests, "-p", pattern]);
}

suite("app", "backend/roi_tests", "test_outline*.py");
suite("roi_reference", "backend/roi_reference_tests", "test_direct_cad*.py");
run(process.execPath, ["node_modules/vitest/vitest.mjs", "run", "--maxWorkers=1", "outline"]);
const browser = ["node_modules/@playwright/test/cli.js", "test", "--config", "playwright.roi.config.ts",
  "outline-generation.spec.ts", "--grep", "generates a reviewable stepped outline"];
for (const v9 of [false, true]) {
  console.log(`Checking the ${v9 ? "v9" : "v8"} editor`);
  run(process.execPath, browser, v9);
}
if (args.includes("--development")) {
  run(python("roi_reference"), ["-B", "-m", "backend.roi_reference.direct_cad.regression"]);
}
