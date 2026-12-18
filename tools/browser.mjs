import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = fileURLToPath(new URL("../", import.meta.url));
const serverScript = fileURLToPath(new URL("./browser_server.py", import.meta.url));

async function startServer() {
  const child = spawn(process.env.PYTHON || "python", [serverScript], {
    cwd: root,
    stdio: ["pipe", "pipe", "inherit"]
  });
  child.stdin.on("error", () => {});
  const lines = createInterface({ input: child.stdout });
  try {
    const [line] = await Promise.race([
      once(lines, "line"),
      once(child, "exit").then(([code]) => {
        throw new Error(`The browser test server exited before starting (${code})`);
      })
    ]);
    return { process: child, ...JSON.parse(line) };
  } catch (error) {
    child.stdin.end();
    child.kill();
    throw error;
  } finally {
    lines.close();
  }
}

async function stopServer(server) {
  const child = server.process;
  if (child.exitCode !== null || child.signalCode !== null) return;
  const exited = once(child, "exit");
  child.stdin.end();
  const timer = setTimeout(() => child.kill("SIGTERM"), 15000);
  try {
    await exited;
  } finally {
    clearTimeout(timer);
  }
}

async function checkWidth(page, width, height) {
  await page.setViewportSize({ width, height });
  assert.ok(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1),
    `Unexpected horizontal overflow at ${width}px`
  );
}

async function preview(page) {
  const response = page.waitForResponse(r => r.url().endsWith("/ui/preview"));
  await page.locator("#preview-button").click();
  const result = await response;
  assert.equal(result.status(), 200);
  assert.match(result.headers()["content-type"], /^application\/pdf/);
  await page.locator("#preview-panel").waitFor({ state: "visible" });
}

async function checkFlow(page, origin, observations) {
  await page.goto(`${origin}/ui/`);
  await page.getByText("Noch keine Belege").waitFor();
  await checkWidth(page, 390, 844);
  await page.locator('a[href="/ui/new"]').first().click();
  await checkWidth(page, 320, 740);
  await page.setViewportSize({ width: 1366, height: 900 });

  await page.locator("#customer-name").fill("Müller & Töchter GmbH");
  await page.locator("#customer-street").fill("Beispielstraße 5");
  await page.locator("#customer-postal").fill("10115");
  await page.locator("#customer-city").fill("Berlin");
  await page.locator("#reference").fill("Projekt Atelier");
  const field = name => page.locator(`[data-line="${name}"]`).first();
  await field("description").fill("Softwareentwicklung");
  await field("quantity").fill("32");
  await field("price").fill("100,00");
  await page.locator("#add-line").click();
  await page.locator(".remove-line").last().click();
  await page.locator(".art-modern").click();
  await page.locator("#preview-button").click();
  await page.getByText(/Steuerkategorie wurde geändert/).waitFor();
  assert.equal(await field("description").inputValue(), "Softwareentwicklung");
  assert.ok(await page.locator("#preview-panel").isHidden());
  await preview(page);
  await page.locator("#reference").fill("Projekt Nord");
  assert.ok(await page.locator("#preview-panel").isHidden());
  await preview(page);

  await page.locator("#issue-button").click();
  await page.locator('#issue-form button[type="submit"]').click();
  await page.locator("#issue-error").waitFor({ state: "visible", timeout: 120000 });
  assert.equal(observations.issueKeys.length, 1);
  assert.ok(observations.savedId, observations.errors.join(", "));
  assert.deepEqual(await page.evaluate(() => Object.values(sessionStorage)), observations.issueKeys);
  await page.reload();
  await page.waitForURL(`${origin}/ui/invoices/${observations.savedId}`, { timeout: 30000 });
  assert.equal(await page.evaluate(() => sessionStorage.length), 0);
  assert.equal(observations.issueKeys.length, 1, "Reload must not reissue the invoice");
  assert.deepEqual(observations.statusKeys, [observations.issueKeys[0]]);
  assert.ok((await page.locator("main").innerText()).includes("3.808,00"));
  await checkWidth(page, 390, 844);
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.locator("a.brand").click();
  assert.equal(await page.locator("tbody tr").count(), 1, "Exactly one invoice must exist");
  await page.locator(`a[href="/ui/invoices/${observations.savedId}"]`).first().click();

  await page.locator('[data-open-dialog="cancel-dialog"]').click();
  await page.locator("#cancel-reason").fill("Auftrag aufgehoben");
  await page.locator('#cancel-form button[type="submit"]').click();
  await page.waitForURL(url => url.pathname.startsWith("/ui/invoices/") &&
    !url.pathname.endsWith(observations.savedId), { timeout: 120000 });
  assert.ok((await page.locator("main").innerText()).includes("3.808,00"));
  await page.locator("a.brand").click();
  assert.equal(await page.locator("tbody tr").count(), 2);
  await checkWidth(page, 390, 844);
  await page.locator('a[href="/ui/new"]').first().click();
  await page.locator('[data-mode="json"]').click();
  assert.ok(await page.locator("#form-fields").isHidden());
  assert.ok(await page.locator("#json-fields").isVisible());

  const payload = JSON.parse(await readFile(new URL("../examples/invoice.json", import.meta.url), "utf8"));
  delete payload.template;
  delete payload.payment_terms_days;
  payload.lines[0].quantity = "0";
  await page.locator("#json-input").fill(JSON.stringify(payload, null, 2));
  async function checkPositionError(label) {
    const invalid = page.waitForResponse(r => r.url().endsWith("/ui/preview"));
    await page.locator("#preview-button").click();
    assert.equal((await invalid).status(), 422);
    const error = page.locator("#editor-error");
    await error.waitFor({ state: "visible" });
    assert.match(await error.innerText(), label);
  }
  await checkPositionError(/Position 1 · Menge/);

  payload.lines[0].quantity = "32";
  payload.lines.push({ ...payload.lines[0], tax_category: "small_business" });
  await page.locator("#json-input").fill(JSON.stringify(payload, null, 2));
  await checkPositionError(/Position 2 · Steuerkategorie/);
  payload.lines[1] = { ...payload.lines[0], quantity: "0.0001", unit_net_cents: 1 };
  await page.locator("#json-input").fill(JSON.stringify(payload, null, 2));
  await checkPositionError(/Position 2/);
  await page.locator('[data-mode="form"]').click();
  assert.ok(await page.locator("#form-fields").isVisible());
  assert.ok(await page.locator("#json-fields").isHidden());
  assert.equal(await page.locator('input[name="template"]:checked').inputValue(), "classic");
  assert.equal(await page.locator("#terms").inputValue(), "");
  await checkPositionError(/Position 2/);
  await page.locator(".remove-line").last().click();
  await preview(page);
}

async function main() {
  const server = await startServer();
  let browser;
  try {
    browser = await chromium.launch({
      headless: true,
      ...(process.env.CHROMIUM_EXECUTABLE ? { executablePath: process.env.CHROMIUM_EXECUTABLE } : {})
    });
    const context = await browser.newContext({
      ignoreHTTPSErrors: true,
      locale: "de-DE",
      viewport: { width: 1366, height: 900 }
    });
    const errors = [];
    const observations = { issueKeys: [], statusKeys: [], savedId: null, redirects: [], errors };
    await context.route("**/*", async route => {
      const request = route.request();
      const url = new URL(request.url());
      if (url.origin !== server.origin || !url.pathname.startsWith("/ui/")) {
        await route.abort();
        return;
      }
      const headers = {
        ...request.headers(),
        "Remote-Sub": "browser",
        "X-UI-Proxy-Secret": server.secret
      };
      try {
        const response = await route.fetch({ headers, maxRedirects: 0, timeout: 120000 });
        if (response.status() >= 300 && response.status() < 400) {
          observations.redirects.push(url.pathname);
          await route.abort("blockedbyclient");
          return;
        }
        if (url.pathname === "/ui/new" && !observations.staleFormSent) {
          observations.staleFormSent = true;
          const body = (await response.text()).replace('data-tax-category="standard"', 'data-tax-category="small_business"');
          await route.fulfill({ response, body });
          return;
        }
        if (url.pathname === "/ui/issue") {
          observations.issueKeys.push(headers["idempotency-key"]);
          const invoice = await response.json();
          assert.equal(response.status(), 200, `Unexpected invoice status: ${invoice.status}`);
          assert.equal(invoice.status, "issued");
          observations.savedId = invoice.id;
          await route.fulfill({
            status: 502,
            json: { code: "temporary_failure", message: "Die Verbindung wurde unterbrochen." }
          });
          return;
        }
        if (url.pathname === "/ui/issue/status") observations.statusKeys.push(headers["idempotency-key"]);
        await route.fulfill({ response });
      } catch (error) {
        errors.push(error.message);
        await route.abort();
      }
    });
    const page = await context.newPage();
    page.setDefaultTimeout(15000);
    page.on("pageerror", error => errors.push(error.message));
    await checkFlow(page, server.origin, observations);
    const blocked = await page.evaluate(() => fetch("/ui/new/").then(() => false, () => true));
    assert.ok(blocked, "Proxy redirects must not be followed");
    assert.deepEqual(observations.redirects, ["/ui/new/"]);
    assert.ok(observations.issueKeys[0]);
    assert.deepEqual(errors, []);
    console.log("Browser checks passed");
  } finally {
    try {
      if (browser) await browser.close();
    } finally {
      await stopServer(server);
    }
  }
}

main().catch(error => {
  console.error(error.message);
  process.exitCode = 1;
});
