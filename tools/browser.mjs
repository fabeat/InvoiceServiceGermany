import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { readFile } from "node:fs/promises";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

const root = fileURLToPath(new URL("../", import.meta.url));
const serverScript = fileURLToPath(new URL("./browser_server.py", import.meta.url));
const lineDetails = "Analyse der Anforderungen\nUmsetzung & Prüfung <Entwurf>";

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
  // A server-rendered entry can be visible before the reload has applied its stylesheet.
  await page.waitForLoadState("load");
  await page.setViewportSize({ width, height });
  const layout = await page.evaluate(() => ({
    viewport: window.innerWidth,
    content: document.documentElement.scrollWidth
  }));
  assert.equal(layout.viewport, width);
  assert.ok(layout.content <= width + 1, `Unexpected content width of ${layout.content}px at ${width}px`);
}

async function preview(page) {
  const response = page.waitForResponse(r => r.url().endsWith("/ui/preview"));
  await page.locator("#preview-button").click();
  const result = await response;
  assert.equal(result.status(), 200);
  assert.match(result.headers()["content-type"], /^application\/pdf/);
  await page.locator("#preview-panel").waitFor({ state: "visible" });
  return result.request().postDataJSON();
}

function syntheticPdf(text, padding = 0) {
  const stream = `BT /F1 12 Tf 72 720 Td (${text}) Tj ET\n`;
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    `<< /Length ${Buffer.byteLength(stream)} >>\nstream\n${stream}endstream`
  ];
  let pdf = "%PDF-1.4\n";
  pdf += "% synthetic padding\n".repeat(padding);
  const offsets = [0];
  for (const [index, object] of objects.entries()) {
    offsets.push(Buffer.byteLength(pdf));
    pdf += `${index + 1} 0 obj\n${object}\nendobj\n`;
  }
  const xref = Buffer.byteLength(pdf);
  pdf += `xref\n0 ${offsets.length}\n0000000000 65535 f \n`;
  for (const offset of offsets.slice(1)) pdf += `${String(offset).padStart(10, "0")} 00000 n \n`;
  pdf += `trailer\n<< /Size ${offsets.length} /Root 1 0 R >>\nstartxref\n${xref}\n%%EOF\n`;
  return Buffer.from(pdf);
}

// A small synthetic HEIC image generated locally for the attachment checks.
// HEIC is also a HEIF container, so the same fixture exercises both filename formats.
const syntheticHeic = Buffer.from(
  "AAAAHGZ0eXBoZWljAAAAAG1pZjFoZWljbWlhZgAAAVdtZXRhAAAAAAAAACFoZGxyAAAAAAAAAABwaWN0AAAAAAAAAAAAAAAAAAAAACJpbG9jAAAAAERAAAEAAQAAAAABewABAAAAAAAAAQMAAAAjaWluZgAAAAAAAQAAABVpbmZlAgAAAAABAABodmMxAAAAAA5waXRtAAAAAAABAAAA12lwcnAAAAC4aXBjbwAAAHlodmNDAQNwAAAAkAAAAAAAP/AA/P34+AAADwNgAAEAGEABDAH//wNwAAADAJAAAAMAAAMAP7oCQGEAAQAsQgEBA3AAAAMAkAAAAwAAAwA/oAUCAWllupJKa5uAhoMCAAADADIAAAMAAhBiAAEAB0QBwXKwYkAAAAATY29scm5jbHgAAQANAAaAAAAAFGlzcGUAAAAAAAACgAAAAWgAAAAQcGl4aQAAAAADCAgIAAAAF2lwbWEAAAAAAAAAAQABBIECAwQAAAELbWRhdAAAAP8oAa8GMxtY33GoWvz9N/qmT/kfLXP//PfqrxCY+7ydWrzbibgWcOAAAAMAAAMAAAMAAAMAAAMAAAMAAAMAAIuAGW4FnOsAAAMAAAMAAAMAAAMAAAMAAAMAAAMAAAMAAAMAAAsoAAADAM4AAAMAAAMAAAMAAAMAAAMAAAMAAAMAAAMAAaMAABOAAAADAAADAAADAAADAAADAAADAAADAADlgAAAXIAAAAMAAAMAAAMAAAMAAAMAAAMAAAMBYwCmTffXR+seqAAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAAAwAALKA=",
  "base64"
);

function checkMultipart(request, upload, expected) {
  assert.match(request.headers()["content-type"], /^multipart\/form-data; boundary=/);
  assert.ok(request.headers()["x-csrf-token"]);
  const payload = JSON.parse(upload.invoice);
  assert.equal(payload.attachments.length, expected.length);
  assert.equal(upload.files.length, expected.length);
  const ids = payload.attachments.map(attachment => attachment.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const [index, attachment] of payload.attachments.entries()) {
    const wanted = expected[index];
    const file = upload.files[index];
    assert.match(attachment.id, /^[A-Za-z0-9_-]{1,40}$/);
    assert.deepEqual(attachment, {
      id: attachment.id, filename: wanted.name, description: wanted.description ?? null,
      ...(wanted.strip ? { strip_metadata: true } : {})
    });
    assert.equal(file.id, attachment.id);
    assert.equal(file.name, wanted.name);
    assert.equal(file.type, wanted.type);
    assert.deepEqual(Buffer.from(file.bytes), wanted.buffer);
  }
  return payload;
}

async function checkAttachmentStatus(response, step) {
  if (response.status() === 200) return;
  const problem = await response.json().catch(() => ({}));
  const code = typeof problem.code === "string" && /^[a-z_]{1,64}$/.test(problem.code) ? problem.code : "unbekannt";
  assert.fail(`${step} fehlgeschlagen: HTTP ${response.status()} (Code: ${code})`);
}

async function checkAttachments(page, origin, observations) {
  const uploads = observations.attachmentUploads;
  await page.exposeFunction("captureInvoiceUpload", upload => uploads.push(upload));
  await checkWidth(page, 1366, 900);
  await page.goto(`${origin}/ui/new`);
  await page.evaluate(() => {
    const fetchOriginal = window.fetch.bind(window);
    window.fetch = async (url, options) => {
      if (options?.body instanceof FormData) {
        const form = options.body;
        const files = [];
        for (const [id, file] of form.entries()) {
          if (id !== "invoice") {
            files.push({ id, name: file.name, type: file.type, bytes: Array.from(new Uint8Array(await file.arrayBuffer())) });
          }
        }
        // Preserve the browser's exact multipart encoding for the controlled route.
        const request = new Request(url, options);
        const body = Array.from(new Uint8Array(await request.clone().arrayBuffer()));
        await window.captureInvoiceUpload({ invoice: form.get("invoice"), files, body });
        return fetchOriginal(request);
      }
      return fetchOriginal(url, options);
    };
  });
  const imageData = await page.evaluate(() => {
    const canvas = document.createElement("canvas");
    canvas.width = 32;
    canvas.height = 24;
    const context = canvas.getContext("2d");
    context.fillStyle = "#12675e";
    context.fillRect(4, 4, 24, 16);
    return ["image/jpeg", "image/png"].map(type => canvas.toDataURL(type).split(",")[1]);
  });
  const pdf = { name: "Reisekosten.pdf", type: "application/pdf", buffer: syntheticPdf("Reisekosten Beispiel") };
  const jpeg = { name: "Foto.JPEG", type: "image/jpeg", buffer: Buffer.from(imageData[0], "base64") };
  const png = { name: "Skizze.png", type: "image/png", buffer: Buffer.from(imageData[1], "base64") };
  const heic = { name: "Hotel.heic", type: "image/heic", buffer: syntheticHeic };
  const heif = { name: "Beleg.heif", type: "image/heif", buffer: syntheticHeic };
  // Supply an inaccurate browser MIME type to check that the upload uses the extension.
  const inputFile = file => ({ name: file.name, mimeType: "application/octet-stream", buffer: file.buffer });
  const selectFiles = files => page.locator("#attachment-input").setInputFiles(files.map(inputFile));
  const selectedNames = () => page.locator(".attachment-name").allTextContents();
  const removeFile = name => page.getByRole("button", { name: `${name} entfernen`, exact: true }).click();
  const attachmentError = page.locator("#attachment-error");
  await selectFiles([
    { ...heic, name: "Straße.heic" }, { ...jpeg, name: "Strasse.jpg" }, { ...pdf, name: "Weiter.pdf" }
  ]);
  assert.deepEqual(await selectedNames(), ["Straße.heic", "Weiter.pdf"]);
  assert.match(await attachmentError.innerText(), /Ausgabedateiname „Strasse.jpg“ ist bereits durch „Straße.heic“ belegt/);
  await removeFile("Straße.heic");
  await selectFiles([{ ...jpeg, name: "Strasse.jpg" }]);
  assert.deepEqual(await selectedNames(), ["Weiter.pdf", "Strasse.jpg"]);
  assert.ok(await attachmentError.isHidden());
  await removeFile("Weiter.pdf");
  await removeFile("Strasse.jpg");

  await selectFiles([{ ...pdf, name: "Straße.pdf" }, { ...pdf, name: "STRASSE.pdf" }]);
  assert.deepEqual(await selectedNames(), ["Straße.pdf"]);
  assert.match(await attachmentError.innerText(), /Ausgabedateiname „STRASSE.pdf“ ist bereits durch „Straße.pdf“ belegt/);
  await removeFile("Straße.pdf");
  await selectFiles([{ ...pdf, name: "STRASSE.pdf" }]);
  assert.deepEqual(await selectedNames(), ["STRASSE.pdf"]);
  await removeFile("STRASSE.pdf");

  // Full case folding also expands ligatures and handles supplementary characters.
  await selectFiles([
    { ...pdf, name: "ﬃ.pdf" }, { ...pdf, name: "ffi.pdf" },
    { ...pdf, name: "𐐀.pdf" }, { ...pdf, name: "𐐨.pdf" }
  ]);
  assert.deepEqual(await selectedNames(), ["ﬃ.pdf", "𐐀.pdf"]);
  assert.match(await attachmentError.innerText(), /„ffi.pdf“ ist bereits durch „ﬃ.pdf“ belegt/);
  assert.match(await attachmentError.innerText(), /„𐐨.pdf“ ist bereits durch „𐐀.pdf“ belegt/);
  await removeFile("ﬃ.pdf");
  await removeFile("𐐀.pdf");
  assert.deepEqual(await selectedNames(), []);
  assert.equal(uploads.length, 0);

  await page.locator('[data-mode="json"]').click();
  const invoice = JSON.parse(await readFile(new URL("../examples/invoice.json", import.meta.url), "utf8"));
  await page.locator("#json-input").fill(JSON.stringify(invoice, null, 2));
  await page.locator("#attachment-input").setInputFiles([pdf, jpeg, png, heic, heif].map(inputFile));
  assert.equal(await page.locator(".attachment-item").count(), 5);
  assert.equal(await page.locator(".strip-metadata:visible").count(), 2);
  assert.equal(await page.locator(".strip-metadata:checked").count(), 0);
  assert.match(await page.locator(".attachment-item").nth(3).innerText(), /Hotel.jpg ohne Quellmetadaten/);
  assert.match(await page.locator(".attachment-item").nth(4).innerText(), /Beleg.jpg ohne Quellmetadaten/);
  await page.locator("#attachment-input").setInputFiles(inputFile({ ...jpeg, name: "Hotel.jpg" }));
  await page.getByText(/Ausgabedateiname „Hotel.jpg“ ist bereits durch „Hotel.heic“ belegt/).waitFor();
  await page.locator("#attachment-input").setInputFiles(inputFile({ ...pdf, name: "Sechster.pdf" }));
  await page.getByText(/höchstens 5 Dateien/).waitFor();
  await page.locator(".attachment-description").first().fill("x".repeat(161));
  await page.locator("#preview-button").click();
  await page.locator("#editor-error").waitFor();
  assert.match(await page.locator(".attachment-description").first().evaluate(input => input.validationMessage), /160 Zeichen/);
  await page.locator(".attachment-description").first().fill("Bahnfahrt nach Berlin");
  await page.locator(".strip-metadata:visible").nth(0).check();
  await page.getByRole("button", { name: "Foto.JPEG nach oben verschieben" }).click();
  await page.getByRole("button", { name: "Foto.JPEG nach unten verschieben" }).click();
  await page.locator('[data-mode="form"]').click();
  assert.equal(await page.locator(".attachment-description").first().inputValue(), "Bahnfahrt nach Berlin");
  await page.locator('[data-mode="json"]').click();
  const json = JSON.parse(await page.locator("#json-input").inputValue());
  assert.ok(!Object.hasOwn(json, "attachments"));
  await page.locator("#json-input").fill(JSON.stringify({ ...json, attachments: [] }));
  await page.locator("#preview-button").click();
  await page.getByText(/Bitte verwalten Sie Anlagen über die Dateiauswahl/).waitFor();
  await page.locator("#json-input").fill(JSON.stringify(json, null, 2));
  const expected = [{ ...pdf, description: "Bahnfahrt nach Berlin" }, { ...jpeg, strip: true }, png, heic, heif];
  async function attachmentPreview() {
    const response = page.waitForResponse(r => r.url().endsWith("/ui/preview"));
    await page.locator("#preview-button").click();
    const result = await response;
    await checkAttachmentStatus(result, "Anlagenvorschau");
    const payload = checkMultipart(result.request(), uploads.at(-1), expected);
    await page.locator("#preview-attachments").waitFor();
    assert.match(await page.locator("#preview-attachments").innerText(), /Hotel.jpg/);
    return payload;
  }
  await attachmentPreview();
  await checkWidth(page, 390, 844);
  await page.locator("#preview-back").click();
  await page.getByRole("button", { name: "Hotel.heic nach oben verschieben" }).click();
  [expected[2], expected[3]] = [expected[3], expected[2]];
  await checkWidth(page, 1366, 900);
  const previewPayload = await attachmentPreview();
  await page.locator(".strip-metadata:visible").nth(1).check();
  expected[3] = { ...png, strip: true };
  assert.ok(await page.locator("#preview-panel").isHidden());
  const finalPayload = await attachmentPreview();
  assert.notDeepEqual(finalPayload.attachments, previewPayload.attachments);
  await page.locator("#issue-button").click();
  const issuing = page.waitForResponse(r => r.url().endsWith("/ui/issue"));
  await page.locator('#issue-form button[type="submit"]').click();
  const issued = await issuing;
  await checkAttachmentStatus(issued, "Ausstellung mit Anlagen");
  assert.deepEqual(checkMultipart(issued.request(), uploads.at(-1), expected), finalPayload);
  assert.equal(uploads.length, 4);
  const invoiceId = observations.attachmentIssuedId;
  assert.ok(invoiceId, observations.errors.join(", "));
  await page.waitForURL(`${origin}/ui/invoices/${invoiceId}`);
  assert.equal(await page.locator("#invoice-id").inputValue(), invoiceId);
  const links = page.locator(`a[href^="/ui/invoices/${invoiceId}/attachments/"]`);
  assert.equal(await links.count(), 5);
  const outputNames = ["Reisekosten.pdf", "Foto.JPEG", "Hotel.jpg", "Skizze.png", "Beleg.jpg"];
  for (const [index, name] of outputNames.entries()) {
    const link = links.nth(index);
    assert.equal(await link.getAttribute("download"), name);
    const download = await link.evaluate(async anchor => {
      const response = await fetch(anchor.href, { cache: "no-store", redirect: "error" });
      return {
        status: response.status,
        contentType: response.headers.get("content-type"),
        disposition: response.headers.get("content-disposition"),
        bytes: Array.from(new Uint8Array(await response.arrayBuffer()))
      };
    });
    assert.equal(download.status, 200);
    assert.match(download.contentType, index === 0 ? /^application\/pdf/ : index === 3 ? /^image\/png/ : /^image\/jpeg/);
    assert.match(download.disposition, /^attachment;/i);
    if (index === 0) assert.deepEqual(Buffer.from(download.bytes), pdf.buffer);
    if (index === 3) assert.deepEqual(Buffer.from(download.bytes).subarray(0, 8), png.buffer.subarray(0, 8));
    if ([1, 2, 4].includes(index)) assert.deepEqual(Buffer.from(download.bytes).subarray(0, 2), Buffer.from([0xff, 0xd8]));
  }
  assert.equal(await page.locator("#stored-attachments-title").textContent(), "Anlagen");
}

async function setTaxCategory(page, origin, category) {
  const settings = await page.context().newPage();
  try {
    await settings.goto(`${origin}/ui/issuer`);
    await settings.locator("#issuer-category").selectOption(category);
    await settings.locator('#issuer-form button[type="submit"]').click();
    await settings.getByText("Profil gespeichert.").waitFor();
  } finally {
    await settings.close();
  }
}

async function checkStaleIssue(page, code, label) {
  await page.locator("#issue-button").click();
  const response = page.waitForResponse(r => r.url().endsWith("/ui/issue"));
  await page.locator('#issue-form button[type="submit"]').click();
  const result = await response;
  assert.equal(result.status(), 422);
  const problem = await result.json();
  assert.equal(problem.code, code);
  assert.match(problem.request_id, /^[a-f0-9]{32}$/);
  const error = page.locator("#editor-error");
  await error.waitFor({ state: "visible" });
  const message = await error.innerText();
  assert.match(message, label);
  assert.ok(message.includes(`Code: ${code}`));
  assert.ok(message.includes(`Vorgangs-ID: ${problem.request_id}`));
  assert.match(message, /eine neue Vorschau/);
  assert.ok(await page.locator("#issue-dialog").isHidden());
  assert.ok(await page.locator("#preview-panel").isHidden());
  assert.equal(await page.evaluate(() => sessionStorage.length), 0);
}

const longDomain = ["a".repeat(62), "b".repeat(62), "c".repeat(62), "d".repeat(60), "com"].join(".");

async function checkOversizedInput(page, selector, text) {
  const field = page.locator(selector);
  const original = await field.inputValue();
  await field.fill("");
  await field.focus();
  await page.keyboard.insertText(text);
  assert.equal(await field.inputValue(), text);
  assert.ok(await field.evaluate(input => input.validity.customError));
  const submitted = [];
  const track = request => {
    if (request.method() === "POST") submitted.push(request.url());
  };
  page.on("request", track);
  await field.evaluate(input => input.form.requestSubmit());
  assert.equal(await field.inputValue(), text);
  await field.fill(original);
  page.off("request", track);
  assert.deepEqual(submitted, []);
  assert.ok(await field.evaluate(input => !input.validity.customError));
}

async function checkArchiveCancel(page) {
  const form = page.locator("#archive-form");
  const mode = page.locator("#archive-mode");
  const save = form.locator('button[type="submit"]');
  const version = await form.getAttribute("data-version");
  const versionText = await page.locator("#archive-version").innerText();
  const dialogs = [];
  const posts = [];
  const navigations = [];
  const dismiss = async dialog => {
    dialogs.push({ type: dialog.type(), message: dialog.message() });
    await dialog.dismiss();
  };
  const trackRequest = request => {
    if (request.method() === "POST") posts.push(request.url());
  };
  const trackNavigation = frame => {
    if (frame === page.mainFrame()) navigations.push(frame.url());
  };
  try {
    // Reproduce the rendered options after the encrypted target becomes unavailable.
    await form.evaluate(element => {
      const select = element.querySelector("#archive-mode");
      const encrypted = new Option("S3 · verschlüsselt (nicht verfügbar)", "s3");
      encrypted.disabled = true;
      select.add(encrypted);
      select.add(new Option("S3 · unverschlüsselt", "s3-plaintext"));
      element.dataset.encrypted = "true";
      element.dataset.s3PlaintextAvailable = "true";
      element.dataset.locked = "false";
      select.value = "s3";
      select.dispatchEvent(new Event("change", { bubbles: true }));
    });
    assert.equal(await mode.inputValue(), "s3");
    assert.ok(await save.isDisabled());
    page.on("dialog", dismiss);
    page.on("request", trackRequest);
    page.on("framenavigated", trackNavigation);
    await mode.selectOption("s3-plaintext");
    assert.ok(await save.isEnabled());
    await save.click();
    assert.equal(dialogs.length, 1);
    assert.equal(dialogs[0].type, "confirm");
    assert.match(dialogs[0].message, /ohne clientseitige Verschlüsselung/);
    assert.equal(await mode.inputValue(), "s3");
    assert.ok(await mode.locator('option[value="s3"]').isDisabled());
    assert.ok(await save.isDisabled());
    assert.equal(await form.getAttribute("data-version"), version);
    assert.equal(await page.locator("#archive-version").innerText(), versionText);
    await mode.selectOption("s3-plaintext");
    assert.ok(await save.isEnabled());
    assert.deepEqual(posts, []);
    assert.deepEqual(navigations, []);
  } finally {
    page.off("dialog", dismiss);
    page.off("request", trackRequest);
    page.off("framenavigated", trackNavigation);
    await page.reload();
  }
}

async function checkSmtp(page) {
  await page.locator('a[href="/ui/smtp"]').click();
  await page.waitForLoadState("load");
  await checkWidth(page, 320, 740);
  assert.equal(await page.locator("#smtp-mode").inputValue(), "disabled");
  await page.locator("#smtp-mode").selectOption("company");
  await page.locator("#smtp-host").fill("smtp.example.invalid");
  await page.locator("#smtp-username").fill("browser");
  await page.locator("#smtp-password").fill("synthetic-browser-only");
  await page.locator("#smtp-sender").fill("rechnung@example.invalid");
  await page.locator("#smtp-sender-name").fill("Beispiel GmbH");
  const mode = page.locator("#smtp-mode");
  const removal = page.locator("#smtp-confirm-removal");
  const save = page.locator('#smtp-form button[type="submit"]');
  let posts = 0;
  function countPosts(request) {
    if (request.method() === "POST" && request.url().endsWith("/ui/smtp")) posts++;
  }
  page.on("request", countPosts);
  await checkOversizedInput(page, "#smtp-host", `x${longDomain}`);
  await checkOversizedInput(page, "#smtp-sender", `a@${longDomain}`);
  await checkOversizedInput(page, "#smtp-sender", `sender@example.org${" ".repeat(255)}`);
  await checkOversizedInput(page, "#smtp-password", "p".repeat(1025));
  await checkOversizedInput(page, "#smtp-username", "u".repeat(255));
  await checkOversizedInput(page, "#smtp-sender-name", "😀".repeat(121));
  const name = page.locator("#smtp-sender-name");
  await name.fill("😀".repeat(120));
  assert.ok(await name.evaluate(input => input.checkValidity()));
  await name.fill("Beispiel GmbH");
  assert.equal(posts, 0);
  await save.click();
  await page.getByText("Einstellungen gespeichert.").waitFor();
  assert.equal(await page.locator("#smtp-password").inputValue(), "");
  for (const target of ["global", "disabled"]) {
    await mode.selectOption(target);
    assert.ok(await removal.isVisible());
    assert.ok(await removal.evaluate(input => input.validity.valueMissing));
    await removal.evaluate(input => input.form.requestSubmit());
    assert.equal(posts, 1);
    await removal.check();
    await checkWidth(page, 320, 740);
  }
  await mode.selectOption("company");
  assert.ok(await removal.isHidden());
  const password = page.locator("#smtp-password");
  await password.fill("p".repeat(1025));
  await mode.selectOption("disabled");
  await mode.selectOption("company");
  assert.equal(await password.inputValue(), "");
  assert.ok(await password.evaluate(input => input.checkValidity()));
  page.off("request", countPosts);
  await page.reload();
  assert.equal(await page.locator("#smtp-mode").inputValue(), "company");
  assert.equal(await page.locator("#smtp-host").inputValue(), "smtp.example.invalid");
  assert.ok(!(await page.content()).includes("synthetic-browser-only"));
  await checkWidth(page, 320, 740);
}

async function checkIssuer(page, origin) {
  await page.goto(`${origin}/ui/`);
  await page.locator('a[href="/ui/issuer"]').click();
  await page.waitForLoadState("load");
  await checkWidth(page, 320, 740);
  const stale = await page.context().newPage();
  try {
    await stale.goto(page.url());
    await stale.locator("#issuer-name").fill("Änderung im zweiten Tab");
    await page.locator("#issuer-iban").fill("DE00000000000000000000");
    await page.locator('#issuer-form button[type="submit"]').click();
    const error = page.locator('#issuer-form [role="alert"]');
    await error.waitFor();
    assert.match(await error.innerText(), /IBAN .*invalid_issuer .*Vorgangs-ID/);
    await page.getByRole("heading", { name: "Zahlungsdaten", exact: true }).waitFor();
    await page.locator("#issuer-iban").fill("DE36 0000 0000 0000 0000 00");
    await page.locator("#issuer-bic").fill("testdeffxxx");
    await page.locator("#issuer-bank-name").fill("  Beispielbank  ");
    await page.locator("#issuer-name").fill("Büro Nord & Süd");
    const prefix = page.locator("#issuer-prefix");
    assert.equal(await prefix.inputValue(), "RE");
    await prefix.fill("FG-RE");
    assert.match(await page.locator("#issuer-prefix-number").innerText(), /^FG-RE-\d{4}-000001$/);
    await page.locator(".art-minimal").click();
    const color = page.locator("#issuer-template-color");
    const hex = page.locator("#issuer-template-accent");
    await color.fill("#a42c19");
    assert.equal((await hex.inputValue()).toLowerCase(), "#a42c19");
    await page.locator("#issuer-template-reset").click();
    assert.notEqual(await color.inputValue(), "#a42c19");
    await hex.fill("#ggg");
    assert.equal(await hex.evaluate(input => input.checkValidity()), false);
    await hex.fill("#3652AC");
    assert.equal(await color.inputValue(), "#3652ac");
    await page.locator('#issuer-form button[type="submit"]').click();
    await page.getByText("Profil gespeichert.").waitFor();
    assert.equal(await page.locator("#issuer-version").innerText(), "2");
    assert.equal(await page.locator(".issuer-text strong").innerText(), "Büro Nord & Süd");

    await stale.locator('#issuer-form button[type="submit"]').click();
    await stale.locator("#issuer-conflict").waitFor();
    assert.equal(await stale.locator("#issuer-name").inputValue(), "Änderung im zweiten Tab");
    assert.ok(await stale.locator('#issuer-form button[type="submit"]').isDisabled());
    assert.ok(await stale.locator("#logo-form button").isDisabled());
  } finally {
    await stale.close();
  }
  await checkWidth(page, 1366, 900);
  await page.locator("#issuer-city").fill("Ungespeicherte Eingabe");
  async function upload(buffer) {
    await page.locator("#issuer-logo").setInputFiles({ name: "logo.png", mimeType: "image/png", buffer });
    await page.locator("#logo-form button").click();
  }
  await upload(Buffer.from("invalid"));
  await page.locator('#logo-form [role="alert"]').waitFor();
  assert.equal(await page.locator("#issuer-version").innerText(), "2");
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAABwAAAAOCAIAAACzcetTAAAAJUlEQVR4nGNkaGhgoDZgorqJDKOGMoyGKbUBE9VNZBg1lIEGAADpdgEcVdHgcwAAAABJRU5ErkJggg==", "base64");
  await upload(png);
  await page.getByText("Logo gespeichert.").waitFor();
  assert.equal(await page.locator("#issuer-city").inputValue(), "Ungespeicherte Eingabe");
  assert.equal(await page.locator("#issuer-version").innerText(), "3");
  await page.reload();
  assert.equal(await page.locator("#issuer-city").inputValue(), "Hamburg");
  assert.equal(await page.locator("#issuer-prefix").inputValue(), "FG-RE");
  assert.ok(await page.locator("#issuer-template-minimal").isChecked());
  assert.equal(await page.locator("#issuer-template-color").inputValue(), "#3652ac");
  assert.equal(await page.locator("#issuer-iban").inputValue(), "DE36000000000000000000");
  assert.equal(await page.locator("#issuer-bic").inputValue(), "TESTDEFFXXX");
  assert.equal(await page.locator("#issuer-bank-name").inputValue(), "Beispielbank");
  assert.equal(await page.locator("#logo-status").innerText(), "Logo hinterlegt");
  assert.equal(await page.evaluate(() => sessionStorage.length + localStorage.length), 0);
}

async function checkPreviewLayout(page) {
  const panel = page.locator("#preview-panel");
  const form = page.locator("#invoice-form");
  const input = page.locator('[data-line="description"]').first();
  const description = "Änderungen an der Software · ".repeat(5).trim();
  await input.fill(description);
  const details = page.locator('[data-line="details"]').first();
  await details.fill("A\uFEFFB");
  assert.equal(await details.inputValue(), "A\uFEFFB");
  assert.match(await details.evaluate(input => input.validationMessage), /Steuerzeichen/);
  await details.fill("");
  await details.focus();
  await page.keyboard.insertText("😀".repeat(251));
  assert.equal(await details.inputValue(), "😀".repeat(251));
  assert.equal(await details.evaluate(input => input.validationMessage), "");
  await details.selectText();
  await page.keyboard.insertText("😀".repeat(501));
  assert.equal(await details.inputValue(), "😀".repeat(501));
  assert.match(await details.evaluate(input => input.validationMessage), /500 Zeichen/);
  await page.locator("#preview-button").click();
  await page.locator("#editor-error").waitFor({ state: "visible" });
  assert.equal(await details.getAttribute("aria-invalid"), "true");
  await details.fill(Array(9).fill("Zeile").join("\n"));
  await page.locator("#preview-button").click();
  await page.locator("#editor-error").waitFor({ state: "visible" });
  assert.equal(await details.getAttribute("aria-invalid"), "true");
  assert.match(await details.evaluate(input => input.validationMessage), /8 Zeilen/);
  await details.fill("   ");
  await page.locator('[data-mode="json"]').click();
  assert.ok(!Object.hasOwn(JSON.parse(await page.locator("#json-input").inputValue()).lines[0], "details"));
  await page.locator('[data-mode="form"]').click();
  await details.fill(lineDetails);
  await page.locator("#template-color").fill("#862852");
  await page.locator('[data-mode="json"]').click();
  await page.locator("#json-fields").waitFor();
  const json = JSON.parse(await page.locator("#json-input").inputValue());
  assert.equal(json.template.accent, "#862852");
  assert.equal(json.lines[0].details, lineDetails);
  const invalidJson = JSON.stringify({ ...json, lines: [{ ...json.lines[0], details: `${"x".repeat(500)} ` }] });
  await page.locator("#json-input").fill(invalidJson);
  await page.locator('[data-mode="form"]').click();
  assert.ok(await page.locator("#json-fields").isVisible());
  assert.equal(await page.locator("#json-input").inputValue(), invalidJson);
  await page.locator("#json-input").fill(JSON.stringify(json, null, 2));
  await page.locator('[data-mode="form"]').click();
  await page.locator("#form-fields").waitFor();
  assert.equal(await page.locator("#template-accent").inputValue(), "#862852");
  assert.equal(await details.inputValue(), lineDetails);
  const payload = await preview(page);
  assert.equal(payload.lines[0].details, lineDetails);
  await checkWidth(page, 1366, 900);
  const inline = await page.evaluate(() => navigator.pdfViewerEnabled !== false);
  assert.equal(await page.locator("#preview-frame").isVisible(), inline);
  assert.equal(await page.locator("#preview-fallback").isVisible(), !inline);
  const left = await form.boundingBox();
  const right = await panel.boundingBox();
  assert.ok(left && right && left.x + left.width <= right.x && right.width > 400);
  assert.ok(await page.locator("#preview-back").isHidden());
  for (const width of [390, 320]) {
    await checkWidth(page, width, 844);
    assert.ok(await form.isHidden());
    assert.ok(await page.locator("#preview-open").isVisible());
    assert.match(await page.locator("#preview-open").getAttribute("href"), /^blob:/);
    await page.locator("#preview-back").click();
    assert.ok(await panel.isHidden());
    assert.equal(await input.inputValue(), description);
    assert.equal(await details.inputValue(), lineDetails);
    assert.equal(await page.locator("#preview-open").getAttribute("href"), null);
    await preview(page);
  }
  await checkWidth(page, 1366, 900);
  await input.fill("Softwareentwicklung");
  assert.ok(await panel.isHidden());
}

async function checkFlow(page, origin, observations) {
  await page.goto(`${origin}/ui/`);
  await page.getByText("Noch keine Belege").waitFor();
  await checkWidth(page, 390, 844);
  await page.locator('a[href="/ui/new"]').first().click();
  await page.waitForLoadState("load");
  await checkWidth(page, 320, 740);
  await page.setViewportSize({ width: 1366, height: 900 });

  await page.locator("#customer-name").fill("Müller & Töchter GmbH");
  await page.locator("#customer-street").fill("Beispielstraße 5");
  await page.locator("#customer-postal").fill("10115");
  await page.locator("#customer-city").fill("Berlin");
  await page.locator("#reference").fill("Projekt Atelier");
  const field = name => page.locator(`[data-line="${name}"]`).first();
  await field("description").fill("Softwareentwicklung");
  assert.doesNotMatch(await field("tax_rate_mode").innerText(), /2020/);
  assert.match(await field("tax_rate_mode").innerText(), /Regelsatz · 19 %/);
  await field("quantity").fill("32");
  await field("price").fill("100,00");
  await page.locator("#add-line").press("Enter");
  assert.ok(await page.locator('[data-line="description"]').last().evaluate(input => input === document.activeElement));
  await page.locator(".remove-line").last().click();
  assert.ok(await page.locator("#template-minimal").isChecked());
  assert.equal(await page.locator("#template-color").inputValue(), "#3652ac");
  await page.locator('[data-mode="json"]').click();
  const inherited = JSON.parse(await page.locator("#json-input").inputValue());
  assert.equal(Object.hasOwn(inherited, "template"), false);
  await page.locator('[data-mode="form"]').click();
  await page.locator("#invoice-design summary").click();
  await checkWidth(page, 320, 740);
  await checkWidth(page, 1366, 900);
  await page.locator(".art-modern").click();
  await page.locator("#preview-button").click();
  await page.getByText(/Steuerkategorie wurde geändert/).waitFor();
  assert.equal(await field("description").inputValue(), "Softwareentwicklung");
  assert.ok(await page.locator("#preview-panel").isHidden());
  await page.locator(".art-plain").click();
  await checkPreviewLayout(page);
  assert.equal(await page.locator('input[name="template"]:checked').inputValue(), "plain");
  await preview(page);
  await page.locator("#reference").fill("Projekt Nord");
  assert.ok(await page.locator("#preview-panel").isHidden());
  await preview(page);

  assert.ok(await page.locator("#form-fields").isVisible());
  await setTaxCategory(page, origin, "small_business");
  await checkStaleIssue(page, "invalid_lines", /Position 1 · Steuerkategorie/);
  assert.equal(await page.locator("#reference").inputValue(), "Projekt Nord");
  assert.equal(await field("description").inputValue(), "Softwareentwicklung");
  assert.equal(await field("details").inputValue(), lineDetails);
  assert.equal(await field("quantity").inputValue(), "32");
  assert.equal(await field("price").inputValue(), "100,00");
  assert.equal(observations.validationIssueKeys.length, 1);
  assert.equal(observations.issueKeys.length, 0);

  await page.locator('[data-mode="json"]').click();
  const smallBusinessInput = JSON.parse(await page.locator("#json-input").inputValue());
  assert.ok(smallBusinessInput.lines.every(line => line.tax_category === "small_business"));
  assert.equal(smallBusinessInput.external_reference, "Projekt Nord");
  assert.equal(smallBusinessInput.lines[0].description, "Softwareentwicklung");
  assert.equal(smallBusinessInput.lines[0].details, lineDetails);
  const changedJson = { ...smallBusinessInput };
  changedJson.service_period = { start: "2020-06-30", end: "2020-07-01" };
  const smallBusinessPeriodJson = JSON.stringify(changedJson, null, 2);
  await page.locator("#json-input").fill(smallBusinessPeriodJson);
  await preview(page);
  await setTaxCategory(page, origin, "standard");
  await checkStaleIssue(page, "invalid_lines", /Position 1 · Steuerkategorie/);
  assert.equal(await page.locator("#json-input").inputValue(), smallBusinessPeriodJson);
  assert.equal(observations.validationIssueKeys.length, 2);
  assert.equal(observations.issueKeys.length, 0);
  await page.locator("#json-input").fill(JSON.stringify({
    ...changedJson,
    lines: smallBusinessInput.lines.map(line => ({ ...line, tax_category: "standard" }))
  }, null, 2));
  await page.locator('[data-mode="form"]').click();
  assert.equal(await page.locator("#reference").inputValue(), "Projekt Nord");
  assert.equal(await field("description").inputValue(), "Softwareentwicklung");
  assert.equal(await field("details").inputValue(), lineDetails);
  await preview(page);

  await page.locator("#issue-button").click();
  await page.locator('#issue-form button[type="submit"]').click();
  await page.locator("#issue-error").waitFor({ state: "visible", timeout: 120000 });
  assert.equal(observations.issueKeys.length, 1);
  assert.ok(observations.savedId, observations.errors.join(", "));
  assert.ok(!observations.validationIssueKeys.includes(observations.issueKeys[0]));
  assert.deepEqual(await page.evaluate(() => Object.values(sessionStorage)), observations.issueKeys);
  const previewUrl = await page.locator("#preview-open").getAttribute("href");
  await checkWidth(page, 390, 844);
  await page.locator('#issue-dialog [data-close-dialog]').last().click();
  assert.ok(await page.locator("#issue-dialog").isHidden());
  assert.ok(await page.locator("#preview-back").isDisabled());
  await page.locator("#issue-recovery").waitFor({ state: "visible" });
  assert.match(await page.locator("#issue-recovery").innerText(), /im selben Tab neu/);
  await page.locator("#preview-back").dispatchEvent("click");
  assert.ok(await page.locator("#preview-panel").isVisible());
  assert.equal(await page.locator("#preview-open").getAttribute("href"), previewUrl);
  await page.locator("#issue-button").click();
  await page.locator('#issue-form button[type="submit"]').click();
  await page.locator("#issue-error").waitFor({ state: "visible", timeout: 120000 });
  assert.deepEqual(observations.issueKeys, [observations.issueKeys[0], observations.issueKeys[0]]);
  assert.deepEqual(observations.issueIds, [observations.savedId, observations.savedId]);
  await page.locator('#issue-dialog [data-close-dialog]').last().click();
  await page.locator("#reload-issue").click();
  await page.waitForURL(`${origin}/ui/invoices/${observations.savedId}`, { timeout: 30000 });
  assert.equal(await page.evaluate(() => sessionStorage.length), 0);
  assert.equal(await page.locator("#invoice-id").inputValue(), observations.savedId);
  await page.locator("#copy-invoice-id").click();
  await page.locator("#copy-status").waitFor();
  assert.match(await page.locator("main").innerText(), /Projekt Nord/);
  assert.equal(await page.locator(".position-details").innerText(), lineDetails);
  assert.equal(await page.locator(".position-details entwurf, .position-details script").count(), 0);
  assert.equal(observations.issueKeys.length, 2, "Reload must not reissue the invoice");
  assert.deepEqual(observations.statusKeys, [observations.issueKeys[0]]);
  assert.ok((await page.locator("main").innerText()).includes("3.808,00"));
  await checkWidth(page, 390, 844);
  await page.setViewportSize({ width: 1366, height: 900 });
  await page.locator("a.brand").click();
  assert.equal(await page.locator("tbody tr").count(), 1, "Exactly one invoice must exist");
  await page.locator(`a[href="/ui/invoices/${observations.savedId}"]`).first().click();

  await page.waitForLoadState("load");
  await page.locator('[data-open-dialog="delivery-dialog"]').click();
  await checkOversizedInput(page, "#delivery-recipient", `a@${longDomain}`);
  await checkOversizedInput(page, "#delivery-recipient", `recipient@example.org${" ".repeat(255)}`);
  await page.locator("#delivery-recipient").fill("recipient@example.invalid");
  const sending = page.waitForResponse(r => r.url().endsWith("/deliveries"));
  await page.locator('#delivery-form button[type="submit"]').click();
  assert.ok((await sending).ok());
  await page.locator(".delivery-entry").waitFor();
  assert.equal(await page.locator(".delivery-entry").count(), 1);
  assert.match(await page.locator(".delivery-entry").innerText(), /recipient@example.invalid/);
  await checkWidth(page, 320, 740);
  await checkWidth(page, 1366, 900);
  await page.locator('[data-open-dialog="cancel-dialog"]').click();
  await page.locator("#cancel-reason").fill("Auftrag aufgehoben");
  await page.locator('#cancel-form button[type="submit"]').click();
  await page.waitForURL(url => url.pathname.startsWith("/ui/invoices/") &&
    !url.pathname.endsWith(observations.savedId), { timeout: 120000 });
  assert.ok((await page.locator("main").innerText()).includes("3.808,00"));
  assert.equal(await page.locator('[data-open-dialog="copy-dialog"]').count(), 0);
  await page.locator("a.brand").click();
  assert.equal(await page.locator("tbody tr").count(), 2);
  await checkWidth(page, 390, 844);
  await page.locator('a[href="/ui/new"]').first().click();
  await page.waitForLoadState("load");
  await page.locator('[data-mode="json"]').click();
  await page.locator("#json-fields").waitFor();
  assert.ok(await page.locator("#form-fields").isHidden());
  assert.ok(await page.locator("#json-fields").isVisible());

  const payload = JSON.parse(await readFile(new URL("../examples/invoice.json", import.meta.url), "utf8"));
  await page.locator("#json-input").fill(JSON.stringify(payload, null, 2));
  await preview(page);
  await page.locator("#preview-back").click();
  assert.deepEqual(JSON.parse(await page.locator("#json-input").inputValue()), payload);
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
    assert.match(await error.innerText(), /Code: (invalid_input|invalid_lines).*Vorgangs-ID: [a-f0-9]{32}/);
    await page.locator("#editor-error-link").click();
    assert.equal(await page.evaluate(() => document.activeElement.getAttribute("aria-invalid")), "true");
  }
  await checkPositionError(/Position 1 · Menge/);

  payload.lines[0].quantity = "32";
  payload.lines.push({ ...payload.lines[0], tax_category: "small_business" });
  await page.locator("#json-input").fill(JSON.stringify(payload, null, 2));
  await checkPositionError(/Position 2 · Steuerkategorie/);
  await page.locator('[data-mode="form"]').click();
  await page.getByText(/Steuerkategorie der Positionen/).waitFor();
  assert.ok(await page.locator("#json-fields").isVisible());
  payload.lines[1] = { ...payload.lines[0], quantity: "0.0001", unit_net_cents: 1 };
  await page.locator("#json-input").fill(JSON.stringify(payload, null, 2));
  await checkPositionError(/Position 2/);
  await page.locator('[data-mode="form"]').click();
  await page.locator("#form-fields").waitFor();
  assert.ok(await page.locator("#form-fields").isVisible());
  assert.ok(await page.locator("#json-fields").isHidden());
  assert.equal(await page.locator('input[name="template"]:checked').inputValue(), "minimal");
  assert.equal(await page.locator("#template-color").inputValue(), "#3652ac");
  assert.equal(await page.locator("#terms").inputValue(), "");
  await checkPositionError(/Position 2/);
  await page.locator(".remove-line").last().click();
  await preview(page);
}

async function checkTaxRates(page, origin) {
  await page.goto(`${origin}/ui/issuer`);
  const mode = page.locator("#issuer-tax-rate-mode");
  const custom = page.locator("#issuer-tax-rate-custom");
  await mode.selectOption("custom");
  await custom.fill("8,25");
  await checkWidth(page, 320, 740);
  await page.locator('#issuer-form button[type="submit"]').click();
  await page.getByText("Profil gespeichert.").waitFor();
  await page.reload();
  assert.equal(await mode.inputValue(), "custom");
  assert.equal(await custom.inputValue(), "8,25");
  await page.goto(`${origin}/ui/new`);
  await page.locator('[data-mode="json"]').click();
  const data = JSON.parse(await readFile(new URL("../examples/invoice-mixed.json", import.meta.url), "utf8"));
  await page.locator("#json-input").fill(JSON.stringify(data));
  await page.locator('[data-mode="form"]').click();
  const choices = page.locator('[data-line="tax_rate_mode"]');
  assert.match(await choices.first().locator("option:checked").innerText(), /8,25/);
  assert.equal(await choices.nth(1).inputValue(), "5.5");
  assert.equal(await choices.nth(2).inputValue(), "7.8");
  await choices.nth(2).selectOption("custom");
  const field = page.locator('[data-line="tax_rate_custom"]').nth(2);
  await field.fill("8,256");
  assert.equal(await field.evaluate(input => input.checkValidity()), false);
  await field.fill("6,75");
  await checkWidth(page, 320, 740);
  await page.locator('[data-mode="json"]').click();
  const edited = JSON.parse(await page.locator("#json-input").inputValue());
  assert.equal(Object.hasOwn(edited.lines[0], "tax_rate"), false);
  assert.deepEqual(edited.lines.map(line => line.tax_rate), [undefined, "5.5", "6.75"]);
  await page.locator('[data-mode="form"]').click();
  assert.equal(await field.inputValue(), "6,75");
  await checkWidth(page, 1366, 900);
  const payload = await preview(page);
  assert.deepEqual(payload.lines, edited.lines);
  const settings = await page.context().newPage();
  try {
    await settings.goto(`${origin}/ui/issuer`);
    await settings.locator("#issuer-tax-rate-mode").selectOption("7.8");
    await settings.locator('#issuer-form button[type="submit"]').click();
    await settings.getByText("Profil gespeichert.").waitFor();
  } finally {
    await settings.close();
  }
  await page.bringToFront();
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await page.locator("#tax-update").waitFor();
  assert.ok(await page.locator("#preview-panel").isHidden());
  assert.match(await choices.first().locator("option:checked").innerText(), /7,8/);
  assert.equal(await choices.nth(1).inputValue(), "5.5");
  assert.equal(await field.inputValue(), "6,75");
  await preview(page);
}

async function checkAccounting(page, origin) {
  await page.goto(`${origin}/ui/`);
  await page.getByRole("link", { name: "Buchhaltung", exact: true }).click();
  await page.locator("#summary-title").waitFor();
  await checkWidth(page, 320, 740);
  const year = await page.locator("#accounting-year").inputValue();
  await page.locator('input[name="kind"][value="quarter"]').check();
  await page.locator("#accounting-quarter").selectOption("1");
  assert.ok(await page.locator(".accounting-download button").isDisabled());
  await page.getByRole("button", { name: "Zeitraum anzeigen" }).click();
  await page.locator("#summary-title").filter({ hasText: `${year}-Q1` }).waitFor();
  await page.locator('input[name="kind"][value="year"]').check();
  await page.getByRole("button", { name: "Zeitraum anzeigen" }).click();
  await page.locator(`input[name="period"][value="${year}"]`).waitFor({ state: "attached" });
  await page.locator('input[name="include_xml"]').check();
  const [file] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("button", { name: /ZIP für .* herunterladen/ }).click(),
  ]);
  assert.equal(await file.failure(), null);
  assert.match(file.suggestedFilename(), /^Buchhaltung_[0-9]{4}_Zwischenstand_[0-9-]+[.]zip$/);
  const bytes = await readFile(await file.path());
  assert.ok(bytes.includes(Buffer.from("XML/FG-RE-")));
  assert.ok(bytes.includes(Buffer.from("manifest.json")));
  await page.reload();
  await page.locator(".accounting-history details summary").first().click();
  assert.match(await page.locator(".accounting-history code").first().innerText(), /^[a-f0-9]{64}$/);
  await checkWidth(page, 320, 740);
  await checkWidth(page, 1366, 900);
}

async function checkApiDocs(context, origin) {
  const page = await context.newPage();
  const errors = [];
  let specification;
  page.on("pageerror", error => errors.push(error.message));
  await page.route(/^https?:/, async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin || route.request().headers()["x-ui-proxy-secret"] ||
        !["/docs", "/redoc", "/openapi.json"].includes(url.pathname) && !url.pathname.startsWith("/docs/")) {
      errors.push("Unexpected documentation request");
      await route.abort();
      return;
    }
    const response = await route.fetch({ maxRedirects: 0 });
    assert.equal(response.status(), 200);
    if (url.pathname === "/openapi.json") specification = await response.json();
    await route.fulfill({ response });
  });
  try {
    await page.goto(`${origin}/docs`);
    await page.getByText("Rechnung verbindlich ausstellen", { exact: true }).filter({ visible: true }).first().waitFor();
    assert.equal(await page.locator(".opblock").count(), 52);
    await page.getByText("Entwurf speichern", { exact: true }).first().waitFor();
    await page.getByText("Buchhaltungs-ZIP herunterladen", { exact: true }).first().waitFor();
    await page.getByPlaceholder("Nach Schlagwort filtern").waitFor();
    await page.locator(".auth-wrapper").getByRole("button", { name: "Autorisieren" }).click();
    const dialog = page.locator(".dialog-ux");
    await dialog.getByText("Verfügbare Autorisierungen", { exact: true }).waitFor();
    const key = dialog.locator("#api_key_value");
    await key.fill("synthetisch-Authorize-Responses");
    assert.equal(await key.inputValue(), "synthetisch-Authorize-Responses");
    await dialog.getByRole("button", { name: "Schließen" }).click();
    await dialog.waitFor({ state: "hidden" });

    const operation = page.locator(".opblock").filter({ hasText: "PDF-Vorschau erstellen" }).filter({ hasNotText: "/issuers/" });
    await operation.getByText("PDF-Vorschau erstellen", { exact: true }).click();
    await operation.getByText("invoice:preview", { exact: true }).first().waitFor();
    await operation.getByRole("button", { name: "Ausprobieren" }).click();
    await operation.getByRole("button", { name: "Ausführen" }).waitFor();
    await operation.getByText("Antworten", { exact: true }).first().waitFor();
    const example = specification.paths["/v1/invoices/preview"].post.requestBody.content["application/json"].example;
    const body = operation.locator("textarea.body-param__text");
    assert.deepEqual(JSON.parse(await body.inputValue()), example);
    const edited = { ...example, external_reference: "Authorize Responses Search..." };
    await body.fill(JSON.stringify(edited, null, 2));
    assert.deepEqual(JSON.parse(await body.inputValue()), edited);
    await operation.getByRole("button", { name: "Abbrechen" }).click();

    await page.goto(`${origin}/redoc`);
    await page.getByText("Rechnung verbindlich ausstellen", { exact: true }).filter({ visible: true }).first().waitFor();
    const search = page.getByPlaceholder("Suchen …");
    await search.waitFor();
    assert.equal(await search.getAttribute("aria-label"), "Suchen");
    await search.fill("PDF-Vorschau");
    await page.getByRole("search").getByRole("menuitem", { name: "PDF-Vorschau erstellen" }).first().waitFor();
    assert.equal(await search.inputValue(), "PDF-Vorschau");
    await search.fill("");
    await page.locator("a[download]").filter({ hasText: "Herunterladen" }).waitFor();
    await page.waitForFunction(reference => Array.from(document.querySelectorAll(".redoc-json code"))
      .some(code => code.textContent.includes(reference)), example.external_reference);
    const samples = await page.locator(".redoc-json code").allTextContents();
    const sample = samples.map(text => {
      try { return JSON.parse(text); } catch { return null; }
    }).find(value => value?.external_reference === example.external_reference);
    assert.deepEqual(sample, example);
    assert.deepEqual(errors, []);
  } finally {
    await page.close();
  }
}

async function checkPlatform(context, server) {
  const page = await context.newPage();
  const errors = [];
  page.on("pageerror", error => errors.push(error.message));
  let simulateLargerOriginal = false;
  const platformProxy = async route => {
    const url = new URL(route.request().url());
    if (url.origin !== server.origin || !url.pathname.startsWith("/ui/")) return route.abort();
    const headers = { ...route.request().headers(), "Remote-Sub": "admin", "X-UI-Proxy-Secret": server.secret };
    // Let Chromium stream uploads without serializing every byte through Playwright.
    if (headers["content-type"]?.startsWith("multipart/")) return route.continue({ headers });
    const response = await route.fetch({ headers, maxRedirects: 0 });
    if (simulateLargerOriginal && url.searchParams.get("copy_mode") === "full") {
      simulateLargerOriginal = false;
      const body = (await response.text())
        .replace(/data-max-attachment-mib="[0-9]+"/, 'data-max-attachment-mib="5"')
        .replace(syntheticPdf("Reise").toString("base64"), syntheticPdf("Reise", 320000).toString("base64"));
      return route.fulfill({ response, body });
    }
    await route.fulfill({ response });
  };
  await context.route(/^https?:/, platformProxy);
  try {
    await page.goto(`${server.origin}/ui/admin`);
    await checkWidth(page, 360, 800);
    const form = page.locator("#admin-company-form");
    for (const [field, value] of Object.entries({
      external_id: "firm_123", name: "Musterkanzlei GmbH", street: "Musterweg 1",
      postal_code: "20095", city: "Hamburg", invoice_prefix: "KM"
    })) await form.locator(`[name="${field}"]`).fill(value);
    await form.getByRole("button").click();
    await page.waitForURL(/\/ui\/c\/[a-f0-9-]+\/issuer$/);
    const root = page.url().slice(0, -"/issuer".length);
    assert.equal(await page.locator("#issuer-prefix").inputValue(), "KM");
    await page.locator("#issuer-founding-notice").waitFor();
    await checkWidth(page, 360, 800);
    await page.getByText("Unternehmen wechseln").click();
    for (const kind of ["company", "platform"]) {
      const keyForm = page.locator(`#admin-${kind}-key-form`);
      await keyForm.locator("..").locator("summary").click();
      await keyForm.locator('input[value="issuer:read"]').check();
      await keyForm.locator('button[type="submit"]').click();
      await page.locator("#admin-key-dialog").waitFor();
      assert.ok((await page.locator("#admin-key-secret").inputValue()).startsWith(kind === "company" ? "isg_" : "isgp_"));
      await page.locator("#admin-close-key").click();
      const revoke = page.locator(`[data-revoke-kind="${kind}"]`);
      await revoke.waitFor();
      await checkWidth(page, 320, 740);
      await revoke.click();
      await page.locator("#admin-confirm-revoke").click();
      await revoke.waitFor({ state: "detached" });
    }
    await page.locator("#admin-company-select button").click();
    await page.waitForURL(`${root}/`);
    await page.locator('a[href$="/new"]').first().click();
    await page.waitForURL(`${root}/new`);
    await page.locator("#founding-notice").waitFor();
    await checkWidth(page, 360, 800);
    await page.locator('[data-mode="json"]').click();
    const invoice = await readFile(new URL("../examples/invoice.json", import.meta.url), "utf8");
    await page.locator("#json-input").fill(invoice);
    const draftFile = { name: "Reise.pdf", mimeType: "application/pdf", buffer: syntheticPdf("Reise") };
    await page.locator("#attachment-input").setInputFiles(draftFile);
    await page.locator(".attachment-description").fill("Reisebeleg");
    await page.route(`${root}/drafts`, route => route.abort(), { times: 1 });
    await page.locator("#draft-save").click();
    await page.locator("#draft-copy").waitFor();
    assert.deepEqual(JSON.parse(await page.locator("#json-input").inputValue()), JSON.parse(invoice));
    await page.locator("#draft-copy").click();
    await page.waitForURL(/draft_id=/);
    const draftUrl = page.url();
    await page.locator("#preview-button").click();
    await page.locator("#preview-founding").waitFor();
    assert.ok(await page.locator("#issue-button").isDisabled());
    await page.goto(`${root}/`);
    await page.locator(".draft-list a").click();
    await page.locator("#invoice-form:not([inert])").waitFor();
    assert.equal(page.url(), draftUrl);
    const compactRoot = root.replace(/[0-9a-f-]{36}$/, id => id.replaceAll("-", "").toUpperCase());
    assert.notEqual(compactRoot, root);
    await page.goto(draftUrl.replace(root, compactRoot));
    await page.locator("#invoice-form:not([inert])").waitFor();
    assert.deepEqual(await page.locator(".attachment-name").allTextContents(), ["Reise.pdf"]);
    assert.equal(await page.locator(".attachment-description").inputValue(), "Reisebeleg");
    const draftStatus = page.locator("#draft-status");
    const expectUnsaved = async () => {
      await draftStatus.filter({ hasText: "Ungespeicherte Änderungen" }).waitFor();
      assert.ok(!(await draftStatus.textContent()).includes("Entwurf gespeichert"));
    };
    const saveAndExpectSuccess = async () => {
      await page.locator("#draft-save").click();
      await draftStatus.filter({ hasText: "Entwurf gespeichert" }).waitFor();
    };
    assert.ok(await draftStatus.isHidden());
    const unit = page.locator('[data-line="unit"]');
    assert.equal(await unit.inputValue(), "HUR");
    const buyerContact = { name: "Ria & Team", email: "ria@example.org", phone: "+49 30 123456" };
    for (const [key, value] of Object.entries(buyerContact)) {
      await page.locator(`#customer-contact-${key}`).fill(value);
    }
    const sellerMode = page.locator("#seller-contact-mode");
    await sellerMode.selectOption("custom");
    await page.locator("#seller-contact-name").fill("A\u202eB");
    await page.locator("#preview-button").click();
    await page.locator("#seller-contact-name:focus").waitFor();
    assert.equal(await page.locator("#editor-error-link").getAttribute("aria-label"),
      "Zum Feld wechseln · Absender · Ansprechpartner");
    await page.locator("#seller-contact-name").fill("Projektbüro");
    await unit.selectOption({ label: "Tage" });
    await expectUnsaved();
    const amount = page.locator('[data-line="quantity"]');
    for (const [code, unfinished] of [["DAY", ""], ["DAY", "0,"], ["LS", ""], ["LS", "0,5"]]) {
      await unit.selectOption(code);
      await amount.fill(unfinished);
      await page.locator('[data-mode="json"]').click();
      await page.locator("#json-input").waitFor();
      await page.locator('[data-mode="form"]').click();
      await amount.waitFor();
      assert.equal(await amount.inputValue(), unfinished);
      assert.equal(await unit.inputValue(), code);
    }
    await unit.selectOption("DAY");
    await amount.fill("0,5");
    await unit.selectOption("LS");
    assert.ok(await amount.isEditable());
    await page.locator("#preview-button").click();
    await page.locator('[data-line="quantity"]:focus').waitFor();
    await amount.fill("2");
    const discount = page.locator('[data-line="discount_percent"]');
    await discount.fill("12,");
    await page.locator('[data-mode="json"]').click();
    assert.equal(JSON.parse(await page.locator("#json-input").inputValue()).lines[0].discount_percent, "12.");
    await page.locator('[data-mode="form"]').click();
    assert.equal(await discount.inputValue(), "12,");
    await page.locator("#draft-save").click();
    await page.locator('[data-line="discount_percent"]:focus').waitFor();
    await discount.fill("12,345");
    await page.locator("#preview-button").click();
    await page.locator('[data-line="discount_percent"]:focus').waitFor();
    assert.equal(await discount.inputValue(), "12,345");
    await discount.fill("12,5");
    await page.locator('[data-mode="json"]').click();
    const [flatRate] = JSON.parse(await page.locator("#json-input").inputValue()).lines;
    assert.equal(flatRate.unit, "LS");
    assert.equal(flatRate.quantity, "2");
    assert.equal(flatRate.discount_percent, "12.5");
    await page.locator('[data-mode="form"]').click();
    assert.equal(await amount.inputValue(), "2");
    assert.equal(await discount.inputValue(), "12,5");
    for (const code of ["WEE", "MON", "ANN", "KMT", "MIN"]) {
      await unit.selectOption(code);
      assert.equal(await unit.inputValue(), code);
    }
    await unit.selectOption("DAY");
    await amount.fill("0,5");
    await page.locator("#attachment-input").setInputFiles({ ...draftFile, name: "Zweiter.pdf" });
    await expectUnsaved();
    await page.getByRole("button", { name: "Zweiter.pdf entfernen", exact: true }).click();
    await expectUnsaved();
    const customer = page.locator("#customer-name");
    assert.equal(await customer.inputValue(), "Musterfirma GmbH");
    await customer.fill("Erster Bearbeitungsstand");
    await expectUnsaved();
    await saveAndExpectSuccess();
    assert.equal(page.url(), draftUrl);
    await page.locator('[data-mode="json"]').click();
    const dayDraft = JSON.parse(await page.locator("#json-input").inputValue());
    assert.deepEqual(dayDraft.customer.contact, buyerContact);
    assert.deepEqual(dayDraft.seller_contact, { name: "Projektbüro" });
    assert.ok(!("email_to" in dayDraft));
    const dayLine = dayDraft.lines[0];
    assert.equal(dayLine.unit, "DAY");
    assert.equal(dayLine.quantity, "0.5");
    assert.equal(dayLine.discount_percent, "12.5");
    await page.locator('[data-mode="form"]').click();
    assert.equal(await unit.inputValue(), "DAY");
    await page.locator("#preview-button").click();
    await page.locator("#preview-panel").waitFor();
    await page.locator("#preview-back").click();
    await draftStatus.filter({ hasText: "Entwurf gespeichert" }).waitFor();
    await page.locator("#attachment-input").setInputFiles({
      ...draftFile, name: "Zweiter.pdf", buffer: syntheticPdf("Zweiter", 320000)
    });
    await expectUnsaved();
    await saveAndExpectSuccess();
    await page.reload();
    await page.locator("#invoice-form:not([inert])").waitFor();
    assert.deepEqual(await page.locator(".attachment-name").allTextContents(), ["Reise.pdf", "Zweiter.pdf"]);
    await page.getByRole("button", { name: "Zweiter.pdf nach oben verschieben" }).click();
    await expectUnsaved();
    await saveAndExpectSuccess();
    await page.locator(".attachment-description").first().fill("Ergänzung");
    await expectUnsaved();
    await saveAndExpectSuccess();
    await page.getByRole("button", { name: "Zweiter.pdf entfernen", exact: true }).click();
    await expectUnsaved();
    await saveAndExpectSuccess();
    await page.locator('[data-mode="json"]').click();
    const jsonInput = page.locator("#json-input");
    const editedJson = JSON.parse(await jsonInput.inputValue());
    editedJson.external_reference = "Bearbeitete Referenz";
    await jsonInput.fill(JSON.stringify(editedJson, null, 2));
    await expectUnsaved();
    await page.locator('[data-mode="form"]').click();
    await expectUnsaved();
    await saveAndExpectSuccess();
    // The server commits the update, but the client never receives its reply.
    await page.evaluate(target => {
      const original = window.fetch;
      window.fetch = async (url, options) => {
        const response = await original(url, options);
        if (response.url === target && response.status === 200) {
          window.fetch = original;
          throw new TypeError("Simulated lost draft response");
        }
        return response;
      };
    }, `${root}/drafts/${new URL(draftUrl).searchParams.get("draft_id")}`);
    await customer.fill("Entwurfsfirma");
    await page.locator("#draft-save").click();
    await page.locator("#draft-copy").waitFor();
    assert.equal(await customer.inputValue(), "Entwurfsfirma");
    assert.ok(await page.locator("#draft-save").isDisabled());
    const uncertainStatus = await draftStatus.textContent();
    await customer.fill("Entwurfsfirma");
    await page.locator(".attachment-description").fill("Weiter bearbeitet");
    assert.equal(await draftStatus.textContent(), uncertainStatus);
    const overviewOpen = page.waitForEvent("popup");
    await page.locator("#draft-check a").click();
    const overview = await overviewOpen;
    await overview.locator(".draft-list strong").filter({ hasText: "Entwurfsfirma" }).waitFor();
    assert.equal(await overview.locator(".draft-list li").count(), 1);
    await overview.close();
    await page.goto(`${root}/issuer`);
    await page.locator("#issuer-tax").fill("12345678901");
    await page.locator('#issuer-form button[type="submit"]').click();
    await page.locator('#issuer-form [role="alert"]').waitFor();
    await page.locator("#issuer-tax").fill("");
    await page.locator("#issuer-contact-name").fill("Klara & Team");
    await page.locator("#issuer-contact-phone").fill("+49 30 123456");
    await page.locator("#issuer-vat").fill("DE123456788");
    await page.locator("#issuer-contact-email").fill("team@intranet");
    await page.locator('#issuer-form button[type="submit"]').click();
    await page.locator('#issuer-form [role="alert"]').filter({ hasText: "Absender" }).waitFor();
    assert.equal(await page.evaluate(() => document.activeElement.id), "issuer-contact-email");
    await page.locator("#issuer-contact-email").fill("team@example.org");
    await page.locator('#issuer-form button[type="submit"]').click();
    await page.getByText("Profil gespeichert.").waitFor();
    assert.ok(await page.locator("#issuer-founding-notice").isHidden());
    assert.equal(await page.locator("#issuer-contact-name").inputValue(), "Klara & Team");
    await page.reload();
    assert.equal(await page.locator("#issuer-contact-email").inputValue(), "team@example.org");
    assert.equal(await page.locator("#issuer-contact-phone").inputValue(), "+49 30 123456");
    await page.goto(draftUrl);
    assert.equal(await unit.inputValue(), "DAY");
    assert.equal(await amount.inputValue(), "0,5");
    assert.equal(await discount.inputValue(), "12,5");
    assert.equal(await page.locator("#customer-contact-email").inputValue(), buyerContact.email);
    assert.equal(await page.locator("#seller-contact-name").inputValue(), "Projektbüro");
    await sellerMode.selectOption("none");
    await page.locator('[data-mode="json"]').click();
    assert.equal(JSON.parse(await jsonInput.inputValue()).seller_contact, "none");
    await page.locator('[data-mode="form"]').click();
    assert.equal(await sellerMode.inputValue(), "none");
    await sellerMode.selectOption("profile");
    assert.match(await page.locator("#seller-contact-profile").innerText(), /team@example.org/);
    await saveAndExpectSuccess();
    await page.reload();
    assert.equal(await sellerMode.inputValue(), "profile");
    assert.equal(await customer.inputValue(), "Entwurfsfirma");
    assert.deepEqual(await page.locator(".attachment-name").allTextContents(), ["Reise.pdf"]);
    await page.locator("#preview-button").click();
    await page.locator("#issue-button").click();
    // Simulate a second editor changing the same draft after approval.
    const changed = await page.evaluate(async root => {
      const draft = JSON.parse(document.querySelector("#invoice-form").dataset.draft);
      delete draft.invoice.attachments;
      const response = await fetch(`${root}/drafts/${draft.id}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-CSRF-Token": document.querySelector('meta[name="csrf-token"]').content
        },
        body: JSON.stringify({ version: draft.version, invoice: draft.invoice })
      });
      return response.status;
    }, root);
    assert.equal(changed, 200);
    await page.locator('#issue-form button[type="submit"]').click();
    await page.locator("#draft-copy").waitFor({ timeout: 120000 });
    assert.ok(await page.locator("#issue-dialog").isHidden());
    assert.equal(await page.evaluate(() => document.activeElement.id), "draft-status");
    assert.equal(await customer.inputValue(), "Entwurfsfirma");
    const conflictStatus = await draftStatus.textContent();
    await customer.fill("Entwurfsfirma geändert");
    assert.equal(await draftStatus.textContent(), conflictStatus);
    assert.ok(await page.locator("#draft-save").isDisabled());
    await customer.fill("Entwurfsfirma");
    await page.locator("#draft-copy").click();
    await page.waitForURL(url => url.href !== draftUrl && url.searchParams.has("draft_id"));
    await page.locator("#preview-button").click();
    await page.locator("#issue-button").click();
    await page.locator('#issue-form button[type="submit"]').click();
    await page.waitForURL(/\/invoices\/[a-f0-9-]+$/, { timeout: 120000 });
    assert.equal(await page.locator('.positions-panel td[data-label="Einheit"]').innerText(), "Tage");
    assert.match(await page.locator("#seller-contact").innerText(), /Klara & Team/);
    assert.match(await page.locator("#customer-contact").innerText(), /ria@example.org/);
    assert.equal(await page.locator(".stored-attachments strong").innerText(), "Reise.pdf");
    const downloaded = await page.locator(".stored-attachments a").evaluate(async link => {
      const result = await fetch(link.href);
      return Array.from(new Uint8Array(await result.arrayBuffer()));
    });
    assert.deepEqual(Buffer.from(downloaded), draftFile.buffer);
    const sourceUrl = page.url();
    for (const mode of ["customer", "full"]) {
      await page.goto(sourceUrl);
      await page.locator('[data-open-dialog="copy-dialog"]').click();
      await page.locator("#copy-dialog").waitFor();
      await checkWidth(page, 360, 800);
      await page.locator(`#copy-${mode}`).click();
      await page.locator("#invoice-form:not([inert])").waitFor();
      assert.equal(new URL(page.url()).searchParams.get("copy_mode"), mode);
      assert.ok(page.url().startsWith(`${root}/new?`));
      assert.equal(await customer.inputValue(), "Entwurfsfirma");
      assert.equal(await page.locator("#customer-contact-email").inputValue(), buyerContact.email);
      assert.equal(await page.locator("#reference").inputValue(), "");
      assert.equal(await page.locator("#draft-save").innerText(), "Entwurf speichern");
      assert.equal(await page.locator("#copy-source-notice").isVisible(), true);
      if (mode === "customer") {
        assert.equal(await page.locator('[data-line="description"]').inputValue(), "");
        assert.equal(await page.locator(".attachment-name").count(), 0);
        assert.equal(await discount.inputValue(), "");
      } else {
        assert.equal(await unit.inputValue(), "DAY");
        assert.equal(await amount.inputValue(), "0,5");
        assert.equal(await discount.inputValue(), "12,5");
        assert.deepEqual(await page.locator(".attachment-name").allTextContents(), ["Reise.pdf"]);
      }
    }
    simulateLargerOriginal = true;
    await page.reload();
    await page.locator("#invoice-form:not([inert])").waitFor();
    await page.locator("#attachment-error").filter({ hasText: "5 MiB" }).waitFor();
    for (const button of ["#draft-save", "#preview-button"]) {
      await page.locator(button).click();
      await page.locator("#editor-error").filter({ hasText: "5 MiB" }).waitFor();
    }
    await page.locator(".remove-attachment").click();
    assert.ok(await page.locator("#attachment-error").isHidden());
    await page.locator("#preview-button").click();
    await page.locator("#issue-button").waitFor();
    await page.goto(`${root}/`);
    await page.getByText(/KM-.*-000001/).first().waitFor();
    assert.equal(await page.locator(".draft-list a").count(), 1);
    await page.locator("[data-draft-delete]").click();
    await page.locator("#draft-delete-confirm").click();
    await page.locator(".draft-list").waitFor({ state: "detached" });
    await page.goto(sourceUrl);
    await page.locator('[data-open-dialog="copy-dialog"]').click();
    await page.locator("#copy-full").click();
    await page.locator("#invoice-form:not([inert])").waitFor();
    await saveAndExpectSuccess();
    assert.ok(new URL(page.url()).searchParams.has("draft_id"));
    assert.ok(!new URL(page.url()).searchParams.has("source_id"));
    assert.ok(await page.locator("#copy-source-notice").isHidden());
    await page.reload();
    await page.locator("#invoice-form:not([inert])").waitFor();
    assert.equal(await discount.inputValue(), "12,5");
    assert.deepEqual(await page.locator(".attachment-name").allTextContents(), ["Reise.pdf"]);
    await page.goto(`${root}/`);
    assert.equal(await page.locator(".draft-list a").count(), 1);
    assert.equal(await page.locator("tbody tr").count(), 1);
    await page.goto(`${root}/issuer`);
    await page.locator("#issuer-vat").fill("");
    await page.locator('#issuer-form button[type="submit"]').click();
    await page.locator('#issuer-form [role="alert"]').filter({ hasText: "hinterlegt bleiben" }).waitFor();
    await page.locator("#issuer-tax").fill("1 23 / 4567 / 8910");
    await page.locator('#issuer-form button[type="submit"]').click();
    await page.getByText("Profil gespeichert.").waitFor();
    assert.equal(await page.locator("#issuer-tax").inputValue(), "123/4567/8910");
    assert.deepEqual(errors, []);
  } finally {
    await context.unroute(/^https?:/, platformProxy);
    await page.close();
  }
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
    await checkPlatform(context, server);
    await checkApiDocs(context, server.origin);
    const observations = {
      issueKeys: [], issueIds: [], validationIssueKeys: [], statusKeys: [], savedId: null,
      attachmentIssuedId: null, attachmentUploads: [], redirects: [], errors
    };
    await context.route(/^https?:/, async route => {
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
        const attachmentPost = observations.attachmentFlow &&
          ["/ui/preview", "/ui/issue"].includes(url.pathname) && request.method() === "POST";
        const upload = attachmentPost ? observations.attachmentUploads.at(-1) : null;
        if (attachmentPost) assert.ok(upload, "Missing browser multipart body");
        const response = await route.fetch({
          headers, maxRedirects: 0, timeout: 120000,
          ...(upload ? { postData: Buffer.from(upload.body) } : {})
        });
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
        if (url.pathname === "/ui/issue" && !observations.attachmentFlow) {
          if (response.status() === 422) {
            observations.validationIssueKeys.push(headers["idempotency-key"]);
            await route.fulfill({ response });
            return;
          }
          observations.issueKeys.push(headers["idempotency-key"]);
          const invoice = await response.json();
          assert.equal(response.status(), 200, `Unexpected invoice status: ${invoice.status}`);
          assert.equal(invoice.status, "issued");
          observations.issueIds.push(invoice.id);
          observations.savedId = invoice.id;
          await route.fulfill({
            status: 502,
            json: { code: "temporary_failure", message: "Die Verbindung wurde unterbrochen." }
          });
          return;
        }
        if (url.pathname === "/ui/issue" && attachmentPost && response.status() === 200) {
          // Read the API response before the browser can navigate away.
          const invoice = await response.json();
          assert.equal(invoice.status, "issued");
          observations.attachmentIssuedId = invoice.id;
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
    await page.goto(`${server.origin}/ui/`);
    assert.equal(await page.locator('a[href="/ui/archive"], a[href="/ui/smtp"]').count(), 0);
    await page.locator("a.issuer-chip").click();
    await page.waitForLoadState("load");
    const settings = page.locator(".settings-nav");
    assert.equal(await settings.locator('[aria-current="page"]').innerText(), "Ausstellerprofil");
    await settings.locator('a[href="/ui/archive"]').click();
    await page.waitForLoadState("load");
    assert.equal(await settings.locator('[aria-current="page"]').innerText(), "Archivierung");
    await checkWidth(page, 320, 740);
    const archive = page.locator("#archive-mode");
    assert.equal(await archive.inputValue(), "local");
    await checkArchiveCancel(page);
    assert.equal(await archive.inputValue(), "local");
    for (const mode of ["disabled", "local"]) {
      await archive.selectOption(mode);
      await page.locator("#archive-form button").click();
      await page.getByText("Archivwahl gespeichert.").waitFor();
      await page.reload();
      assert.equal(await archive.inputValue(), mode);
    }
    await checkSmtp(page);
    await checkIssuer(page, server.origin);
    await checkFlow(page, server.origin, observations);
    await page.goto(`${server.origin}/ui/issuer`);
    assert.equal(await page.locator("#issuer-prefix").inputValue(), "FG-RE");
    assert.ok(!(await page.locator("#issuer-prefix").isEditable()));
    assert.ok(await page.locator("#issuer-prefix-lock").isVisible());
    observations.attachmentFlow = true;
    await checkAttachments(page, server.origin, observations);
    await checkAccounting(page, server.origin);
    observations.attachmentFlow = false;
    await checkTaxRates(page, server.origin);
    await page.goto(`${server.origin}/ui/smtp`);
    await page.locator("#smtp-mode").selectOption("disabled");
    const removal = page.locator("#smtp-confirm-removal");
    await removal.check();
    await page.locator('#smtp-form button[type="submit"]').click();
    await page.getByText("Einstellungen gespeichert.").waitFor();
    assert.ok(await removal.isHidden());
    await page.locator("#smtp-mode").selectOption("company");
    assert.equal(await page.locator("#smtp-host").inputValue(), "");
    assert.ok(await page.locator("#smtp-password").evaluate(input => input.required));
    await page.goto(`${server.origin}/ui/archive`);
    assert.ok(await archive.isDisabled());
    assert.ok(await page.locator("#archive-lock").isVisible());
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
