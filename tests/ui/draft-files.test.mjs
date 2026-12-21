import assert from "node:assert/strict";
import test from "node:test";

globalThis.document = { querySelector: () => ({ content: "synthetisch" }) };
const { postDraft, postInvoice, restoreDraftAttachments, RequestError } = await import("../../src/invoices/ui/http.js");

const invoice = { schema_version: "1", customer: { name: "Beispiel GmbH" } };
const metadata = [
  { id: "a1", filename: "Beleg.pdf", description: "Beispielbeleg" },
  { id: "foto", filename: "Bild.jpg", description: null }
];
const files = { a1: btoa("PDF-Inhalt"), foto: btoa("Bildinhalt") };

test("Gespeicherte Anlagen behalten Reihenfolge, Kennungen, Namen, Beschreibungen und Inhalt", async () => {
  const restored = restoreDraftAttachments({ invoice: { ...invoice, attachments: metadata }, files });
  assert.deepEqual(restored.map(({ id, file, description, stripMetadata }) =>
    [id, file.name, file.type, description, stripMetadata]), [
    ["a1", "Beleg.pdf", "application/pdf", "Beispielbeleg", false],
    ["foto", "Bild.jpg", "image/jpeg", "", false]
  ]);
  assert.equal(await restored[0].file.text(), "PDF-Inhalt");
  assert.equal(await restored[1].file.text(), "Bildinhalt");
});

test("Große Entwurfsanlagen beachten die konfigurierte Gesamtgröße vor und nach Base64", () => {
  for (const mib of [5, 10, 20]) {
    const limit = mib * 1024 * 1024;
    const draft = { invoice: { ...invoice, attachments: [metadata[0]] },
      files: { a1: Buffer.alloc(limit, 97).toString("base64") } };
    assert.equal(restoreDraftAttachments(draft, limit)[0].file.size, limit);
    assert.throws(() => restoreDraftAttachments(draft, limit - 1), RequestError);
    assert.throws(() => restoreDraftAttachments({
      invoice: { ...invoice, attachments: metadata }, files: { ...files, ...draft.files }
    }, limit), RequestError);
  }
});

test("Ältere Entwürfe ohne Anlagen bleiben lesbar", () => {
  assert.deepEqual(restoreDraftAttachments({ invoice }), []);
  assert.deepEqual(restoreDraftAttachments({ invoice: { ...invoice, attachments: [] }, files: {} }), []);
});

test("Unvollständige oder beschädigte Anlagen werden abgelehnt", () => {
  const cases = [
    { invoice: { ...invoice, attachments: metadata } },
    { invoice, files },
    { invoice: { ...invoice, attachments: metadata }, files: { ...files, foto: "!!!!" } },
    { invoice: { ...invoice, attachments: metadata }, files: { ...files, foto: "YQ=" } },
    { invoice: { ...invoice, attachments: metadata }, files: { ...files, foto: "YR==" } },
    { invoice: { ...invoice, attachments: [metadata[0], metadata[0]] }, files },
    { invoice: { ...invoice, attachments: [{ ...metadata[0], id: "invoice" }] }, files: { invoice: files.a1 } },
    { invoice: { ...invoice, attachments: [{ ...metadata[0], filename: "../Beleg.pdf" }] }, files: { a1: files.a1 } },
    { invoice: { ...invoice, attachments: [{ ...metadata[0], description: "A\nB" }] }, files: { a1: files.a1 } },
    { invoice: { ...invoice, attachments: null }, files: {} }
  ];
  for (const draft of cases) assert.throws(() => restoreDraftAttachments(draft), RequestError);
});

test("Entwürfe senden ohne Anlagen JSON und mit Anlagen Multipart samt Version", async () => {
  const requests = [];
  globalThis.fetch = async (url, options) => {
    requests.push({ url, options });
    return { ok: true };
  };
  await postDraft("/drafts", invoice, []);
  assert.equal(requests[0].options.headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(requests[0].options.body), { invoice });
  const attachments = restoreDraftAttachments({ invoice: { ...invoice, attachments: metadata }, files });
  attachments[1].stripMetadata = true;
  await postDraft("/drafts/id", invoice, attachments, 2);
  const form = requests[1].options.body;
  assert.deepEqual(JSON.parse(form.get("invoice")), {
    invoice: { ...invoice, attachments: [
      metadata[0], { ...metadata[1], strip_metadata: true }
    ] },
    version: 2
  });
  assert.equal(form.get("a1").name, "Beleg.pdf");
  assert.equal(await form.get("foto").text(), "Bildinhalt");
  await postInvoice("/preview", invoice, attachments);
  assert.deepEqual(JSON.parse(requests[2].options.body.get("invoice")).attachments,
    [metadata[0], { ...metadata[1], strip_metadata: true }]);
});
