import assert from "node:assert/strict";
import test from "node:test";

class Element {
  constructor(values = {}) {
    Object.assign(this, { value: "", hidden: false, readOnly: false, dataset: {} }, values);
    this.listeners = {};
  }

  addEventListener(type, handler) { this.listeners[type] = handler; }
  setCustomValidity() {}
  setAttribute(name, value) { this[name] = value; }
  removeAttribute() {}
  focus() { this.focused = true; }
}

let instance = 0;

async function setup(locked = false) {
  const prefix = new Element({ name: "invoice_prefix", value: "RE", readOnly: locked });
  const name = new Element({ name: "name", value: "Beispielstudio GmbH" });
  const category = new Element({ name: "tax_category", value: "standard" });
  const number = new Element({ dataset: { year: "2031" } });
  const lock = new Element({ hidden: !locked });
  const alert = new Element({ hidden: true });
  const status = new Element({ hidden: true });
  const version = new Element({ textContent: "1" });
  const settings = new Element();
  settings.querySelectorAll = () => [];
  const conflict = new Element({ hidden: true });
  const mode = new Element({ value: "" });
  mode.querySelector = () => new Element();
  const custom = new Element();
  custom.closest = () => new Element();
  const tax = new Element();
  tax.querySelector = selector => selector.includes("tax_rate_mode") ? mode
    : selector.includes("tax_rate_custom") ? custom : new Element();
  const design = new Element({ dataset: { design: '{"id":"classic"}' } });
  design.querySelectorAll = () => [];
  const designControls = new Map();
  design.querySelector = selector => {
    if (!designControls.has(selector)) designControls.set(selector, new Element());
    return designControls.get(selector);
  };
  const profile = new Element({
    action: "/ui/issuer", dataset: { defaultTaxRate: "null" },
    elements: { invoice_prefix: prefix, name, tax_category: category }
  });
  profile.querySelector = selector => selector === ".design-editor" ? design
    : selector === "[data-tax-rate]" ? tax : selector.includes('role="alert"') ? alert : status;
  profile.querySelectorAll = selector => selector.startsWith("[name]")
    ? [prefix, name, category] : [];
  const logo = new Element({ action: "/ui/issuer/logo", elements: { logo: { files: [{}] } } });
  logo.querySelector = () => new Element();
  logo.reset = () => {};
  const elements = {
    "issuer-form": profile, "logo-form": logo, "issuer-version": version,
    "issuer-conflict": conflict, "issuer-prefix-number": number, "issuer-prefix-lock": lock,
    "logo-status": new Element()
  };
  globalThis.document = {
    getElementById: id => elements[id],
    querySelector: selector => selector === ".issuer-settings" ? settings
      : selector.includes("csrf-token") ? { content: "synthetic" } : new Element()
  };
  globalThis.FormData = class {
    *[Symbol.iterator]() {
      yield ["invoice_prefix", prefix.value];
      yield ["name", name.value];
      yield ["tax_category", category.value];
      yield ["payment_terms_days", "14"];
      yield ["iban", ""];
    }
  };
  const requests = [];
  let response;
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options });
    return { ok: response.ok, status: response.status, json: async () => response.body };
  };
  await import(`../../src/invoices/ui/issuer.js?instance=${++instance}`);
  const submit = form => form.listeners.submit({ preventDefault() {}, currentTarget: form });
  return {
    prefix, name, number, lock, alert, profile, logo, requests, submit,
    respond(value) { response = value; }
  };
}

test("Eine zwischenzeitliche Nummernvergabe sperrt nur das Präfix", async () => {
  const ui = await setup();
  ui.prefix.value = "FG-RE";
  ui.prefix.listeners.input();
  assert.equal(ui.number.textContent, "FG-RE-2031-000001");
  ui.respond({ ok: true, body: {
    version: 2, profile: { invoice_prefix: "FG-RE", name: ui.name.value, tax_category: "standard" },
    invoice_prefix_locked: false
  } });
  await ui.submit(ui.profile);
  assert.equal(JSON.parse(ui.requests[0].options.body).invoice_prefix, "FG-RE");

  ui.prefix.value = "NEU";
  ui.name.value = "Neuer Beispielname";
  ui.respond({ ok: false, status: 409, body: {
    code: "invoice_prefix_locked", field: "body.invoice_prefix", message: "Das Präfix ist gesperrt."
  } });
  await ui.submit(ui.profile);
  assert.equal(ui.prefix.value, "FG-RE");
  assert.equal(ui.prefix.readOnly, true);
  assert.equal(ui.lock.hidden, false);
  assert.equal(ui.name.value, "Neuer Beispielname");
  assert.match(ui.alert.textContent, /zurückgesetzt/);
  assert.equal(ui.number.textContent, "FG-RE-2031-000001");

  ui.respond({ ok: true, body: {
    version: 3, profile: { invoice_prefix: "FG-RE", name: ui.name.value, tax_category: "standard" },
    invoice_prefix_locked: true
  } });
  await ui.submit(ui.profile);
  const payload = JSON.parse(ui.requests[2].options.body);
  assert.equal(Object.hasOwn(payload, "invoice_prefix"), false);
  assert.equal(payload.name, "Neuer Beispielname");
});

test("Eine Logospeicherung übernimmt eine neue Sperre und verwirft den Präfixentwurf", async () => {
  const ui = await setup();
  ui.prefix.value = "ENTWURF";
  ui.respond({ ok: true, body: {
    version: 2, profile: { invoice_prefix: "RE" }, invoice_prefix_locked: true
  } });
  await ui.submit(ui.logo);
  assert.equal(ui.prefix.value, "RE");
  assert.equal(ui.prefix.readOnly, true);
  assert.equal(ui.lock.hidden, false);
});

test("Ein bereits gesperrtes Präfix bleibt bei anderen Profiländerungen unverändert", async () => {
  const ui = await setup(true);
  ui.name.value = "Neuer Beispielname";
  ui.respond({ ok: true, body: {
    version: 2, profile: { invoice_prefix: "RE", name: ui.name.value, tax_category: "standard" },
    invoice_prefix_locked: true
  } });
  await ui.submit(ui.profile);
  const payload = JSON.parse(ui.requests[0].options.body);
  assert.equal(Object.hasOwn(payload, "invoice_prefix"), false);
  assert.equal(payload.name, "Neuer Beispielname");
  assert.equal(ui.prefix.readOnly, true);
});
