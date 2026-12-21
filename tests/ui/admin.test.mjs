import assert from "node:assert/strict";
import test from "node:test";

const issuerId = "f0a2da45-12dd-43c5-9182-5f6b8ebd265a";
const root = `/ui/c/${issuerId}`;
let instance = 0;

class Element {
  constructor(values = {}) {
    Object.assign(this, { dataset: {}, hidden: true, disabled: true, value: "", listeners: {} }, values);
  }
  addEventListener(type, handler) { this.listeners[type] = handler; }
  async emit(type) { return this.listeners[type]?.({ preventDefault() {} }); }
  focus() { this.focused = true; }
  select() { this.selected = true; }
  showModal() { this.open = true; }
  close() {
    this.open = false;
    this.listeners.close?.();
  }
}

function form(values, kind) {
  const button = new Element();
  const error = new Element();
  const element = new Element({ values, dataset: { kind } });
  element.querySelector = selector => selector.includes("submit") ? button : error;
  return { element, button, error };
}

async function setup() {
  const select = form({ external_id: ["firma"] });
  const company = form({ external_id: ["firma"], name: ["Testfirma"], country: ["DE"] });
  const platformKey = form({ scopes: ["issuer:create"] }, "platform");
  const companyKey = form({ scopes: ["invoice:issue"] }, "company");
  const revoke = new Element({ dataset: { revokeKind: "company", revokeDigest: "a".repeat(64) } });
  const elements = Object.fromEntries([
    "admin-key-dialog", "admin-key-secret", "admin-copy-status", "admin-revoke-dialog",
    "admin-confirm-revoke", "admin-copy-key", "admin-close-key", "admin-revoke-description",
    "admin-revoke-id", "admin-cancel-revoke"
  ].map(id => [id, new Element()]));
  elements["admin-confirm-revoke"].disabled = false;
  elements["admin-revoke-dialog"].querySelector = () => (elements.revokeError ??= new Element());
  const forms = {
    "admin-company-select": select.element,
    "admin-company-form": company.element,
    ...elements
  };
  globalThis.document = {
    querySelector: selector => selector === ".admin-layout" ? { dataset: { uiRoot: root } } : { content: "csrf" },
    getElementById: id => forms[id],
    querySelectorAll: selector => selector === "form[data-kind]"
      ? [platformKey.element, companyKey.element] : [revoke]
  };
  globalThis.FormData = class {
    constructor(element) { this.values = element.values; }
    get(name) { return this.values[name]?.[0]; }
    getAll(name) { return this.values[name] || []; }
    *[Symbol.iterator]() {
      for (const [name, values] of Object.entries(this.values)) yield [name, values[0]];
    }
  };
  const navigation = [];
  globalThis.window = { location: {
    assign: address => navigation.push(address), reload: () => navigation.push("reload")
  } };
  const requests = [];
  let result = { issuer_id: issuerId };
  let status = 200;
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options, payload: JSON.parse(options.body) });
    return { ok: status < 400, status, json: async () => result };
  };
  await import(`../../src/invoices/ui/admin.js?instance=${++instance}`);
  return {
    select, company, platformKey, companyKey, revoke, elements, requests, navigation,
    respond(body, code = 200) { result = body; status = code; }
  };
}

test("Unternehmen öffnen und anlegen verwendet die aktuelle Unternehmensadresse", async () => {
  const ui = await setup();
  await ui.select.element.emit("submit");
  await ui.company.element.emit("submit");
  assert.equal(ui.requests[0].url, `${root}/admin/select`);
  assert.deepEqual(ui.requests[0].payload, { external_id: "firma" });
  assert.equal(ui.requests[0].options.headers["X-CSRF-Token"], "csrf");
  assert.equal(ui.requests[1].url, `${root}/admin/companies`);
  assert.deepEqual(ui.requests[1].payload, { external_id: "firma", name: "Testfirma", country: "DE" });
  assert.deepEqual(ui.navigation, [`${root}/`, `${root}/issuer`]);
});

test("Leere Steuerangaben fehlen beim Anlegen eines Unternehmens", async () => {
  const ui = await setup();
  ui.company.element.values.tax_number = [""];
  ui.company.element.values.vat_id = [""];
  await ui.company.element.emit("submit");
  assert.equal(Object.hasOwn(ui.requests[0].payload, "tax_number"), false);
  assert.equal(Object.hasOwn(ui.requests[0].payload, "vat_id"), false);
});

test("Schlüssel erscheint einmalig und wird beim Schließen entfernt", async () => {
  const ui = await setup();
  ui.respond({ key: "synthetischer-schluessel", digest: "b".repeat(64) });
  await ui.platformKey.element.emit("submit");
  assert.deepEqual(ui.requests[0].payload, { kind: "platform", scopes: ["issuer:create"] });
  assert.equal(ui.elements["admin-key-secret"].value, "synthetischer-schluessel");
  assert.equal(ui.elements["admin-key-dialog"].open, true);
  await ui.elements["admin-close-key"].emit("click");
  assert.equal(ui.elements["admin-key-secret"].value, "");
  assert.deepEqual(ui.navigation, ["reload"]);
});

test("Ohne Berechtigung wird kein Schlüssel erstellt", async () => {
  const ui = await setup();
  ui.companyKey.element.values.scopes = [];
  await ui.companyKey.element.emit("submit");
  assert.equal(ui.requests.length, 0);
  assert.match(ui.companyKey.error.textContent, /mindestens eine Berechtigung/);
});

test("Widerruf erfolgt erst nach Bestätigung", async () => {
  const ui = await setup();
  await ui.revoke.emit("click");
  assert.equal(ui.requests.length, 0);
  await ui.elements["admin-confirm-revoke"].emit("click");
  assert.equal(ui.requests[0].url, `${root}/admin/revoke`);
  assert.deepEqual(ui.requests[0].payload, { kind: "company", digest: "a".repeat(64) });
  assert.deepEqual(ui.navigation, ["reload"]);
});
