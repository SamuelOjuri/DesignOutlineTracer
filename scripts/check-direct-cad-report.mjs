/** Local HTML smoke test. Never load drawing data over HTTP. */
import { chromium } from "@playwright/test";
import { strict as assert } from "node:assert";
import { readFileSync, realpathSync } from "node:fs";
import { join, dirname } from "node:path";
import { pathToFileURL } from "node:url";

const root = realpathSync("docs/roi-evaluation/private/direct-cad");
const directory = realpathSync(process.argv[2]);
assert.equal(dirname(directory), root);
const report = JSON.parse(readFileSync(join(directory, "report.json"), "utf8"));
const file = pathToFileURL(join(directory, "comparison.html")).href;
const browser = await chromium.launch();
const errors = [];
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 960 }, serviceWorkers: "block" });
  page.on("pageerror", error => errors.push(error.message));
  page.on("console", event => { if (event.type() === "error") errors.push(event.text()); });
  await page.route("**/*", route => route.request().url() === file ? route.continue() : route.abort());
  await page.goto(file);
  const capture = async name => page.screenshot({ path: join(directory, name + ".png"), fullPage: true });
  await capture("overview");
  const click = id => page.locator("#" + id).click();
  const select = (id, value) => page.locator("#" + id).selectOption(value);
  const view = () => page.locator("#canvas").getAttribute("viewBox");
  let count = 0;
  for (const [id, c] of Object.entries(report.cases)) {
    await select("region", id);
    for (const m of report.methods) {
      await select("method", m);
      for (const [i, pair] of c.attempts.entries()) {
        await select("repeat", String(i));
        for (const px of ["5", "2"]) {
          await select("tol", px);
          const target = pair[m];
          const status = await page.locator("#status").innerText();
          assert.ok(status.includes(target.score.true_turns[px+"px"] + " matched"));
          assert.ok(status.includes(target.score.false_turns[px+"px"] + " extra"));
          assert.ok(status.includes(target.score.lost_turns[px+"px"] + " lost"));
          assert.equal(await page.locator("#marks polygon").count(), target.rings.length + 1);
          assert.equal(await page.locator("#alerts button").count(), target.flags.length);
          if (target.valid && target.verification) {
            assert.ok(await page.locator("#checks").isVisible());
            assert.equal(await page.locator("#sections tr").count(), target.rings[0].length);
            assert.equal(await page.locator("#sections td[data-state]").count(), target.rings[0].length * 5);
            assert.equal(await page.locator("#precision button").count(), target.verification.precision_checks?.length ?? 0);
          }
          for (const image of ["#sheetImage", "#detailImage"]) {
            assert.ok((await page.locator(image).getAttribute("href")).startsWith("data:image/png;base64,"));
          }
          assert.equal(await page.locator("#download").isVisible(), ["v8", "v9", "direct"].includes(m) && target.valid);
          count++;
        }
      }
    }
  }
  await select("method", report.methods.includes("combined") ? "combined" : report.methods.includes("v9") ? "v9" : "direct");
  if (await page.locator("#checks").isVisible()) {
    await page.locator("#checks summary").click();
    const initial = await view();
    await page.locator("#sections button").first().click();
    assert.notEqual(await view(), initial);
  }
  await click("sheet");
  await click("clean");
  assert.equal(await page.locator("#marks > *").count(), 0);
  await click("reset");
  await click("fit");
  await click("nodes");
  await click("other");
  const before = await view();
  await page.locator("#focus button").first().click();
  assert.notEqual(await view(), before);
  await click("plus");
  await capture("south");
  await select("region", "tp17221-roof");
  await page.locator("#focus button").first().click();
  await capture("hip");
  if (await page.locator("#precision button").count()) {
    const hip = await view();
    await page.locator("#precision button").first().click();
    assert.notEqual(await view(), hip);
  }
  await page.setViewportSize({width: 390, height: 844});
  await page.locator("#canvas").waitFor({state: "visible"});
  assert.ok(await page.locator("#canvas").evaluate(svg => svg.clientWidth > 250 && svg.clientHeight > 250));
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.deepEqual(errors, []);
  console.log("Checked", count, "combinations plus overlays, section navigation and small screen width.");
} finally {
  await browser.close();
}
