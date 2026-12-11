const assert = require("node:assert/strict");
const fs = require("node:fs/promises");
const path = require("node:path");
const { chromium } = require("playwright");

const base = process.env.METRO_TEST_URL || "http://127.0.0.1:5000";
const output = process.env.METRO_SCREENSHOTS || "docs/screenshots";
const expected = new URL(base).origin;

async function analyze(page, count, radius) {
  await page.locator("#count").fill(String(count));
  await page.locator("#radius").fill(String(radius));
  const reply = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/analysis");
  await page.getByRole("button", { name: "Рассчитать", exact: true }).click();
  const response = await reply;
  assert.equal(response.status(), 200);
  await page.locator("#result-count").getByText(count + " из " + count).waitFor();
  return response.json();
}

async function run() {
  await fs.mkdir(output, { recursive: true });
  const browser = await chromium.launch({ executablePath: process.env.METRO_BROWSER || undefined, headless: true });
  try {
    for (const [width, height] of [[1366, 768], [1920, 1080], [390, 844]]) {
      const context = await browser.newContext({ viewport: { width, height } });
      const page = await context.newPage();
      const errors = [], outside = [];
      page.on("pageerror", (error) => errors.push(error.message));
      await page.route("**/*", async (route) => {
        if (new URL(route.request().url()).origin === expected) await route.continue();
        else {
          outside.push(route.request().url());
          await route.abort();
        }
      });
      await page.goto(base, { waitUntil: "networkidle" });
      await page.locator("#dataset-label").getByText(/Снимок зданий/).waitFor();
      assert(await page.locator("#map canvas").first().isVisible());
      assert(await page.locator("#result-empty").isVisible());
      const map = await page.locator("#map").boundingBox();
      assert(map.width >= 300 && map.height >= 270 && map.y + map.height <= height);
      assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      const first = await analyze(page, 3, 800);
      assert.equal(first.results.length, 3);
      assert.equal(await page.locator(".station-list li").count(), 3);
      await page.locator("#station-list button[data-site]").nth(1).click();
      await page.locator("#site-detail").getByRole("heading", { name: "Станция 2" }).waitFor();
      assert.equal(await page.locator("#station-list button[data-site]").nth(1).getAttribute("aria-pressed"), "true");
      if (width >= 800) {
        await page.getByRole("button", { name: "Весь город" }).click();
        await page.getByRole("button", { name: "Сохранить для сравнения" }).click();
      } else {
        assert(!(await page.locator("#map-layers").getAttribute("open")));
        await page.locator("#map-layers summary").click();
        await page.getByLabel("Макросетка").check();
        await page.locator("#map-layers summary").click();
      }
      await page.evaluate(() => window.scrollTo(0, 0));
      await page.screenshot({ path: path.join(output, width + "x" + height + ".png"), animations: "disabled" });
      if (width === 1366) {
        const second = await analyze(page, 2, 800);
        assert.notEqual(second.metrics.additional_people, first.metrics.additional_people);
        assert(await page.locator("#comparison table").isVisible());
        const third = await analyze(page, 3, 500);
        assert.notEqual(third.metrics.additional_people, first.metrics.additional_people);
        await page.locator("#comparison").getByText(/одинаковые радиус/).waitFor();
        const downloadReady = page.waitForEvent("download");
        await page.getByRole("button", { name: "GeoJSON", exact: true }).click();
        const download = await downloadReady;
        assert.equal(download.suggestedFilename(), "metro-analysis.geojson");
        assert.equal(JSON.parse(await fs.readFile(await download.path(), "utf8")).features.length, 3);
        await page.route("**/api/analysis", (route) => route.fulfill({
          status: 400, contentType: "application/json", body: JSON.stringify({ error: "Проверка ошибки запроса" })
        }));
        await page.getByRole("button", { name: "Рассчитать", exact: true }).click();
        await page.getByRole("status").getByText("Проверка ошибки запроса").waitFor();
        assert.equal(await page.locator("#station-list li").count(), 3);
        await page.unroute("**/api/analysis");
        await page.locator("#advanced summary").click();
        await page.locator("#count").fill("30");
        await page.locator("#separation").fill("6000");
        await page.locator("#existing").fill("4000");
        const badReply = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/analysis");
        await page.getByRole("button", { name: "Рассчитать", exact: true }).click();
        const partial = await (await badReply).json();
        assert.equal(partial.status, "insufficient");
        await page.locator("#result-state").getByText(/максимум|Найдено допустимых/).waitFor();
      }
      assert.deepEqual(outside, []);
      assert.deepEqual(errors, []);
      console.log(width + "x" + height + " проверено без внешних запросов");
      await context.close();
    }
  } finally {
    await browser.close();
  }
}

run().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
