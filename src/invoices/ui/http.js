const csrf = document.querySelector('meta[name="csrf-token"]')?.content;

export function showMessage(element, message) {
  if (!element) return;
  element.textContent = message;
  element.hidden = !message;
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

export function fieldLabel(path) {
  if (typeof path !== "string") return "";
  const name = path.replace(/^body\./, "");
  const line = /^lines\.(\d{1,2})(?:\.(\w+))?$/.exec(name);
  if (line) {
    const labels = {
      description: "Bezeichnung", details: "Beschreibung", quantity: "Menge", unit: "Einheit",
      unit_net_cents: "Nettopreis", tax_category: "Steuerkategorie"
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
    schema_version: "Schemaversion", currency: "Währung", reason: "Stornogrund",
    name: "Name", street: "Straße", postal_code: "Postleitzahl", city: "Ort",
    tax_number: "Steuernummer", tax_category: "Steuerkategorie", iban: "IBAN",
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
      headers: { "Content-Type": contentType, "X-CSRF-Token": csrf, ...headers },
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

export function postPng(url, file, headers = {}) {
  return send(url, file, "image/png", headers);
}
