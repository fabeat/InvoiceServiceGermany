const csrf = document.querySelector('meta[name="csrf-token"]')?.content;
const mailboxPattern = /^[A-Za-z0-9_+%-]+(?:\.[A-Za-z0-9_+%-]+)*@(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}(?![\s\S])/;

export function showMessage(element, message) {
  if (!element) return;
  element.textContent = message;
  element.hidden = !message;
}

export function bindCodepointLimits(form) {
  const checks = [...form.querySelectorAll("[data-max-codepoints]")].map(field => {
    const limit = Number(field.dataset.maxCodepoints);
    const message = document.createElement("span");
    message.id = `${field.id}-length-error`;
    message.className = "field-help field-length-error";
    message.hidden = true;
    field.insertAdjacentElement("afterend", message);
    field.setAttribute("aria-describedby", [field.getAttribute("aria-describedby"), message.id]
      .filter(Boolean).join(" "));
    const check = () => {
      let problem = "";
      if ([...field.value].length > limit) {
        problem = `Bitte geben Sie höchstens ${limit} Zeichen ein.`;
      } else if (field.hasAttribute("data-mailbox") && field.value && !mailboxPattern.test(field.value)) {
        problem = "Bitte geben Sie eine einzelne gültige E-Mail-Adresse ohne Leerzeichen ein.";
      }
      field.setCustomValidity(problem);
      if (problem) field.setAttribute("aria-invalid", "true");
      else field.removeAttribute("aria-invalid");
      showMessage(message, problem);
    };
    field.addEventListener("input", check);
    check();
    return check;
  });
  form.noValidate = true;
  return () => {
    for (const check of checks) check();
  };
}

export class RequestError extends Error {
  constructor(message, status, code, field, requestId) {
    super(message);
    this.status = status;
    this.code = code;
    this.field = field;
    this.requestId = requestId;
  }
}

// Match the API's Unicode whitespace set, including U+0085 but excluding U+FEFF.
function trimPaymentField(value) {
  return (value ?? "").replace(/^\p{White_Space}+|\p{White_Space}+$/gu, "");
}

export function normalizePaymentDetails(values) {
  const iban = (values.iban ?? "").replace(/\s/g, "").toUpperCase();
  const bic = trimPaymentField(values.bic);
  const bankName = trimPaymentField(values.bank_name);
  if (bic && !/^[A-Za-z0-9]{4}[A-Za-z]{2}[A-Za-z0-9]{2}([A-Za-z0-9]{3})?$/.test(bic)) {
    throw new RequestError("Bitte geben Sie eine BIC mit 8 oder 11 Zeichen ein. Die Länderkennung muss aus zwei Buchstaben bestehen.", 422, "invalid_input", "bic");
  }
  if (/[\p{Cc}\u00ad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]/u.test(bankName) || [...bankName].length > 160) {
    throw new RequestError("Bitte geben Sie einen Banknamen mit höchstens 160 Zeichen ohne Steuer- oder unsichtbare Formatzeichen ein.", 422, "invalid_input", "bank_name");
  }
  if (!iban && (bic || bankName)) {
    throw new RequestError("Bitte geben Sie eine IBAN ein, wenn Sie eine BIC oder einen Banknamen hinterlegen.", 422, "invalid_input", "iban");
  }
  values.iban = iban || null;
  values.bic = bic.toUpperCase() || null;
  values.bank_name = bankName || null;
  return values;
}

export function normalizeTaxIdentifiers(values, partial, originalTaxNumber) {
  const tax = (values.tax_number ?? "").trim();
  const vat = (values.vat_id ?? "").trim().toUpperCase();
  const unchanged = partial && typeof originalTaxNumber === "string" && tax === originalTaxNumber.trim();
  const compact = tax.replace(/ /g, "");
  const taxPattern = /^(?:[0-9]{2}\/[0-9]{3}\/[0-9]{5}|[0-9]{3}\/[0-9]{3}\/[0-9]{5}|[0-9]{3}\/[0-9]{4}\/[0-9]{4}|[0-9]{10}|[0-9]{13})$/;
  if (!unchanged && tax && !taxPattern.test(compact)) {
    throw new RequestError("Bitte geben Sie die Steuernummer des Unternehmens im Format des Finanzamts ein. Verwenden Sie keine persönliche Steuer-ID.", 422, "invalid_input", "tax_number");
  }
  if (vat && !/^DE[0-9]{9}$/.test(vat)) {
    throw new RequestError("Bitte geben Sie die Umsatzsteuer-Identifikationsnummer mit DE und 9 Ziffern ein.", 422, "invalid_input", "vat_id");
  }
  for (const [name, value] of [["tax_number", tax], ["vat_id", vat]]) {
    if (name === "tax_number" && unchanged) delete values[name];
    else if (value) values[name] = name === "tax_number" ? compact : value;
    else if (partial) values[name] = null;
    else delete values[name];
  }
  return values;
}

export function isDraftConflict(problem) {
  return (problem?.status === 409 && problem.code === "draft_changed") ||
    (problem?.status === 404 && problem.code === "draft_missing");
}

export function fieldLabel(path) {
  if (typeof path !== "string") return "";
  const name = path.replace(/^body\./, "");
  const contact = /^(customer\.contact|seller_contact|contact)(?:\.Contact)?(?:\.(name|phone|email))?$/.exec(name);
  if (contact) {
    const party = contact[1] === "customer.contact" ? "Empfänger" : "Absender";
    const field = { name: "Ansprechpartner", phone: "Telefon", email: "E-Mail" }[contact[2]];
    return `${party} · ${field || "Kontakt"}`;
  }
  const line = /^lines\.(\d{1,2})(?:\.(\w+))?$/.exec(name);
  if (line) {
    const labels = {
      description: "Bezeichnung", details: "Beschreibung", quantity: "Menge", unit: "Einheit",
      unit_net_cents: "Nettopreis", discount_percent: "Rabatt", tax_category: "Steuerkategorie", tax_rate: "Steuersatz"
    };
    const position = `Position ${Number(line[1]) + 1}`;
    return Object.hasOwn(labels, line[2]) ? `${position} · ${labels[line[2]]}` : position;
  }
  const labels = {
    customer: "Empfänger", "customer.name": "Name", "customer.street": "Straße",
    "customer.postal_code": "Postleitzahl", "customer.city": "Ort", "customer.country": "Land",
    "customer.capacity": "Empfängerart", service_period: "Leistungszeitraum",
    "service_period.start": "Leistungsbeginn", "service_period.end": "Leistungsende",
    lines: "Positionen", payment_terms_days: "Zahlungsziel", external_reference: "Referenz",
    template: "Vorlage", "template.id": "Vorlage", "template.accent": "Akzentfarbe",
    schema_version: "Schemaversion", currency: "Währung", reason: "Stornogrund", attachments: "Anlagen",
    name: "Name", street: "Straße", postal_code: "Postleitzahl", city: "Ort",
    tax_number: "Steuernummer", vat_id: "Umsatzsteuer-Identifikationsnummer", tax_category: "Steuerkategorie", default_tax_rate: "Standardsteuersatz", iban: "IBAN",
    bic: "BIC", bank_name: "Bankname",
    invoice_prefix: "Rechnungspräfix",
    logo: "Logo", recipient: "E-Mail-Adresse des Empfängers", mode: "Versandart",
    password: "SMTP-Passwort", "server.host": "SMTP-Server", "server.port": "Verbindung",
    "server.security": "Verbindung", "server.username": "Benutzername",
    "server.sender": "Absenderadresse", "server.sender_name": "Absendername"
  };
  return Object.hasOwn(labels, name) ? labels[name] : "";
}

async function send(url, body, contentType, headers) {
  let response;
  try {
    response = await fetch(url, {
      method: "POST",
      credentials: "same-origin",
      redirect: "error",
      cache: "no-store",
      headers: { ...(contentType ? { "Content-Type": contentType } : {}), "X-CSRF-Token": csrf, ...headers },
      body
    });
  } catch {
    throw new RequestError("Die Verbindung wurde unterbrochen. Bitte versuchen Sie es erneut.", 0);
  }
  if (!response.ok) {
    let problem = {};
    try {
      const parsed = await response.json();
      if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) problem = parsed;
    } catch { /* The response may not be JSON. */ }
    const message = typeof problem.message === "string" && problem.message.length <= 500
      ? problem.message : "Die Anfrage konnte nicht verarbeitet werden.";
    const field = typeof problem.field === "string" ? problem.field : undefined;
    const label = fieldLabel(field);
    const code = typeof problem.code === "string" && /^[a-z][a-z0-9_]{0,63}$/.test(problem.code)
      ? problem.code : undefined;
    const requestId = typeof problem.request_id === "string" && /^[a-f0-9]{32}$/.test(problem.request_id)
      ? problem.request_id : undefined;
    const details = [label, message, code && `Code: ${code}`, requestId && `Vorgangs-ID: ${requestId}`];
    throw new RequestError(details.filter(Boolean).join(" · "), response.status, code, field, requestId);
  }
  return response;
}

export function postJson(url, payload, headers = {}) {
  return send(url, JSON.stringify(payload), "application/json", headers);
}

const attachmentMediaTypes = {
  pdf: "application/pdf", jpg: "image/jpeg", jpeg: "image/jpeg", png: "image/png",
  heic: "image/heic", heif: "image/heif"
};

function attachmentMetadata(attachments) {
  return attachments.map(({ id, file, description, stripMetadata }) => ({
    id, filename: file.name, description: description.trim() || null,
    ...(stripMetadata ? { strip_metadata: true } : {})
  }));
}

function postMultipart(url, payload, attachments, headers) {
  const form = new FormData();
  form.append("invoice", JSON.stringify(payload));
  for (const { id, file } of attachments) {
    const extension = file.name.split(".").pop().toLowerCase();
    form.append(id, new Blob([file], { type: attachmentMediaTypes[extension] }), file.name);
  }
  return send(url, form, null, headers);
}

export function postInvoice(url, payload, attachments, headers = {}) {
  if (!attachments.length) return postJson(url, payload, headers);
  return postMultipart(url, { ...payload, attachments: attachmentMetadata(attachments) }, attachments, headers);
}

export function postDraft(url, invoice, attachments, version) {
  const payload = {
    invoice: attachments.length ? { ...invoice, attachments: attachmentMetadata(attachments) } : invoice,
    ...(version === undefined ? {} : { version })
  };
  if (!attachments.length) return postJson(url, payload);
  return postMultipart(url, payload, attachments, {});
}

export function restoreDraftAttachments(draft, sizeLimit = 10 * 1024 * 1024) {
  const invalid = () => { throw new RequestError("Die Anlagen des Entwurfs konnten nicht vollständig geladen werden.", 0); };
  const invoice = draft?.invoice;
  if (!invoice || typeof invoice !== "object" || Array.isArray(invoice)) invalid();
  const metadata = Object.hasOwn(invoice, "attachments") ? invoice.attachments : [];
  const files = draft?.files ?? {};
  if (!Array.isArray(metadata) || metadata.length > 5 || !files || typeof files !== "object" || Array.isArray(files) ||
      Object.keys(files).length !== metadata.length) invalid();
  const ids = new Set();
  const names = new Set();
  let total = 0;
  return metadata.map(item => {
    if (!item || typeof item.id !== "string" || !/^[a-zA-Z0-9_-]{1,40}$/.test(item.id) ||
        item.id === "invoice" || ids.has(item.id) || typeof item.filename !== "string" ||
        !/^[^./\\:"<>|?*][^/\\:"<>|?*]*\.(?:pdf|jpe?g|png|heic|heif)$/iu.test(item.filename) ||
        /[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(item.filename) ||
        [...item.filename].length > 120 || (item.description != null && typeof item.description !== "string") ||
        (item.description != null && ([...item.description].length > 160 || /[\p{Cc}\u202a-\u202e\u2066-\u2069]/u.test(item.description))) ||
        (item.strip_metadata !== undefined && typeof item.strip_metadata !== "boolean")) invalid();
    const extension = item.filename.split(".").pop().toLowerCase();
    const encoded = Object.hasOwn(files, item.id) ? files[item.id] : null;
    if (typeof encoded !== "string" || !encoded.length || encoded.length > 4 * Math.ceil((sizeLimit - total) / 3) || encoded.length % 4 !== 0 ||
        !/^[A-Za-z0-9+/]*={0,2}$/.test(encoded)) invalid();
    let binary;
    try { binary = atob(encoded); } catch { invalid(); }
    if (btoa(binary) !== encoded) invalid();
    total += binary.length;
    const output = /^(heic|heif)$/.test(extension) ? item.filename.replace(/\.[^.]+$/, ".jpg") : item.filename;
    const key = output.toLowerCase();
    if (total > sizeLimit || names.has(key) || (extension === "pdf" && item.strip_metadata)) invalid();
    ids.add(item.id);
    names.add(key);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return {
      id: item.id,
      file: new File([bytes], item.filename, { type: attachmentMediaTypes[extension] }),
      description: item.description ?? "",
      stripMetadata: item.strip_metadata ?? false
    };
  });
}

export function postPng(url, file, headers = {}) {
  return send(url, file, "image/png", headers);
}
