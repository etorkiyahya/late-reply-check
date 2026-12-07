// Run with Playwright Core and Chrome against a locally served checkout or the public demo.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright-core");

async function main() {
  const url = process.argv[2];
  if (!url) throw new Error("Pass the HTTP URL of the running demo.");
  const browser = await chromium.launch({ executablePath: process.env.CHROME_BIN });
  try {
    const context = await browser.newContext({ viewport: { width: 375, height: 812 }, locale: "en" });
    const runtimeDir = process.env.PYODIDE_TEST_DIR;
    if (runtimeDir) {
      // Serve the pinned release's real WebAssembly and stdlib during offline tests.
      await context.route("https://cdn.jsdelivr.net/pyodide/v314.0.8/full/*", async (route) => {
        const file = path.basename(new URL(route.request().url()).pathname);
        const contentType = { ".mjs": "text/javascript", ".wasm": "application/wasm",
          ".zip": "application/zip", ".json": "application/json" }[path.extname(file)];
        await route.fulfill({ path: path.join(runtimeDir, file), contentType,
          headers: { "Access-Control-Allow-Origin": "*" } });
      });
    }
    const page = await context.newPage();
    await page.goto(url, { waitUntil: "domcontentloaded" });
    const observations = page.locator("#observations");
    const first = page.locator('[data-order="delete"]');
    const second = page.locator('[data-order="reply"]');
    assert.equal(await observations.isVisible(), false);

    // A failed first load must offer a retry without reporting a result.
    await context.route("**/playground-worker.js", (route) => route.abort());
    await first.click();
    await page.getByRole("status").filter({ hasText: "could not load" }).waitFor();
    assert.equal(await observations.isVisible(), false);
    await context.unroute("**/playground-worker.js");

    async function checkResult(firstWrite, retry) {
      await observations.waitFor({ timeout: 120_000 });
      assert.equal(await page.locator("#deleted-count").textContent(), "0");
      assert.equal(await page.locator("#other-count").textContent(), "1");
      assert.equal(await page.locator("#first-write").textContent(), firstWrite);
      assert.equal(await page.locator("#retry-write").textContent(), retry);
    }
    await first.click();
    await checkResult("Rejected", "Rejected");
    await second.click();
    await checkResult("Saved", "Rejected");

    await page.getByRole("button", { name: "الدارجة" }).click();
    assert.equal(await page.locator("html").getAttribute("dir"), "rtl");
    await checkResult("تسجّل", "ترفض");
    await first.click();
    await checkResult("ترفض", "ترفض");
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    console.log("Both SQLite cases, first-load retry, and the Moroccan Arabic mobile view passed.");
  } finally {
    await browser.close();
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
