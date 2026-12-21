import { createDesign } from "./design.js";
import { bindCodepointLimits, fieldLabel, isDraftConflict, postDraft, postInvoice, postJson, RequestError, restoreDraftAttachments, showMessage } from "./http.js";
import { createTaxRate, validRate } from "./tax-rate.js";

const lineUnits = ["HUR", "C62", "DAY", "WEE", "MON", "ANN", "KMT", "MIN", "LS"];

export function validQuantity(value, unit) {
  if (typeof value !== "string") return false;
  if (unit === "LS") return /^[1-9][0-9]{0,5}(?:\.0{1,4})?(?![\s\S])/.test(value);
  return /^(?:0|[1-9][0-9]{0,5})(?:\.[0-9]{1,4})?(?![\s\S])/.test(value) && /[1-9]/.test(value);
}

export function validDiscount(value) {
  return typeof value === "string" &&
    /^(?:[1-9][0-9]?(?:\.[0-9]{1,2})?|0\.(?:[1-9][0-9]?|0[1-9]))(?![\s\S])/.test(value);
}

export function validCopySource(source) {
  const record = value => value !== null && typeof value === "object" && !Array.isArray(value);
  if (!record(source) || Object.keys(source).some(key => !["number", "mode", "invoice", "files"].includes(key)) ||
      typeof source.number !== "string" || !source.number.trim() || !["customer", "full"].includes(source.mode) ||
      !record(source.invoice) || !record(source.files)) return false;
  const invoice = source.invoice;
  if (invoice.schema_version !== "1" || invoice.currency !== "EUR" || !record(invoice.customer) ||
      !["name", "street", "postal_code", "city"].every(key =>
        typeof invoice.customer[key] === "string" && invoice.customer[key].trim()) ||
      !record(invoice.service_period) || typeof invoice.service_period.start !== "string" ||
      typeof invoice.service_period.end !== "string" || invoice.service_period.start > invoice.service_period.end ||
      !Array.isArray(invoice.lines) || !invoice.lines.length || invoice.lines.length > 100) return false;
  if (source.mode === "customer") {
    const line = invoice.lines[0];
    return Object.keys(source.files).length === 0 && !invoice.attachments &&
      !invoice.external_reference && !invoice.seller_contact && invoice.template === undefined &&
      invoice.payment_terms_days === undefined && invoice.lines.length === 1 &&
      record(line) && Object.keys(line).every(key => ["description", "quantity", "unit", "unit_net_cents", "tax_category"].includes(key)) &&
      line.description === "" && line.quantity === "1" && line.unit === "HUR" && line.unit_net_cents === 0 &&
      ["standard", "small_business"].includes(line.tax_category);
  }
  return record(invoice.template) && typeof invoice.template.id === "string" && Array.isArray(invoice.attachments) &&
    invoice.external_reference == null &&
    Number.isInteger(invoice.payment_terms_days) &&
    invoice.payment_terms_days >= 0 && invoice.payment_terms_days <= 365 &&
    invoice.lines.every(line => record(line) && typeof line.description === "string" && line.description.trim() &&
      lineUnits.includes(line.unit) && validQuantity(line.quantity, line.unit) &&
      Number.isSafeInteger(line.unit_net_cents) && line.unit_net_cents > 0 && line.unit_net_cents <= 999999999 &&
      (line.discount_percent == null || validDiscount(line.discount_percent)));
}

function decimalInput(value) {
  return value.trim().replace(",", ".");
}

const uiRoot = document.body.dataset.uiRoot;

function goToInvoice(view) {
  if (!view || typeof view.id !== "string" || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(view.id)) {
    throw new RequestError("Die Antwort konnte nicht zugeordnet werden. Bitte versuchen Sie es erneut.", 0);
  }
  window.location.replace(`${uiRoot}/invoices/${view.id}`);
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

const copyInvoiceId = document.getElementById("copy-invoice-id");
if (copyInvoiceId) {
  copyInvoiceId.disabled = false;
  const invoiceId = document.getElementById("invoice-id");
  const copyStatus = document.getElementById("copy-status");
  copyInvoiceId.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(invoiceId.value);
      showMessage(copyStatus, "Beleg-ID wurde kopiert.");
    } catch {
      invoiceId.focus();
      invoiceId.select();
      showMessage(copyStatus, "Beleg-ID ist markiert und kann kopiert werden.");
    }
  });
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

const copyOpener = document.querySelector('[data-open-dialog="copy-dialog"]');
if (copyOpener) copyOpener.disabled = false;

const cancelForm = document.getElementById("cancel-form");
if (cancelForm) {
  document.querySelector('[data-open-dialog="cancel-dialog"]').disabled = false;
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
      const response = await postJson(`${uiRoot}/invoices/${cancelForm.dataset.invoiceId}/cancel`, { reason: value }, {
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

const draftDeleteDialog = document.getElementById("draft-delete-dialog");
if (draftDeleteDialog) {
  const confirm = document.getElementById("draft-delete-confirm");
  const error = document.getElementById("draft-delete-error");
  let selected = null;
  for (const button of document.querySelectorAll("[data-draft-delete]")) {
    button.addEventListener("click", () => {
      if (dialogBusy) return;
      selected = { id: button.dataset.draftDelete, version: Number(button.dataset.draftVersion) };
      showMessage(error, "");
      draftDeleteDialog.showModal();
    });
  }
  draftDeleteDialog.addEventListener("close", () => { selected = null; });
  confirm.addEventListener("click", async () => {
    if (!selected || dialogBusy) return;
    dialogBusy = true;
    confirm.disabled = true;
    showMessage(error, "");
    try {
      await postJson(`${uiRoot}/drafts/${selected.id}/delete`, { version: selected.version });
      window.location.reload();
    } catch (problem) {
      const hint = problem.status === 409 || isUncertain(problem)
        ? " Bitte laden Sie die Übersicht neu und prüfen Sie den aktuellen Stand." : "";
      showMessage(error, (problem.message || "Der Entwurf konnte nicht gelöscht werden.") + hint);
    } finally {
      dialogBusy = false;
      confirm.disabled = false;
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
  const workspace = document.getElementById("editor-workspace");
  const previewBack = document.getElementById("preview-back");
  const previewTitle = document.getElementById("preview-title");
  const frame = document.getElementById("preview-frame");
  const openPdf = document.getElementById("preview-open");
  const editorError = document.getElementById("editor-error");
  const editorErrorMessage = document.getElementById("editor-error-message");
  const editorErrorLink = document.getElementById("editor-error-link");
  const issueError = document.getElementById("issue-error");
  const issueDialog = document.getElementById("issue-dialog");
  const issueForm = document.getElementById("issue-form");
  const issueButton = document.getElementById("issue-button");
  const issueRecovery = document.getElementById("issue-recovery");
  const recovery = document.getElementById("recovery");
  const draftSave = document.getElementById("draft-save");
  const draftCopy = document.getElementById("draft-copy");
  const draftStatus = document.getElementById("draft-status");
  const draftCheck = document.getElementById("draft-check");
  let draft = null;
  let copySource = null;
  let draftLoadFailed = false;
  let copyLoadFailed = false;
  try {
    draft = JSON.parse(invoiceForm.dataset.draft || "null");
  } catch {
    draftLoadFailed = true;
  }
  try {
    copySource = JSON.parse(invoiceForm.dataset.copySource || "null");
    const query = new URLSearchParams(window.location.search);
    if (query.has("source_id") || query.has("copy_mode") || copySource !== null) {
      if (!query.has("source_id") || !copySource || query.get("copy_mode") !== copySource.mode) {
        copyLoadFailed = true;
      }
    }
  } catch {
    copyLoadFailed = true;
  }
  let draftBusy = false;
  let draftConflict = false;
  let foundingMode = invoiceForm.dataset.foundingMode === "true";
  const attachmentInput = document.getElementById("attachment-input");
  const casefold = JSON.parse(attachmentInput.dataset.casefold);
  const attachmentDrop = document.getElementById("attachment-drop");
  const attachmentList = document.getElementById("attachment-list");
  const attachmentTemplate = document.getElementById("attachment-template");
  const attachmentError = document.getElementById("attachment-error");
  const previewAttachments = document.getElementById("preview-attachments");
  const previewAttachmentList = document.getElementById("preview-attachment-list");
  const attachments = [];
  const sizeLimit = Number(invoiceForm.dataset.maxAttachmentMib) * 1024 * 1024;
  // An issued invoice can predate a reduction of the configured upload limit.
  const archivedSizeLimit = 20 * 1024 * 1024;
  const attachmentBytes = () => attachments.reduce((sum, item) => sum + item.file.size, 0);
  const sizeWarning = () => attachmentBytes() > sizeLimit
    ? `Die übernommenen Anlagen überschreiten die aktuelle Grenze von ${invoiceForm.dataset.maxAttachmentMib} MiB. Bitte entfernen Sie Anlagen.`
    : "";
  let attachmentSequence = 0;
  const storageKey = `isg.issue.${invoiceForm.dataset.scope}`;
  const designRoot = document.querySelector("#invoice-design .design-editor");
  const design = createDesign(designRoot);
  const designUpdate = document.getElementById("design-update");
  let defaultTemplate = JSON.parse(designRoot.dataset.design);
  let designOverridden = false;
  designRoot.addEventListener("input", () => { designOverridden = true; });
  designRoot.addEventListener("change", () => { designOverridden = true; });
  let settingsRequest = null;
  const templateIds = new Set(Array.from(invoiceForm.querySelectorAll('input[name="template"]'), input => input.value));
  let operationKey = null;
  let taxCategory = invoiceForm.dataset.taxCategory;
  let defaultTaxRate = JSON.parse(invoiceForm.dataset.defaultTaxRate);
  const contactKeys = ["name", "email", "phone"];
  const sellerMode = document.getElementById("seller-contact-mode");
  const sellerFields = document.getElementById("seller-contact-fields");
  const profileContactText = document.getElementById("seller-contact-profile");
  let profileContact = JSON.parse(invoiceForm.dataset.profileContact);
  let sellerCustomInitialized = false;
  const checkContactLimits = bindCodepointLimits(invoiceForm);

  function contactInput(side, key) {
    return invoiceForm.querySelector(`[data-contact="${side}.${key}"]`);
  }

  function contactPath(input) {
    const [side, key] = (input.dataset.contact || "").split(".");
    return side === "customer" ? `customer.contact.${key}` : side === "seller" ? `seller_contact.${key}` : null;
  }

  function readContact(side) {
    const values = Object.fromEntries(contactKeys.map(key => [key, contactInput(side, key).value.trim()])
      .filter(([, value]) => value));
    return Object.keys(values).length ? values : undefined;
  }

  function writeContact(side, contact) {
    contactKeys.forEach(key => { contactInput(side, key).value = contact?.[key] ?? ""; });
    checkContactLimits();
  }

  function contactText(contact) {
    return contactKeys.map(key => contact?.[key] ?? "").filter(Boolean).join(" · ");
  }

  function updateSellerMode() {
    const custom = sellerMode.value === "custom";
    if (custom && !sellerCustomInitialized) {
      writeContact("seller", profileContact);
      sellerCustomInitialized = true;
    }
    sellerFields.hidden = !custom;
    contactKeys.forEach(key => { contactInput("seller", key).disabled = !custom; });
  }

  function setSellerContact(contact) {
    sellerMode.value = contact === "none" ? "none" : contact ? "custom" : "profile";
    sellerCustomInitialized = sellerMode.value === "custom";
    writeContact("seller", sellerCustomInitialized ? contact : null);
    updateSellerMode();
  }

  sellerMode.addEventListener("change", updateSellerMode);
  updateSellerMode();
  const lineRates = new WeakMap();
  const taxUpdate = document.getElementById("tax-update");
  let mode = "form";
  let revision = 0;
  let previewUrl = null;
  let approved = null;
  let previewBusy = false;
  let uncertainIssue = false;
  let errorTarget = null;

  function markEdited() {
    invalidate();
    if (draft && !draftLoadFailed && !draftConflict && !uncertainIssue) {
      showMessage(draftStatus, "Ungespeicherte Änderungen.");
    }
  }

  function fileSize(bytes) {
    const format = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 2 });
    if (bytes >= 1024 * 1024) return `${format.format(bytes / (1024 * 1024))} MiB`;
    if (bytes >= 1024) return `${format.format(bytes / 1024)} KiB`;
    return `${format.format(bytes)} Byte`;
  }

  const attachmentControls = /[\p{Cc}\u202a-\u202e\u2066-\u2069]/u;

  function attachmentExtension(file) {
    return file.name.split(".").pop().toLowerCase();
  }

  function convertsImage(file) {
    return ["heic", "heif"].includes(attachmentExtension(file));
  }

  function outputName(file) {
    return convertsImage(file) ? file.name.replace(/\.[^.]+$/, ".jpg") : file.name;
  }

  function foldFilename(name) {
    return Array.from(name, character => casefold[character] ?? character).join("");
  }

  function updateAttachmentOrder() {
    Array.from(attachmentList.children).forEach((row, index) => {
      const name = attachments[index].file.name;
      row.querySelector(".attachment-position").textContent = `Anlage ${index + 1} ·`;
      const up = row.querySelector(".move-attachment-up");
      const down = row.querySelector(".move-attachment-down");
      up.disabled = index === 0;
      down.disabled = index === attachments.length - 1;
      up.setAttribute("aria-label", `${name} nach oben verschieben`);
      down.setAttribute("aria-label", `${name} nach unten verschieben`);
    });
  }

  function moveAttachment(row, direction) {
    if (uncertainIssue || dialogBusy) return;
    const index = Array.from(attachmentList.children).indexOf(row);
    const next = index + direction;
    if (next < 0 || next >= attachments.length) return;
    const sibling = attachmentList.children[next];
    if (direction < 0) attachmentList.insertBefore(row, sibling);
    else attachmentList.insertBefore(sibling, row);
    const [item] = attachments.splice(index, 1);
    attachments.splice(next, 0, item);
    updateAttachmentOrder();
    markEdited();
    const move = row.querySelector(direction < 0 ? ".move-attachment-up" : ".move-attachment-down");
    (move.disabled ? row.querySelector(".attachment-description") : move).focus();
  }

  function appendAttachment(item) {
    const { file } = item;
    attachments.push(item);
    const fragment = attachmentTemplate.content.cloneNode(true);
    const row = fragment.querySelector(".attachment-item");
    row.querySelector(".attachment-name").textContent = file.name;
    row.querySelector(".attachment-size").textContent = fileSize(file.size);
    if (convertsImage(file)) {
      const conversion = row.querySelector(".attachment-conversion");
      conversion.textContent = `Ausgabe als ${outputName(file)} ohne Quellmetadaten.`;
      conversion.hidden = false;
    }
    const strip = row.querySelector(".strip-metadata");
    if (["jpg", "jpeg", "png"].includes(attachmentExtension(file))) {
      strip.closest("label").hidden = false;
      strip.checked = item.stripMetadata;
      strip.setAttribute("aria-label", `Bildmetadaten für ${file.name} entfernen`);
      strip.addEventListener("change", () => {
        item.stripMetadata = strip.checked;
        markEdited();
      });
    }
    row.querySelector(".move-attachment-up").addEventListener("click", () => moveAttachment(row, -1));
    row.querySelector(".move-attachment-down").addEventListener("click", () => moveAttachment(row, 1));
    const description = row.querySelector(".attachment-description");
    description.value = item.description;
    description.setAttribute("aria-label", `Beschreibung für ${file.name} (optional)`);
    description.addEventListener("input", () => {
      item.description = description.value;
      const invalid = Array.from(description.value).length > 160 || attachmentControls.test(description.value);
      description.setCustomValidity(invalid ? "Bitte geben Sie höchstens 160 Zeichen ohne Steuerzeichen ein." : "");
      markEdited();
    });
    const remove = row.querySelector(".remove-attachment");
    remove.setAttribute("aria-label", `${file.name} entfernen`);
    remove.addEventListener("click", () => {
      if (uncertainIssue || dialogBusy) return;
      attachments.splice(attachments.indexOf(item), 1);
      row.remove();
      updateAttachmentOrder();
      showMessage(attachmentError, sizeWarning());
      markEdited();
      attachmentInput.focus();
    });
    attachmentList.appendChild(fragment);
    updateAttachmentOrder();
  }

  function addAttachments(files) {
    if (uncertainIssue || dialogBusy) return;
    const problems = [];
    for (const file of files) {
      const output = outputName(file);
      const foldedOutput = foldFilename(output);
      const duplicate = attachments.find(item => foldFilename(outputName(item.file)) === foldedOutput);
      if (!/^[^\s./\\:"<>|?*][^/\\:"<>|?*]*\.(?:pdf|jpe?g|png|heic|heif)$/iu.test(file.name) || file.name !== file.name.trim() ||
          attachmentControls.test(file.name) ||
          Array.from(file.name).length > 120 || file.size === 0) {
        problems.push("Bitte wählen Sie nicht leere PDF- oder Bilddateien mit gültigem Dateinamen bis 120 Zeichen.");
      } else if (duplicate) {
        problems.push(`Der Ausgabedateiname „${output}“ ist bereits durch „${duplicate.file.name}“ belegt. Bitte wählen Sie unterschiedliche Dateinamen.`);
      } else if (attachments.length >= 5 || attachmentBytes() + file.size > sizeLimit) {
        problems.push(`Es sind höchstens 5 Dateien mit insgesamt ${invoiceForm.dataset.maxAttachmentMib} MiB möglich.`);
      } else {
        let id;
        do { id = `a${++attachmentSequence}`; } while (attachments.some(item => item.id === id));
        appendAttachment({ id, file, description: "", stripMetadata: false });
        markEdited();
      }
    }
    showMessage(attachmentError, [...new Set(problems)].join(" "));
  }

  attachmentInput.addEventListener("change", () => {
    addAttachments(Array.from(attachmentInput.files));
    attachmentInput.value = "";
  });
  for (const type of ["dragenter", "dragover", "dragleave", "drop"]) {
    attachmentDrop.addEventListener(type, event => {
      event.preventDefault();
      if (type === "dragenter" || type === "dragover") attachmentDrop.classList.add("drag-active");
      else if (type === "drop" || !attachmentDrop.contains(event.relatedTarget)) attachmentDrop.classList.remove("drag-active");
      if (type === "drop") addAttachments(Array.from(event.dataTransfer.files));
    });
  }
  // Dropping a file outside the selection area must not navigate away from the draft.
  document.addEventListener("dragover", event => {
    if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
  });
  document.addEventListener("drop", event => {
    if (event.dataTransfer?.types.includes("Files")) event.preventDefault();
  });

  function showAttachmentPreview(items) {
    previewAttachmentList.replaceChildren();
    for (const item of items) {
      const row = document.createElement("li");
      const name = document.createElement("strong");
      name.textContent = `${outputName(item.file)} · Uploadgröße: ${fileSize(item.file.size)}`;
      row.appendChild(name);
      if (convertsImage(item.file) || item.stripMetadata) {
        const note = document.createElement("p");
        note.textContent = convertsImage(item.file)
          ? `Aus ${item.file.name} als JPG ohne Quellmetadaten ausgegeben.`
          : "Bildmetadaten werden entfernt.";
        row.appendChild(note);
      }
      if (item.description) {
        const description = document.createElement("p");
        description.textContent = item.description;
        row.appendChild(description);
      }
      previewAttachmentList.appendChild(row);
    }
    previewAttachments.hidden = !items.length;
  }

  function targetForField(path) {
    if (!path) return null;
    const attachment = /^attachments\.(\d{1,2})(?:\.|$)/.exec(path.replace(/^body\./, ""));
    if (attachment) return attachmentList.children[Number(attachment[1])]?.querySelector(".attachment-description") || attachmentInput;
    if (path === "attachments" || path === "body.attachments") return attachmentInput;
    if (mode === "json") return jsonInput;
    const name = path.replace(/^body\./, "");
    const contact = /^(customer\.contact|seller_contact)(?:\.Contact)?(?:\.(name|email|phone))?$/.exec(name);
    if (contact) {
      if (contact[1] === "seller_contact" && sellerMode.value !== "custom") return sellerMode;
      if (contact[1] === "seller_contact" && !contact[2]) return contactInput("seller", "name");
      return contactInput(contact[1] === "seller_contact" ? "seller" : "customer", contact[2] || "name");
    }
    const line = /^lines\.(\d{1,2})(?:\.(\w+))?$/.exec(name);
    if (line) {
      const item = lines.querySelectorAll(".line-item")[Number(line[1])];
      if (line[2] === "tax_category") return null;
      if (line[2] === "tax_rate") {
        return item?.querySelector('[data-line="tax_rate_custom"]:not([disabled])') ||
          item?.querySelector('[data-line="tax_rate_mode"]') || null;
      }
      const field = line[2] === "unit_net_cents" ? "price" : line[2] || "quantity";
      return item?.querySelector(`[data-line="${field}"]`) || null;
    }
    if (name === "template.accent") return document.getElementById("template-accent");
    if (name === "template" || name === "template.id") {
      return invoiceForm.querySelector('input[name="template"]:checked');
    }
    if (name === "service_period") return invoiceForm.querySelector('[data-field="service_period.start"]');
    return Array.from(invoiceForm.querySelectorAll("[data-field]"))
      .find(input => input.dataset.field === name) || null;
  }

  function pathForInput(input) {
    if (input.dataset.field) return input.dataset.field;
    if (contactPath(input)) return contactPath(input);
    if (input.hasAttribute("data-design-accent")) return "template.accent";
    if (!input.dataset.line) return null;
    const index = Array.from(lines.querySelectorAll(".line-item")).indexOf(input.closest(".line-item"));
    const field = input.dataset.line === "price" ? "unit_net_cents" :
      input.dataset.line.startsWith("tax_rate_") ? "tax_rate" : input.dataset.line;
    return index < 0 ? null : `body.lines.${index}.${field}`;
  }

  function clearEditorError() {
    if (errorTarget) {
      errorTarget.removeAttribute("aria-invalid");
      const descriptions = (errorTarget.getAttribute("aria-describedby") || "").split(/\s+/)
        .filter(id => id && id !== "editor-error-message");
      if (descriptions.length) errorTarget.setAttribute("aria-describedby", descriptions.join(" "));
      else errorTarget.removeAttribute("aria-describedby");
    }
    errorTarget = null;
    editorErrorLink.hidden = true;
    editorError.hidden = true;
    editorErrorMessage.textContent = "";
  }

  function showEditorError(message, path) {
    clearEditorError();
    const label = fieldLabel(path);
    editorErrorMessage.textContent = label && !message.includes(label) ? `${label} · ${message}` : message;
    editorError.hidden = false;
    errorTarget = targetForField(path);
    if (errorTarget) {
      const designDetails = errorTarget.closest("#invoice-design");
      if (designDetails) designDetails.open = true;
      errorTarget.setAttribute("aria-invalid", "true");
      const descriptions = (errorTarget.getAttribute("aria-describedby") || "").split(/\s+/).filter(Boolean);
      errorTarget.setAttribute("aria-describedby", [...new Set([...descriptions, "editor-error-message"])].join(" "));
      editorErrorLink.hidden = false;
      editorErrorLink.setAttribute("aria-label", label ? `Zum Feld wechseln · ${label}` : "Zum Feld wechseln");
      errorTarget.focus();
    } else {
      editorError.setAttribute("tabindex", "-1");
      editorError.focus();
    }
  }

  editorErrorLink.addEventListener("click", () => errorTarget?.focus());

  function showPreview() {
    previewPanel.hidden = false;
    workspace.classList.add("preview-step");
    previewTitle.focus();
  }

  previewBack.addEventListener("click", () => {
    if (uncertainIssue || dialogBusy) return;
    clearPreview();
    previewButton.focus();
  });
  document.getElementById("reload-issue").addEventListener("click", () => window.location.reload());

  async function recoverIssue() {
    invoiceForm.inert = true;
    try {
      operationKey = sessionStorage.getItem(storageKey);
      if (operationKey) {
        showMessage(recovery, "Der letzte Auftrag wird geprüft …");
        const response = await postJson(`${uiRoot}/issue/status`, {}, { "Idempotency-Key": operationKey });
        const view = await response.json();
        if (view.id !== null) {
          goToInvoice(view);
          sessionStorage.removeItem(storageKey);
          return;
        }
        showMessage(recovery, "Bisher wurde kein Beleg gefunden. Bei erneuter Eingabe wird derselbe Auftragsschlüssel verwendet.");
      }
      invoiceForm.inert = false;
    } catch {
      showMessage(recovery, "Der letzte Auftrag konnte nicht geprüft werden. Bitte erlauben Sie den Sitzungsspeicher und laden Sie die Seite neu.");
    }
  }

  async function refreshSettings(updateTax = false, beforePreview = false, beforeIssue = false) {
    if (!settingsRequest) {
      settingsRequest = (async () => {
        const response = await fetch(`${uiRoot}/form-settings`, { cache: "no-store", redirect: "error" });
        if (!response.ok) throw new Error();
        const settings = await response.json();
        if (settings.scope !== invoiceForm.dataset.scope) throw new Error();
        return settings;
      })();
    }
    try {
      const settings = await settingsRequest;
      if (!updateTax && !beforeIssue && (uncertainIssue || dialogBusy || issueDialog.open)) return false;
      if (typeof settings.founding_mode === "boolean" && foundingMode !== settings.founding_mode) {
        foundingMode = settings.founding_mode;
        document.getElementById("founding-notice").hidden = !foundingMode;
        document.getElementById("preview-founding").hidden = !foundingMode;
        issueButton.disabled = foundingMode;
        invalidate();
      }
      const nextContact = settings.contact ?? null;
      if (contactKeys.some(key => (profileContact?.[key] ?? null) !== (nextContact?.[key] ?? null))) {
        profileContact = nextContact;
        profileContactText.textContent = contactText(profileContact) || "Im Ausstellerprofil ist kein Kontakt hinterlegt.";
        if (mode === "json" || sellerMode.value === "profile") {
          if (updateTax) clearPreview();
          else invalidate();
        }
      }
      if (beforeIssue) return false;
      const changed = taxCategory !== settings.tax_category;
      const applyCategory = updateTax || beforePreview;
      const rateChanged = (!changed || applyCategory) && defaultTaxRate !== (settings.default_tax_rate ?? null);
      if (updateTax || (changed && applyCategory) || rateChanged) {
        taxCategory = settings.tax_category;
        defaultTaxRate = settings.default_tax_rate ?? null;
        document.getElementById("terms").placeholder = `Standard · ${settings.payment_terms_days} Tage`;
        for (const item of lines.querySelectorAll(".line-item")) {
          const control = lineRates.get(item);
          control.setDefault(defaultTaxRate);
          control.enable(taxCategory === "standard");
        }
        if ((changed && applyCategory) || rateChanged) {
          if (updateTax) clearPreview();
          else invalidate();
          showMessage(taxUpdate, "Die Steuervorgaben im Ausstellerprofil wurden aktualisiert. Bitte prüfen Sie die Positionen. Ihre Eingaben bleiben erhalten.");
        }
      }
      const sameTemplate = settings.template?.id === defaultTemplate?.id &&
        (settings.template?.accent ?? null) === (defaultTemplate?.accent ?? null);
      if (settings.template && !sameTemplate) {
        defaultTemplate = settings.template;
        if (!designOverridden) {
          design.set(defaultTemplate);
          if (mode === "form") {
            if (updateTax) clearPreview();
            else invalidate();
          }
        }
        showMessage(designUpdate, !designOverridden && mode === "form"
          ? "Die Gestaltungsvorgabe wurde aus dem Ausstellerprofil aktualisiert."
          : "Die Gestaltungsvorgabe im Ausstellerprofil wurde geändert. Ihre Eingabe bleibt erhalten.");
      }
      return changed && applyCategory;
    } finally {
      settingsRequest = null;
    }
  }

  function refreshOnFocus() {
    if (!document.hidden && !uncertainIssue && !dialogBusy && !issueDialog.open) refreshSettings().catch(() => {});
  }

  window.addEventListener("focus", refreshOnFocus);
  document.addEventListener("visibilitychange", refreshOnFocus);

  async function showValidationError(problem, fallback, currentRevision, afterIssue = false) {
    let message = problem.message || fallback;
    let changed = false;
    if (problem.code === "invalid_lines") {
      try {
        changed = await refreshSettings(true);
        if (changed) {
          const category = taxCategory === "standard" ? "Umsatzsteuer ausweisen" : "Kleinunternehmerregelung";
          const jsonHint = mode === "json" ? " Bitte prüfen Sie die Steuerkategorie in der JSON-Eingabe." : "";
          message = `Die Steuerkategorie wurde geändert (${category}).${jsonHint} ${message}`;
        }
      } catch {
        message += " Die Einstellungen konnten nicht geladen werden. Bitte prüfen Sie die Anmeldung.";
      }
    }
    if (revision !== currentRevision) return;
    if (afterIssue) invoiceForm.inert = false;
    if (changed || afterIssue) message += " Bitte prüfen Sie Ihre Eingaben und erstellen Sie eine neue Vorschau.";
    const attachmentError = /^(?:body\.)?attachments(?:\.|$)/.test(problem.field || "");
    showEditorError(message, attachmentError ? problem.field : mode === "json" ? "json" : problem.field);
  }

  function updateLines() {
    const items = Array.from(lines.querySelectorAll(".line-item"));
    items.forEach((item, index) => {
      item.querySelector(".line-number").textContent = String(index + 1);
      const details = item.querySelector('[data-line="details"]');
      const help = item.querySelector(".field-help");
      const label = item.querySelector(".line-details label");
      details.id = `line-details-${index}`;
      help.id = `line-details-help-${index}`;
      label.htmlFor = details.id;
      const descriptions = (details.getAttribute("aria-describedby") || "").split(/\s+/)
        .filter(id => id && !id.startsWith("line-details-help-"));
      details.setAttribute("aria-describedby", [help.id, ...descriptions].join(" "));
      const remove = item.querySelector(".remove-line");
      remove.disabled = items.length === 1;
      remove.setAttribute("aria-label", `Position ${index + 1} entfernen`);
    });
    addLine.disabled = items.length >= 100;
  }

  function appendLine(line) {
    const fragment = lineTemplate.content.cloneNode(true);
    const item = fragment.querySelector(".line-item");
    const values = {
      description: line.description ?? "",
      details: line.details ?? "",
      quantity: line.quantity?.replace(".", ",") ?? "1",
      unit: line.unit ?? "",
      discount_percent: line.discount_percent?.replace(".", ",") ?? "",
      price: line.unit_net_cents ? (`${Math.floor(line.unit_net_cents / 100)},${String(line.unit_net_cents % 100).padStart(2, "0")}`) : ""
    };
    Object.entries(values).forEach(([name, value]) => { item.querySelector(`[data-line="${name}"]`).value = value; });
    const unit = item.querySelector('[data-line="unit"]');
    function updateUnit() {
      const lumpSum = unit.value === "LS";
      item.querySelector("[data-line-quantity-help]").hidden = !lumpSum;
      item.querySelector("[data-line-price-label]").textContent = lumpSum ? "Preis je Pauschale netto (€)" : "Einzelpreis netto (€)";
      validateLineInputs(item);
    }
    updateUnit();
    unit.addEventListener("change", updateUnit);
    const rateRoot = item.querySelector("[data-tax-rate]");
    const rate = createTaxRate(rateRoot, true);
    rate.setDefault(defaultTaxRate);
    rate.set(line.tax_rate);
    rate.enable(taxCategory === "standard");
    lineRates.set(item, rate);
    if (Object.hasOwn(line, "tax_rate") && line.tax_rate === null) item.dataset.explicitNullRate = "true";
    rateRoot.addEventListener("input", () => { delete item.dataset.explicitNullRate; });
    rateRoot.addEventListener("change", () => { delete item.dataset.explicitNullRate; });
    item.querySelector(".remove-line").addEventListener("click", () => {
      if (uncertainIssue) return;
      item.remove();
      updateLines();
      markEdited();
      addLine.focus();
    });
    lines.appendChild(fragment);
    updateLines();
  }

  function clearPreview() {
    approved = null;
    workspace.classList.remove("preview-step");
    previewPanel.hidden = true;
    frame.removeAttribute("src");
    openPdf.removeAttribute("href");
    showAttachmentPreview([]);
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    previewUrl = null;
    showMessage(issueError, "");
  }

  function invalidate() {
    revision += 1;
    clearPreview();
    clearEditorError();
  }

  function parsePrice(input, allowBlank, index) {
    const value = input.value.trim();
    if (!value && allowBlank) return 0;
    const match = /^(\d{1,7})(?:[,.](\d{1,2}))?$/.exec(value);
    const cents = match ? Number(match[1]) * 100 + Number((match[2] || "").padEnd(2, "0")) : 0;
    if (!match || cents < 1 || cents > 999999999) {
      input.setCustomValidity("Bitte geben Sie einen positiven Nettopreis mit höchstens zwei Nachkommastellen ein.");
      input.reportValidity();
      throw new RequestError("Bitte prüfen Sie die Nettopreise der Positionen.", 422, "invalid_input", `body.lines.${index}.unit_net_cents`);
    }
    return cents;
  }

  function detailsError(value) {
    if (Array.from(value).length > 500 || value.split("\n").length > 8) {
      return "Bitte geben Sie höchstens 500 Zeichen und 8 Zeilen ein.";
    }
    for (const character of value) {
      const code = character.codePointAt(0);
      if (code === 0xfeff || (code < 32 && code !== 10) || (code >= 127 && code <= 159) ||
          (code >= 0x2028 && code <= 0x202e) || (code >= 0x2066 && code <= 0x2069)) {
        return "Bitte entfernen Sie nicht unterstützte Steuerzeichen aus der Beschreibung.";
      }
    }
    return "";
  }

  function validateLineInputs(item) {
    const quantity = item.querySelector('[data-line="quantity"]');
    const unit = item.querySelector('[data-line="unit"]').value;
    const discount = item.querySelector('[data-line="discount_percent"]');
    const amount = decimalInput(quantity.value);
    const percent = decimalInput(discount.value);
    quantity.setCustomValidity(amount && !validQuantity(amount, unit)
      ? unit === "LS" ? "Bitte geben Sie eine ganze Anzahl von 1 bis 999.999 Pauschalen ein."
        : "Bitte geben Sie eine positive Menge mit höchstens vier Nachkommastellen ein." : "");
    discount.setCustomValidity(percent && !validDiscount(percent)
      ? "Bitte geben Sie einen Rabatt von 0,01 bis 99,99 % mit höchstens zwei Nachkommastellen ein." : "");
  }

  function readForm(allowBlank = false) {
    const get = name => invoiceForm.querySelector(`[data-field="${name}"]`).value.trim();
    const entries = Array.from(lines.querySelectorAll(".line-item")).map((item, index) => {
      const field = name => item.querySelector(`[data-line="${name}"]`);
      const quantity = field("quantity");
      const normalized = decimalInput(quantity.value);
      const unit = field("unit").value;
      if (!allowBlank && !validQuantity(normalized, unit)) {
        validateLineInputs(item);
        quantity.reportValidity();
        throw new RequestError(quantity.validationMessage || "Bitte prüfen Sie die Mengen der Positionen.", 422, "invalid_input", `body.lines.${index}.quantity`);
      }
      const discount = decimalInput(field("discount_percent").value);
      if (!allowBlank && discount && !validDiscount(discount)) {
        validateLineInputs(item);
        field("discount_percent").reportValidity();
        throw new RequestError("Bitte prüfen Sie den Rabatt der Position.", 422, "invalid_input", `body.lines.${index}.discount_percent`);
      }
      const details = field("details").value;
      const error = detailsError(details);
      if (error) {
        field("details").setCustomValidity(error);
        throw new RequestError(error, 422, "invalid_input", `body.lines.${index}.details`);
      }
      const rate = lineRates.get(item).read();
      if (rate !== null && !validRate(rate)) {
        throw new RequestError("Bitte prüfen Sie den Steuersatz der Position.", 422, "invalid_input", `body.lines.${index}.tax_rate`);
      }
      return {
        description: field("description").value.trim(),
        ...(details.trim() ? { details } : {}),
        quantity: normalized,
        unit,
        unit_net_cents: parsePrice(field("price"), allowBlank, index),
        ...(discount ? { discount_percent: discount } : {}),
        tax_category: taxCategory,
        ...(rate !== null ? { tax_rate: rate } : item.dataset.explicitNullRate && taxCategory === "standard" ? { tax_rate: null } : {})
      };
    });
    const template = designOverridden ? design.read() : undefined;
    const customerContact = readContact("customer");
    const sellerContact = sellerMode.value === "none" ? "none" :
      sellerMode.value === "custom" ? readContact("seller") : undefined;
    if (sellerMode.value === "custom" && !sellerContact) {
      throw new RequestError("Bitte geben Sie mindestens einen Ausstellerkontakt an oder wählen Sie eine andere Vorgabe.", 422, "invalid_input", "seller_contact");
    }
    return {
      schema_version: "1",
      external_reference: get("external_reference") || null,
      ...(sellerContact === undefined ? {} : { seller_contact: sellerContact }),
      customer: {
        name: get("customer.name"), street: get("customer.street"),
        postal_code: get("customer.postal_code"), city: get("customer.city"),
        country: get("customer.country"), capacity: get("customer.capacity"),
        ...(customerContact ? { contact: customerContact } : {})
      },
      currency: "EUR",
      service_period: { start: get("service_period.start"), end: get("service_period.end") },
      lines: entries,
      ...(get("payment_terms_days") === "" ? {} : { payment_terms_days: Number(get("payment_terms_days")) }),
      ...(template ? { template } : {})
    };
  }

  function readJson(forEditing = false) {
    const data = JSON.parse(jsonInput.value);
    if (data && typeof data === "object" && Object.hasOwn(data, "attachments")) {
      throw new RequestError("Bitte verwalten Sie Anlagen über die Dateiauswahl. Entfernen Sie das Feld attachments aus der JSON-Eingabe.", 422, "invalid_input", "json");
    }
    if (!forEditing && Array.isArray(data?.lines) && data.lines.some(line => line?.unit === "LS" && !validQuantity(line.quantity, "LS"))) {
      throw new RequestError("Bitte geben Sie für Pauschalen eine ganze Anzahl von 1 bis 999.999 ein.", 422, "invalid_input", "json");
    }
    if (!forEditing && Array.isArray(data?.lines) && data.lines.some(line => line?.discount_percent != null && !validDiscount(line.discount_percent))) {
      throw new RequestError("Bitte geben Sie Rabatte als Dezimaltext von 0.01 bis 99.99 mit Punkt ein.", 422, "invalid_input", "json");
    }
    return data;
  }

  function fillForm(data) {
    // Text inputs can preserve incomplete numbers, but strip line breaks on assignment.
    const editableNumber = value => typeof value === "string" && !/[\r\n]/.test(value);
    const keys = (value, allowed) => value && typeof value === "object" && !Array.isArray(value) &&
      Object.keys(value).every(key => allowed.includes(key));
    const validContact = value => value == null || (keys(value, contactKeys) &&
      Object.values(value).every(item => item == null || (typeof item === "string" && item.trim())) &&
      Object.values(value).some(item => typeof item === "string" && item.trim()));
    if (Array.isArray(data?.lines) && data.lines.some(line => line?.tax_category !== taxCategory)) {
      throw new Error("Die Steuerkategorie der Positionen muss dem Ausstellerprofil entsprechen. Bitte prüfen Sie die JSON-Daten.");
    }
    const dateValue = value => {
      if (typeof value !== "string" || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith("0000")) return false;
      const date = new Date(`${value}T00:00:00Z`);
      return !Number.isNaN(date.getTime()) && date.toISOString().slice(0, 10) === value;
    };
    const hasTemplate = data?.template !== undefined;
    const template = hasTemplate ? data.template : defaultTemplate;
    const templateId = template?.id === undefined ? "classic" : template.id;
    const days = data?.payment_terms_days;
    if (!keys(data, ["schema_version", "external_reference", "seller_contact", "customer", "currency", "service_period", "lines", "payment_terms_days", "template"]) ||
        data.schema_version !== "1" || data.currency !== "EUR" ||
        !keys(data.customer, ["name", "street", "postal_code", "city", "country", "capacity", "contact"]) ||
        !keys(data.service_period, ["start", "end"]) || !keys(template, ["id", "accent"]) ||
        !["name", "street", "postal_code", "city"].every(key => typeof data.customer[key] === "string") ||
        !dateValue(data.service_period.start) || !dateValue(data.service_period.end) ||
        (data.external_reference != null && typeof data.external_reference !== "string") ||
        !validContact(data.customer.contact) ||
        (data.seller_contact !== "none" && !validContact(data.seller_contact)) ||
        !templateIds.has(templateId) ||
        (template.accent != null && !["teal", "navy", "berry"].includes(template.accent) &&
          !(typeof template.accent === "string" && /^#[0-9a-f]{6}$/i.test(template.accent))) ||
        data.customer.country !== "DE" || !["business", "private"].includes(data.customer.capacity) ||
        !Array.isArray(data.lines) || data.lines.length < 1 || data.lines.length > 100 ||
        !data.lines.every(line => keys(line, ["description", "details", "quantity", "unit", "unit_net_cents", "discount_percent", "tax_category", "tax_rate"]) &&
          typeof line.description === "string" &&
          (line.details == null || (typeof line.details === "string" && line.details.trim() && !detailsError(line.details))) &&
          lineUnits.includes(line.unit) && editableNumber(line.quantity) &&
          (line.discount_percent == null || editableNumber(line.discount_percent)) && line.tax_category === taxCategory &&
          (line.tax_rate == null || (taxCategory === "standard" && validRate(line.tax_rate))) &&
          Number.isSafeInteger(line.unit_net_cents) && line.unit_net_cents >= 0 && line.unit_net_cents <= 999999999) ||
        (days != null && (!Number.isInteger(days) || days < 0 || days > 365))) {
      throw new Error("Diese JSON-Daten lassen sich nicht vollständig im Formular darstellen.");
    }
    invoiceForm.querySelectorAll("[data-field]").forEach(input => {
      const parts = input.dataset.field.split(".");
      const value = parts.length === 2 ? data[parts[0]]?.[parts[1]] : data[parts[0]];
      input.value = value ?? "";
    });
    writeContact("customer", data.customer.contact);
    setSellerContact(data.seller_contact);
    design.set({ id: templateId, accent: template.accent ?? null });
    designOverridden = hasTemplate;
    lines.replaceChildren();
    data.lines.forEach(appendLine);
  }

  async function switchMode(next) {
    if (next === mode || uncertainIssue) return;
    try {
      if (next === "json") {
        jsonInput.value = JSON.stringify(readForm(true), null, 2);
      } else {
        const data = readJson(true);
        if (Array.isArray(data?.lines) && data.lines.some(line => line?.tax_category !== taxCategory)) {
          const current = revision;
          try {
            await refreshSettings(true);
          } catch {
            throw new Error("Die Einstellungen konnten nicht geladen werden. Bitte prüfen Sie die Anmeldung.");
          }
          if (revision !== current || uncertainIssue) return;
        }
        fillForm(data);
      }
    } catch (problem) {
      showEditorError(problem instanceof SyntaxError ? "Bitte prüfen Sie die JSON-Syntax." : problem.message,
        mode === "json" ? "json" : problem.field);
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

  function markDraftConflict(message, checkOverview = false) {
    draftConflict = true;
    draftSave.disabled = true;
    draftCopy.hidden = false;
    draftCheck.hidden = !checkOverview;
    showMessage(draftStatus, message);
  }

  function validDraft(view) {
    return view && typeof view.id === "string" &&
      /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(view.id) &&
      Number.isSafeInteger(view.version) && view.version > 0 &&
      view.invoice && typeof view.invoice === "object" && !Array.isArray(view.invoice);
  }

  function checkAttachments() {
    const warning = sizeWarning();
    if (warning) {
      showEditorError(warning, "attachments");
      return false;
    }
    const invalid = Array.from(attachmentList.querySelectorAll(".attachment-description"))
      .find(input => !input.checkValidity());
    if (!invalid) return true;
    const index = Array.from(attachmentList.children).indexOf(invalid.closest("li"));
    showEditorError(invalid.validationMessage, `attachments.${index}.description`);
    invalid.reportValidity();
    return false;
  }

  async function saveDraft(asNew = false) {
    if (draftBusy || uncertainIssue || previewBusy || dialogBusy || issueDialog.open) return;
    clearEditorError();
    showMessage(draftStatus, "");
    if (!checkAttachments()) return;
    let payload;
    try {
      if (mode === "form") {
        const invalid = Array.from(fields.querySelectorAll("input, select, textarea"))
          .find(input => !input.checkValidity());
        if (invalid) {
          showEditorError(invalid.validity.customError ? invalid.validationMessage : "Bitte prüfen Sie die Eingabedaten.", pathForInput(invalid));
          invalid.reportValidity();
          return;
        }
      }
      payload = mode === "form" ? readForm() : readJson();
    } catch (problem) {
      showEditorError(problem instanceof SyntaxError ? "Bitte prüfen Sie die JSON-Syntax." : problem.message,
        mode === "json" ? "json" : problem.field);
      return;
    }
    draftBusy = true;
    invoiceForm.inert = true;
    try {
      const updating = draft && !asNew;
      const response = await postDraft(updating ? `${uiRoot}/drafts/${draft.id}` : `${uiRoot}/drafts`,
        payload, attachments, updating ? draft.version : undefined);
      const result = await response.json();
      if (!validDraft(result) || (updating && (result.id !== draft.id || result.version <= draft.version))) {
        throw new RequestError("Die Speicherantwort konnte nicht geprüft werden.", 0);
      }
      const saved = restoreDraftAttachments(result, sizeLimit);
      if (saved.length !== attachments.length || saved.some((item, index) =>
        item.id !== attachments[index].id || item.file.name !== outputName(attachments[index].file) ||
        item.description !== attachments[index].description.trim())) {
        throw new RequestError("Die gespeicherten Anlagen konnten nicht geprüft werden.", 0);
      }
      draft = { id: result.id, version: result.version };
      // Converted or sanitized files can differ from the previously approved upload.
      if (saved.length) invalidate();
      attachments.length = 0;
      attachmentList.replaceChildren();
      saved.forEach(appendAttachment);
      draftConflict = false;
      draftSave.disabled = false;
      draftCopy.hidden = true;
      draftCheck.hidden = true;
      draftSave.textContent = "Änderungen speichern";
      if (copySource) {
        copySource = null;
        document.getElementById("copy-source-notice").hidden = true;
        delete invoiceForm.dataset.copySource;
      }
      window.history.replaceState(null, "", `${uiRoot}/new?draft_id=${draft.id}`);
      showMessage(draftStatus, "Entwurf gespeichert. Sie können ihn später in der Übersicht öffnen.");
    } catch (problem) {
      if (isDraftConflict(problem)) {
        markDraftConflict("Der gespeicherte Entwurf wurde inzwischen geändert oder gelöscht. Ihre Eingaben bleiben erhalten. Sie können sie als neuen Entwurf speichern.", true);
      } else if (isUncertain(problem) || !(problem instanceof RequestError)) {
        markDraftConflict("Der Speicherstatus ist unklar. Prüfen Sie zuerst die Entwurfsübersicht in einem neuen Tab. Danach können Sie Ihre Eingaben als neuen Entwurf speichern.", true);
      } else {
        showEditorError(problem.message || "Der Entwurf konnte nicht gespeichert werden.",
          mode === "json" ? "json" : problem.field);
      }
    } finally {
      draftBusy = false;
      invoiceForm.inert = false;
    }
  }

  appendLine({ unit: "HUR" });
  if (draft || copySource || draftLoadFailed || copyLoadFailed) {
    try {
      if (draftLoadFailed || copyLoadFailed || (draft && copySource) ||
          (copySource ? !validCopySource(copySource) : !validDraft(draft))) throw new Error();
      const source = copySource || draft;
      const restored = restoreDraftAttachments(source, copySource ? archivedSizeLimit : sizeLimit);
      const { attachments: _attachments, ...invoice } = source.invoice;
      if (copySource) delete invoice.external_reference;
      restored.forEach(appendAttachment);
      if (copySource) {
        fillForm(invoice);
        showMessage(attachmentError, sizeWarning());
        const note = copySource.mode === "full"
          ? "Prüfen Sie den Leistungszeitraum und die Anlagen. Für „Wie im Profil“ gilt der aktuelle Steuersatz."
          : "Nur Name, Anschrift, Kundentyp und Kontakt wurden übernommen.";
        document.getElementById("copy-source-label").textContent = `Kopie von ${copySource.number}.`;
        document.getElementById("copy-source-check").textContent = note;
        document.getElementById("copy-source-notice").hidden = false;
      } else {
        draftSave.textContent = "Änderungen speichern";
        draft = { id: draft.id, version: draft.version };
        try {
          fillForm(invoice);
        } catch {
          jsonInput.value = JSON.stringify(invoice, null, 2);
          mode = "json";
          fields.hidden = true;
          jsonFields.hidden = false;
          invoiceForm.querySelectorAll("[data-mode]").forEach(button => {
            const active = button.dataset.mode === mode;
            button.classList.toggle("active", active);
            button.setAttribute("aria-pressed", String(active));
          });
          showMessage(draftStatus, "Der Entwurf passt nicht vollständig zu den aktuellen Vorgaben. Bitte prüfen Sie die JSON-Daten.");
        }
      }
    } catch {
      if (copySource || copyLoadFailed) {
        copyLoadFailed = true;
        document.getElementById("copy-load-error").hidden = false;
      } else {
        draftLoadFailed = true;
        document.getElementById("draft-load-error").hidden = false;
      }
    }
  }
  draftSave.addEventListener("click", () => { if (!draftConflict) void saveDraft(); });
  draftCopy.addEventListener("click", () => { void saveDraft(true); });
  if (!draftLoadFailed && !copyLoadFailed) void recoverIssue();
  addLine.addEventListener("click", () => {
    if (lines.children.length >= 100 || uncertainIssue) return;
    appendLine({ unit: "HUR" });
    markEdited();
    lines.lastElementChild.querySelector('[data-line="description"]').focus();
  });
  invoiceForm.querySelectorAll("[data-mode]").forEach(button => {
    button.addEventListener("click", () => switchMode(button.dataset.mode));
  });
  function onEdit(event) {
    if (event.target === attachmentInput || event.target.classList.contains("attachment-description") ||
        event.target.classList.contains("strip-metadata")) return;
    if (typeof event.target.setCustomValidity === "function" && !event.target.hasAttribute("data-max-codepoints") &&
        event.target.dataset.line !== "tax_rate_custom") {
      event.target.setCustomValidity("");
    }
    if (event.target.dataset.line === "details") event.target.setCustomValidity(detailsError(event.target.value));
    if (["quantity", "unit", "discount_percent"].includes(event.target.dataset.line)) {
      validateLineInputs(event.target.closest(".line-item"));
    }
    markEdited();
  }
  invoiceForm.addEventListener("input", onEdit);
  invoiceForm.addEventListener("change", onEdit);

  invoiceForm.addEventListener("submit", async event => {
    event.preventDefault();
    if (previewBusy || uncertainIssue || draftBusy || dialogBusy) return;
    clearEditorError();
    previewBusy = true;
    try {
      if (await refreshSettings(false, true)) {
        const category = taxCategory === "standard" ? "Umsatzsteuer ausweisen" : "Kleinunternehmerregelung";
        const hint = mode === "json" ? " Bitte prüfen Sie die Steuerkategorie in der JSON-Eingabe." : "";
        showEditorError(`Die Steuerkategorie wurde geändert (${category}).${hint} Bitte prüfen Sie die Positionen und erstellen Sie eine neue Vorschau.`, mode === "json" ? "json" : null);
        return;
      }
    } catch {
      showEditorError("Die Ausstellereinstellungen konnten nicht geladen werden. Bitte prüfen Sie die Anmeldung.");
      return;
    } finally {
      previewBusy = false;
    }
    if (!checkAttachments()) return;
    if (mode === "form") {
      const inputs = Array.from(fields.querySelectorAll("input, select, textarea"));
      const invalid = inputs.find(input => !input.checkValidity());
      if (invalid) {
        const isDetails = invalid.dataset.line === "details";
        showEditorError(invalid.validity.customError ? invalid.validationMessage : "Bitte prüfen Sie die Eingabedaten.", pathForInput(invalid));
        if (!isDetails) invalid.reportValidity();
        return;
      }
    }
    let payload;
    try {
      payload = mode === "form" ? readForm() : readJson();
    } catch (problem) {
      showEditorError(problem instanceof SyntaxError ? "Bitte prüfen Sie die JSON-Syntax." : problem.message,
        problem instanceof SyntaxError ? "json" : problem.field);
      return;
    }
    clearPreview();
    const currentRevision = revision;
    previewBusy = true;
    previewButton.disabled = true;
    try {
      const selected = attachments.map(item => ({ ...item }));
      const response = await postInvoice(`${uiRoot}/preview`, payload, selected);
      const fingerprint = response.headers.get("X-Preview-Fingerprint");
      if (!fingerprint || !/^[a-f0-9]{64}$/.test(fingerprint)) throw new Error("Die Vorschau konnte nicht geprüft werden.");
      const blob = await response.blob();
      if (blob.type !== "application/pdf") throw new Error("Die Vorschau ist kein PDF.");
      if (revision !== currentRevision) return;
      previewUrl = URL.createObjectURL(blob);
      approved = { payload, attachments: selected, fingerprint, key: operationKey || crypto.randomUUID() };
      showAttachmentPreview(selected);
      frame.hidden = navigator.pdfViewerEnabled === false;
      if (!frame.hidden) frame.src = `${previewUrl}#toolbar=0&navpanes=0&view=FitH`;
      document.getElementById("preview-fallback").hidden = !frame.hidden;
      openPdf.href = previewUrl;
      showPreview();
    } catch (problem) {
      if (revision !== currentRevision) return;
      await showValidationError(problem, "Die Vorschau konnte nicht erstellt werden.", currentRevision);
    } finally {
      previewBusy = false;
      previewButton.disabled = false;
    }
  });

  async function checkIssueSettings() {
    try {
      await refreshSettings(false, true, true);
    } catch {
      throw new RequestError("Die Ausstellereinstellungen konnten nicht geprüft werden. Bitte versuchen Sie es erneut.", 422);
    }
    if (foundingMode || !approved) {
      throw new RequestError("Die Ausstellereinstellungen wurden geändert. Bitte prüfen Sie eine neue Vorschau.", 422);
    }
    if (draftConflict) {
      throw new RequestError("Bitte speichern Sie den Entwurf als neuen Entwurf oder öffnen Sie den aktuellen Stand.", 422);
    }
  }

  issueButton.addEventListener("click", async () => {
    if (!approved || foundingMode || issueDialog.open || dialogBusy || draftBusy) return;
    dialogBusy = true;
    try {
      await checkIssueSettings();
      showMessage(issueError, "");
      issueDialog.showModal();
    } catch (problem) {
      clearPreview();
      showEditorError(problem.message);
    } finally {
      dialogBusy = false;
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
      if (!uncertainIssue) {
        try {
          await checkIssueSettings();
        } catch (problem) {
          issueDialog.close();
          clearPreview();
          showEditorError(problem.message);
          return;
        }
      }
      try {
        sessionStorage.setItem(storageKey, approved.key);
        operationKey = approved.key;
      } catch {
        showMessage(issueError, "Bitte erlauben Sie den Sitzungsspeicher. Der Auftrag wurde nicht gesendet.");
        return;
      }
      // The draft can be consumed before a lost response reaches the browser.
      if (draft) window.history.replaceState(null, "", `${uiRoot}/new`);
      const response = await postInvoice(`${uiRoot}/issue`, approved.payload, approved.attachments, {
        "X-Preview-Fingerprint": approved.fingerprint, "Idempotency-Key": approved.key, "X-Confirm": "issue",
        ...(draft ? { "X-Draft-Id": draft.id, "X-Draft-Version": String(draft.version) } : {})
      });
      await openResult(response);
      sessionStorage.removeItem(storageKey);
    } catch (problem) {
      uncertainIssue = uncertainIssue || isUncertain(problem);
      if (draft && isDraftConflict(problem)) {
        uncertainIssue = false;
        sessionStorage.removeItem(storageKey);
        operationKey = null;
        issueDialog.close();
        clearPreview();
        if (problem.code === "draft_missing") window.history.replaceState(null, "", `${uiRoot}/new`);
        markDraftConflict("Der Entwurf wurde inzwischen geändert oder gelöscht. Ihre Eingaben bleiben erhalten. Prüfen Sie den aktuellen Stand oder speichern Sie Ihre Eingaben als neuen Entwurf.", true);
        invoiceForm.inert = false;
        draftStatus.tabIndex = -1;
        draftStatus.focus();
        return;
      }
      if (draft && !uncertainIssue) {
        window.history.replaceState(null, "", `${uiRoot}/new?draft_id=${draft.id}`);
      }
      if (!uncertainIssue && problem.status === 422 &&
          ["invalid_lines", "invalid_attachment"].includes(problem.code)) {
        issueDialog.close();
        clearPreview();
        sessionStorage.removeItem(storageKey);
        operationKey = null;
        await showValidationError(problem, "Die Rechnung konnte nicht ausgestellt werden.", revision, true);
      } else if (problem.code === "issuance_failed" || problem.code === "invoice_conflict") {
        issueDialog.close();
        clearPreview();
        await recoverIssue();
        uncertainIssue = invoiceForm.inert;
        showEditorError(`${problem.message} Bitte erstellen Sie eine neue Vorschau.`, problem.field);
      } else {
        const retry = uncertainIssue ? " Bitte wiederholen Sie die Bestätigung. Derselbe Auftragsschlüssel wird verwendet." : "";
        showMessage(issueError, (problem.message || "Die Rechnung konnte nicht ausgestellt werden.") + retry);
      }
    } finally {
      dialogBusy = false;
      submit.disabled = false;
      invoiceForm.inert = uncertainIssue;
      previewBack.disabled = uncertainIssue;
      issueRecovery.hidden = !uncertainIssue;
    }
  });
}
