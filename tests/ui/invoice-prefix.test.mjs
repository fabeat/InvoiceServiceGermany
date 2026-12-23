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

async function setup(locked = false, initialTaxNumber = "22/123/45678") {
  const prefix = new Element({ name: "invoice_prefix", value: "RE", readOnly: locked });
  const name = new Element({ name: "name", value: "Beispielstudio GmbH" });
  const contacts = ["name", "email", "phone"].map(key => new Element({ name: `contact_${key}` }));
  const category = new Element({ name: "tax_category", value: "standard" });
  const taxNumber = new Element({ name: "tax_number", value: initialTaxNumber });
  const vatId = new Element({ name: "vat_id", value: "" });
  const payment = Object.fromEntries(["iban", "bic", "bank_name"].map(name => [name, new Element({ name })]));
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
    elements: { invoice_prefix: prefix, name, tax_category: category, tax_number: taxNumber, vat_id: vatId, ...payment }
  });
  for (const contact of contacts) profile.elements[contact.name] = contact;
  profile.elements.namedItem = key => profile.elements[key];
  profile.querySelector = selector => selector === ".design-editor" ? design
    : selector === "[data-tax-rate]" ? tax : selector.includes('role="alert"') ? alert : status;
  profile.querySelectorAll = selector => selector.startsWith("[name]")
    ? [prefix, name, category, taxNumber, vatId, ...contacts, ...Object.values(payment)] : [];
  const logo = new Element({ action: "/ui/issuer/logo", elements: { logo: { files: [{}] } } });
  logo.querySelector = () => new Element();
  logo.reset = () => {};
  const elements = {
    "issuer-form": profile, "logo-form": logo, "issuer-version": version,
    "issuer-conflict": conflict, "issuer-prefix-number": number, "issuer-prefix-lock": lock,
    "logo-status": new Element(), "issuer-tax-warning": new Element(), "issuer-founding-notice": new Element()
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
      for (const contact of contacts) yield [contact.name, contact.value];
      yield ["tax_category", category.value];
      yield ["payment_terms_days", "14"];
      for (const field of Object.values(payment)) yield [field.name, field.value];
      yield ["tax_number", taxNumber.value];
      yield ["vat_id", vatId.value];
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
    prefix, name, number, lock, alert, profile, logo, requests, submit, taxNumber, vatId, contacts, payment,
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

test("Leere Steuerangaben werden beim Profilpatch ausdrücklich entfernt", async () => {
  const ui = await setup();
  ui.taxNumber.value = "";
  ui.vatId.value = "de123456789";
  ui.respond({ ok: true, body: {
    version: 2, profile: { invoice_prefix: "RE", name: ui.name.value }, invoice_prefix_locked: false
  } });
  await ui.submit(ui.profile);
  const payload = JSON.parse(ui.requests[0].options.body);
  assert.equal(payload.tax_number, null);
  assert.equal(payload.vat_id, "DE123456789");
});

test("Persönliche Steuer-ID und ungültige Umsatzsteuer-ID werden abgewiesen", async () => {
  const ui = await setup();
  ui.taxNumber.value = "12345678901";
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 0);
  assert.match(ui.alert.textContent, /persönliche Steuer-ID/);
  ui.taxNumber.value = "";
  ui.vatId.value = "DE12345678";
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 0);
  assert.match(ui.alert.textContent, /9 Ziffern/);
});

test("Neue Steuernummern folgen den zulässigen Formaten", async () => {
  await setup();
  const { normalizeTaxIdentifiers } = await import("../../src/invoices/ui/http.js");
  for (const tax of ["22/123/45678", "123/456/78901", "123/4567/8901", "1234567890", "1234567890123", "22 / 123 / 45678"]) {
    assert.equal(normalizeTaxIdentifiers({ tax_number: tax }, false).tax_number, tax.replaceAll(" ", ""));
  }
  for (const tax of ["12345678901", "123456789012", "12/3456/7890", "12345/67890", "22//123/45678"]) {
    assert.throws(() => normalizeTaxIdentifiers({ tax_number: tax }, false));
  }
});

test("Eine unveränderte alte Steuernummer wird ohne erneute Prüfung ausgelassen", async () => {
  const ui = await setup(false, "12345/67890");
  ui.name.value = "Neuer Beispielname";
  ui.respond({ ok: true, body: {
    version: 2, profile: { invoice_prefix: "RE", name: ui.name.value, tax_number: "12345/67890" },
    invoice_prefix_locked: false
  } });
  await ui.submit(ui.profile);
  assert.equal(Object.hasOwn(JSON.parse(ui.requests[0].options.body), "tax_number"), false);
  ui.taxNumber.value = "12345/67891";
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 1);
  assert.match(ui.alert.textContent, /persönliche Steuer-ID/);
});

test("Nur eindeutige Entwurfskonflikte gelten als veralteter Stand", async () => {
  await setup();
  const { isDraftConflict } = await import("../../src/invoices/ui/http.js");
  assert.equal(isDraftConflict({ status: 409, code: "draft_changed" }), true);
  assert.equal(isDraftConflict({ status: 404, code: "draft_missing" }), true);
  assert.equal(isDraftConflict({ status: 409, code: "invoice_conflict" }), false);
  assert.equal(isDraftConflict({ status: 500, code: "draft_changed" }), false);
  assert.equal(isDraftConflict(null), false);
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


test("Profilkontakt wird als Gruppe gespeichert und durch Leeren entfernt", async () => {
  const ui = await setup();
  const [name, email, phone] = ui.contacts;
  name.value = "  Klara  ";
  email.value = "team@example.org";
  const contact = { name: "Klara", email: email.value };
  ui.respond({ ok: true, body: { version: 2, profile: { contact, invoice_prefix: "RE" } } });
  await ui.submit(ui.profile);
  assert.deepEqual(JSON.parse(ui.requests[0].options.body).contact, contact);
  assert.equal(name.value, "Klara");
  assert.equal(phone.value, "");
  name.value = "";
  email.value = "";
  ui.respond({ ok: true, body: { version: 3, profile: { invoice_prefix: "RE" } } });
  await ui.submit(ui.profile);
  assert.equal(JSON.parse(ui.requests[1].options.body).contact, null);
});


test("Fehler im Kontakt fokussiert das betroffene Profilfeld", async () => {
  const ui = await setup();
  const email = ui.contacts[1];
  email.value = "team@intranet";
  ui.respond({ ok: false, status: 422, body: {
    code: "invalid_input", field: "body.contact.email", message: "Bitte prüfen Sie die Eingabe."
  } });
  await ui.submit(ui.profile);
  assert.equal(email.focused, true);
  assert.equal(email.value, "team@intranet");
});

test("Zahlungsdaten werden normalisiert, übernommen und einzeln entfernt", async () => {
  const ui = await setup();
  ui.payment.iban.value = "de00 0000 0000 0000 0000 00";
  ui.payment.bic.value = "  abcdde00xxx  ";
  ui.payment.bank_name.value = "  Beispielbank  ";
  const payment = { iban: "DE00000000000000000000", bic: "ABCDDE00XXX", bank_name: "Beispielbank" };
  ui.respond({ ok: true, body: { version: 2, profile: { invoice_prefix: "RE", ...payment } } });
  await ui.submit(ui.profile);
  const payload = JSON.parse(ui.requests[0].options.body);
  for (const [name, value] of Object.entries(payment)) {
    assert.equal(payload[name], value);
    assert.equal(ui.payment[name].value, value);
  }
  ui.payment.bic.value = "";
  ui.payment.bank_name.value = "";
  ui.respond({ ok: true, body: { version: 3, profile: { invoice_prefix: "RE", iban: payment.iban } } });
  await ui.submit(ui.profile);
  const cleared = JSON.parse(ui.requests[1].options.body);
  assert.equal(cleared.bic, null);
  assert.equal(cleared.bank_name, null);
  assert.equal(ui.payment.bic.value, "");
  assert.equal(ui.payment.bank_name.value, "");
});

test("Profile ohne Bankdaten bleiben speicherbar", async () => {
  const ui = await setup();
  ui.respond({ ok: true, body: { version: 2, profile: { invoice_prefix: "RE", name: ui.name.value } } });
  await ui.submit(ui.profile);
  const payload = JSON.parse(ui.requests[0].options.body);
  assert.deepEqual([payload.iban, payload.bic, payload.bank_name], [null, null, null]);
  assert.equal(ui.payment.bic.value, "");
  assert.equal(ui.payment.bank_name.value, "");
});

test("Ungültige Zahlungsdaten fokussieren das betroffene Feld", async () => {
  const ui = await setup();
  ui.payment.bic.value = "ABCD12ZZ";
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 0);
  assert.equal(ui.payment.bic.focused, true);
  assert.match(ui.alert.textContent, /BIC/);
  ui.payment.bic.value = "ABCDDE00";
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 0);
  assert.equal(ui.payment.iban.focused, true);
  assert.match(ui.alert.textContent, /IBAN/);
  ui.payment.iban.value = "DE00000000000000000000";
  ui.payment.bank_name.value = "Beispiel\tBank";
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 0);
  assert.equal(ui.payment.bank_name.focused, true);
  assert.match(ui.alert.textContent, /Banknamen/);
  ui.payment.bank_name.value = "x".repeat(161);
  await ui.submit(ui.profile);
  assert.equal(ui.requests.length, 0);
});

test("BIC akzeptiert nur ASCII und Banknamen zählen Unicode-Zeichen", async () => {
  await setup();
  const { normalizePaymentDetails, fieldLabel } = await import("../../src/invoices/ui/http.js");
  const iban = "DE00000000000000000000";
  assert.equal(normalizePaymentDetails({ iban, bic: "abcdde00" }).bic, "ABCDDE00");
  const padded = normalizePaymentDetails({ iban, bic: "\u0085testdeff\t", bank_name: "\tBeispielbank\u0085" });
  assert.equal(padded.bic, "TESTDEFF");
  assert.equal(padded.bank_name, "Beispielbank");
  assert.throws(() => normalizePaymentDetails({ iban, bank_name: "\ufeffBank" }), error => error.field === "bank_name");
  for (const bic of ["ABßDDE00", "ABCDDE0", "ABCDDE000", "ABCDDE00XX", "ABCDDE00XXX!", "ABCD1E00"]) {
    assert.throws(() => normalizePaymentDetails({ iban, bic }), error => error.field === "bic");
  }
  assert.equal(normalizePaymentDetails({ iban, bank_name: "😀".repeat(160) }).bank_name.length, 320);
  for (const character of ["\u0000", "\t", "\u00ad", "\u200b", "\u200c", "\u200d", "\u2060", "\u2028", "\u2029", "\u202a", "\u202e", "\u2066", "\u2069", "\ufeff"]) {
    assert.throws(() => normalizePaymentDetails({ iban, bank_name: `Bank${character}Name` }), error => error.field === "bank_name");
  }
  assert.throws(() => normalizePaymentDetails({ bank_name: "Beispielbank" }), error => error.field === "iban");
  assert.equal(fieldLabel("body.bank_name"), "Bankname");
  assert.equal(fieldLabel("body.bic"), "BIC");
});
