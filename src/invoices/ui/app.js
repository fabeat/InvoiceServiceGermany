"use strict";

const csrf = document.querySelector('meta[name="csrf-token"]')?.content;

function showMessage(element, message) {
  if (!element) return;
  element.textContent = message;
  element.hidden = !message;
}

class RequestError extends Error {
  constructor(message, status, code) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function postJson(url, payload, headers = {}) {
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf, ...headers },
      body: JSON.stringify(payload)
    });
  } catch {
    throw new RequestError("Die Verbindung wurde unterbrochen. Bitte versuchen Sie es erneut.", 0);
  }
  if (!response.ok) {
    let problem = {};
    try { problem = await response.json(); } catch { /* The response may not be JSON. */ }
    const message = typeof problem.message === "string" ? problem.message : "Die Anfrage konnte nicht verarbeitet werden.";
    const id = typeof problem.request_id === "string" ? " Vorgangs-ID: " + problem.request_id : "";
    throw new RequestError(message + id, response.status, problem.code);
  }
  return response;
}

function goToInvoice(view) {
  if (!view || typeof view.id !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(view.id)) {
    throw new RequestError("Die Antwort konnte nicht zugeordnet werden. Bitte versuchen Sie es erneut.", 0);
  }
  window.location.assign("/ui/invoices/" + view.id);
}

async function openResult(response) {
  let view;
  try {
    view = await response.json();
  } catch {
    throw new RequestError("Die Antwort konnte nicht zugeordnet werden. Bitte versuchen Sie es erneut.", 0);
  }
  goToInvoice(view);
}

function isUncertain(problem) {
  return problem.status === 0 || problem.status >= 500;
}

let dialogBusy = false;
document.addEventListener("click", event => {
  const opener = event.target.closest("[data-open-dialog]");
  if (opener && !dialogBusy) {
    const dialog = document.getElementById(opener.dataset.openDialog);
    if (dialog && !dialog.open) dialog.showModal();
  }
  const closer = event.target.closest("[data-close-dialog]");
  if (closer && !dialogBusy) closer.closest("dialog")?.close();
});
document.querySelectorAll("dialog").forEach(dialog => {
  dialog.addEventListener("cancel", event => {
    if (dialogBusy) event.preventDefault();
  });
});

const cancelForm = document.getElementById("cancel-form");
if (cancelForm) {
  let cancelKey = crypto.randomUUID();
  let uncertain = false;
  const reason = cancelForm.elements.reason;
  const error = document.getElementById("cancel-error");
  reason.addEventListener("input", () => {
    if (!uncertain) cancelKey = crypto.randomUUID();
  });
  cancelForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (dialogBusy || !cancelForm.reportValidity()) return;
    const value = reason.value.trim();
    if (!value) {
      showMessage(error, "Bitte geben Sie einen Stornogrund ein.");
      return;
    }
    dialogBusy = true;
    const submit = cancelForm.querySelector('[type="submit"]');
    submit.disabled = true;
    reason.readOnly = true;
    showMessage(error, "");
    try {
      const response = await postJson("/ui/invoices/" + cancelForm.dataset.invoiceId + "/cancel", { reason: value }, {
        "Idempotency-Key": cancelKey, "X-Confirm": "cancel"
      });
      await openResult(response);
    } catch (problem) {
      uncertain = isUncertain(problem);
      reason.readOnly = uncertain;
      const retry = uncertain ? " Bitte wiederholen Sie die Bestätigung mit demselben Grund." : "";
      showMessage(error, (problem.message || "Das Storno konnte nicht erstellt werden.") + retry);
    } finally {
      dialogBusy = false;
      submit.disabled = false;
    }
  });
}

const invoiceForm = document.getElementById("invoice-form");
if (invoiceForm) {
  const fields = document.getElementById("form-fields");
  const jsonFields = document.getElementById("json-fields");
  const jsonInput = document.getElementById("json-input");
  const lines = document.getElementById("lines");
  const lineTemplate = document.getElementById("line-template");
  const addLine = document.getElementById("add-line");
  const previewButton = document.getElementById("preview-button");
  const previewPanel = document.getElementById("preview-panel");
  const frame = document.getElementById("preview-frame");
  const openPdf = document.getElementById("preview-open");
  const editorError = document.getElementById("editor-error");
  const issueError = document.getElementById("issue-error");
  const issueDialog = document.getElementById("issue-dialog");
  const issueForm = document.getElementById("issue-form");
  const issueButton = document.getElementById("issue-button");
  const taxCategory = invoiceForm.dataset.taxCategory;
  let mode = "form";
  let revision = 0;
  let previewUrl = null;
  let approved = null;
  let previewBusy = false;
  let uncertainIssue = false;

  function updateLines() {
    const items = Array.from(lines.querySelectorAll(".line-item"));
    items.forEach((item, index) => {
      item.querySelector(".line-number").textContent = String(index + 1);
      const remove = item.querySelector(".remove-line");
      remove.disabled = items.length === 1;
      remove.setAttribute("aria-label", "Position " + (index + 1) + " entfernen");
    });
    addLine.disabled = items.length >= 100;
  }

  function appendLine(line = {}) {
    const fragment = lineTemplate.content.cloneNode(true);
    const item = fragment.querySelector(".line-item");
    const values = {
      description: line.description ?? "",
      quantity: line.quantity ?? "1",
      unit: line.unit ?? "HUR",
      price: line.unit_net_cents ? (Math.floor(line.unit_net_cents / 100) + "," + String(line.unit_net_cents % 100).padStart(2, "0")) : ""
    };
    Object.entries(values).forEach(([name, value]) => { item.querySelector('[data-line="' + name + '"]').value = value; });
    item.querySelector(".remove-line").addEventListener("click", () => {
      if (uncertainIssue) return;
      item.remove();
      updateLines();
      invalidate();
      addLine.focus();
    });
    lines.appendChild(fragment);
    updateLines();
  }

  function clearPreview() {
    approved = null;
    previewPanel.hidden = true;
    frame.removeAttribute("src");
    openPdf.removeAttribute("href");
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    showMessage(issueError, "");
  }

  function invalidate() {
    revision += 1;
    clearPreview();
    showMessage(editorError, "");
  }

  function parsePrice(input, allowBlank) {
    const value = input.value.trim();
    if (!value && allowBlank) return 0;
    const match = /^(\d{1,7})(?:[,.](\d{1,2}))?$/.exec(value);
    const cents = match ? Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0")) : 0;
    if (!match || cents < 1 || cents > 999999999) {
      input.setCustomValidity("Bitte geben Sie einen positiven Nettopreis mit höchstens zwei Nachkommastellen ein.");
      input.reportValidity();
      throw new Error("Bitte prüfen Sie die Preise der Positionen.");
    }
    return cents;
  }

  function readForm(allowBlank = false) {
    const get = name => invoiceForm.querySelector('[data-field="' + name + '"]').value.trim();
    const entries = Array.from(lines.querySelectorAll(".line-item")).map(item => {
      const field = name => item.querySelector('[data-line="' + name + '"]');
      const quantity = field("quantity");
      const normalized = quantity.value.trim().replace(",", ".");
      if (!allowBlank && (!/^(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,4})?$/.test(normalized) || !/[1-9]/.test(normalized))) {
        quantity.setCustomValidity("Bitte geben Sie eine positive Menge mit höchstens vier Nachkommastellen ein.");
        quantity.reportValidity();
        throw new Error("Bitte prüfen Sie die Mengen der Positionen.");
      }
      return {
        description: field("description").value.trim(),
        quantity: normalized,
        unit: field("unit").value,
        unit_net_cents: parsePrice(field("price"), allowBlank),
        tax_category: taxCategory
      };
    });
    return {
      schema_version: "1",
      external_reference: get("external_reference") || null,
      customer: {
        name: get("customer.name"), street: get("customer.street"),
        postal_code: get("customer.postal_code"), city: get("customer.city"),
        country: get("customer.country"), capacity: get("customer.capacity")
      },
      currency: "EUR",
      service_period: { start: get("service_period.start"), end: get("service_period.end") },
      lines: entries,
      payment_terms_days: get("payment_terms_days") === "" ? null : Number(get("payment_terms_days")),
      template: { id: invoiceForm.querySelector('input[name="template"]:checked').value }
    };
  }

  function fillForm(data) {
    const keys = (value, allowed) => value && typeof value === "object" && !Array.isArray(value) &&
      Object.keys(value).every(key => allowed.includes(key));
    if (!keys(data, ["schema_version", "external_reference", "customer", "currency", "service_period", "lines", "payment_terms_days", "template"]) ||
        data.schema_version !== "1" || data.currency !== "EUR" ||
        !keys(data.customer, ["name", "street", "postal_code", "city", "country", "capacity"]) ||
        !keys(data.service_period, ["start", "end"]) || !keys(data.template, ["id"]) ||
        !["classic", "modern", "minimal"].includes(data.template.id) ||
        data.customer.country !== "DE" || !["business", "private"].includes(data.customer.capacity) ||
        !Array.isArray(data.lines) || data.lines.length < 1 || data.lines.length > 100 ||
        !data.lines.every(line => keys(line, ["description", "quantity", "unit", "unit_net_cents", "tax_category"]) &&
          ["HUR", "C62"].includes(line.unit) && line.tax_category === taxCategory &&
          Number.isSafeInteger(line.unit_net_cents) && line.unit_net_cents >= 0 && line.unit_net_cents <= 999999999) ||
        !Number.isInteger(data.payment_terms_days) || data.payment_terms_days < 0 || data.payment_terms_days > 365) {
      throw new Error("Diese JSON-Daten lassen sich nicht vollständig im Formular darstellen.");
    }
    invoiceForm.querySelectorAll("[data-field]").forEach(input => {
      const parts = input.dataset.field.split(".");
      const value = parts.length === 2 ? data[parts[0]]?.[parts[1]] : data[parts[0]];
      input.value = value ?? "";
    });
    invoiceForm.querySelectorAll('input[name="template"]').forEach(input => { input.checked = input.value === data.template.id; });
    lines.replaceChildren();
    data.lines.forEach(appendLine);
  }

  function switchMode(next) {
    if (next === mode || uncertainIssue) return;
    try {
      if (next === "json") {
        jsonInput.value = JSON.stringify(readForm(true), null, 2);
      } else {
        fillForm(JSON.parse(jsonInput.value));
      }
    } catch (problem) {
      showMessage(editorError, problem instanceof SyntaxError ? "Bitte prüfen Sie die JSON-Syntax." : problem.message);
      return;
    }
    mode = next;
    fields.hidden = mode !== "form";
    jsonFields.hidden = mode !== "json";
    invoiceForm.querySelectorAll("[data-mode]").forEach(button => {
      const active = button.dataset.mode === mode;
      button.classList.toggle("active", active);
      button.setAttribute("aria-pressed", String(active));
    });
    invalidate();
  }

  appendLine();
  addLine.addEventListener("click", () => {
    if (lines.children.length >= 100 || uncertainIssue) return;
    appendLine();
    invalidate();
    lines.lastElementChild.querySelector('[data-line="description"]').focus();
  });
  invoiceForm.querySelectorAll("[data-mode]").forEach(button => {
    button.addEventListener("click", () => switchMode(button.dataset.mode));
  });
  ["input", "change"].forEach(type => invoiceForm.addEventListener(type, event => {
    if (typeof event.target.setCustomValidity === "function") event.target.setCustomValidity("");
    invalidate();
  }));

  invoiceForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (previewBusy || uncertainIssue) return;
    showMessage(editorError, "");
    if (mode === "form") {
      const inputs = Array.from(fields.querySelectorAll("input, select, textarea"));
      const invalid = inputs.find(input => !input.checkValidity());
      if (invalid) {
        invalid.reportValidity();
        return;
      }
    }
    let payload;
    try {
      payload = mode === "form" ? readForm() : JSON.parse(jsonInput.value);
    } catch (problem) {
      showMessage(editorError, problem instanceof SyntaxError ? "Bitte prüfen Sie die JSON-Syntax." : problem.message);
      return;
    }
    clearPreview();
    const currentRevision = revision;
    previewBusy = true;
    previewButton.disabled = true;
    try {
      const response = await postJson("/ui/preview", payload);
      const fingerprint = response.headers.get("X-Preview-Fingerprint");
      if (!fingerprint || !/^[a-f0-9]{64}$/.test(fingerprint)) throw new Error("Die Vorschau konnte nicht geprüft werden.");
      const blob = await response.blob();
      if (revision !== currentRevision) return;
      previewUrl = URL.createObjectURL(blob);
      approved = { payload, fingerprint, key: crypto.randomUUID() };
      frame.src = previewUrl;
      openPdf.href = previewUrl;
      previewPanel.hidden = false;
      previewPanel.scrollIntoView({ behavior: "smooth", block: "start" });
    } catch (problem) {
      if (revision === currentRevision) showMessage(editorError, problem.message || "Die Vorschau konnte nicht erstellt werden.");
    } finally {
      previewBusy = false;
      previewButton.disabled = false;
    }
  });

  issueButton.addEventListener("click", () => {
    if (approved && !issueDialog.open) {
      showMessage(issueError, "");
      issueDialog.showModal();
    }
  });
  issueForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (dialogBusy || !approved) return;
    dialogBusy = true;
    const submit = issueForm.querySelector('[type="submit"]');
    submit.disabled = true;
    invoiceForm.inert = true;
    showMessage(issueError, "");
    try {
      const response = await postJson("/ui/issue", approved.payload, {
        "X-Preview-Fingerprint": approved.fingerprint, "Idempotency-Key": approved.key, "X-Confirm": "issue"
      });
      await openResult(response);
    } catch (problem) {
      uncertainIssue = isUncertain(problem);
      if (problem.code === "preview_changed" || (problem.status === 409 && problem.code === "invoice_conflict")) {
        issueDialog.close();
        clearPreview();
        showMessage(editorError, problem.message + " Bitte erstellen Sie eine neue Vorschau.");
      } else {
        const retry = uncertainIssue ? " Bitte wiederholen Sie die Bestätigung. Derselbe Auftragsschlüssel wird verwendet." : "";
        showMessage(issueError, (problem.message || "Die Rechnung konnte nicht ausgestellt werden.") + retry);
      }
    } finally {
      dialogBusy = false;
      submit.disabled = false;
      invoiceForm.inert = uncertainIssue;
    }
  });
}
