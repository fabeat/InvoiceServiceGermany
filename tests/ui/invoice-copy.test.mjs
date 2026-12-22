import assert from "node:assert/strict";
import test from "node:test";

globalThis.document = {
  body: { dataset: { uiRoot: "/ui" } },
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  addEventListener() {}
};

const { validCopySource } = await import("../../src/invoices/ui/app.js");
const { restoreDraftAttachments } = await import("../../src/invoices/ui/http.js");

const invoice = {
  schema_version: "1",
  currency: "EUR",
  customer: {
    name: "Beispiel GmbH", street: "Musterweg 1", postal_code: "10115",
    city: "Berlin", country: "DE", capacity: "business", contact: { email: "kunde@example.org" }
  },
  service_period: { start: "2025-01-01", end: "2025-01-31" },
  lines: [{
    description: "Beratung", quantity: "2.5", unit: "HUR", unit_net_cents: 10000,
    discount_percent: "5", tax_category: "standard"
  }]
};
const full = {
  number: "RE-2025-1", mode: "full",
  invoice: {
    ...invoice, payment_terms_days: 14, template: { id: "modern" },
    seller_contact: { name: "Beispielkontakt" },
    attachments: [{ id: "a1", filename: "Beleg.pdf", description: "Anlage" }]
  },
  files: { a1: btoa("Synthetische Datei") }
};
const customer = {
  number: "RE-2025-1", mode: "customer",
  invoice: {
    ...invoice, service_period: { start: "2026-12-21", end: "2026-12-21" },
    lines: [{ description: "", quantity: "1", unit: "HUR", unit_net_cents: 0, tax_category: "standard" }]
  },
  files: {}
};

test("Beide Kopierarten akzeptieren vollständige synthetische Quellen", async () => {
  assert.equal(validCopySource(customer), true);
  assert.equal(validCopySource(full), true);
  const [attachment] = restoreDraftAttachments(full);
  assert.equal(attachment.file.name, "Beleg.pdf");
  assert.equal(await attachment.file.text(), "Synthetische Datei");
});

test("Unvollständige Quellen und Verwechslungen mit gespeicherten Entwürfen werden gesperrt", () => {
  for (const source of [
    null, {}, { ...full, id: "abc", version: 1 }, { ...full, mode: "other" },
    { ...full, number: "" }, { ...full, files: null },
    { ...full, invoice: { ...full.invoice, template: null } },
    { ...full, invoice: { ...full.invoice, attachments: undefined } },
    { ...full, invoice: { ...full.invoice, external_reference: "Alte Referenz" } },
    { ...full, invoice: { ...full.invoice, payment_terms_days: null } },
    { ...full, invoice: { ...full.invoice, lines: [{ ...invoice.lines[0], unit_net_cents: 0 }] } },
    { ...full, invoice: { ...full.invoice, lines: [{ ...invoice.lines[0], quantity: "bad" }] } },
    { ...customer, files: full.files }, { ...customer, invoice: full.invoice },
    { ...customer, invoice: { ...customer.invoice, lines: [{ ...customer.invoice.lines[0], discount_percent: "5" }] } }
  ]) assert.equal(validCopySource(source), false);
});

test("Fehlende oder beschädigte Anlagen verhindern die Übernahme", () => {
  for (const files of [{}, { a1: "!!!!" }, { a1: full.files.a1, extra: "YQ==" }]) {
    assert.throws(() => restoreDraftAttachments({ ...full, files }));
  }
});
