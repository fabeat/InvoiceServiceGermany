import { createDesign } from "./design.js";
import { normalizeTaxIdentifiers, postJson, postPng, RequestError, showMessage } from "./http.js";
import { createTaxRate } from "./tax-rate.js";

const settings = document.querySelector(".issuer-settings");
const profile = document.getElementById("issuer-form");
const logo = document.getElementById("logo-form");
const version = document.getElementById("issuer-version");
const conflict = document.getElementById("issuer-conflict");
const prefix = profile.elements.invoice_prefix;
const prefixNumber = document.getElementById("issuer-prefix-number");
const prefixLock = document.getElementById("issuer-prefix-lock");
let savedPrefix = prefix.value;
let savedTaxNumber = profile.elements.tax_number.value;
const design = createDesign(profile.querySelector(".design-editor"));
const taxRate = createTaxRate(profile.querySelector("[data-tax-rate]"));
const category = profile.elements.tax_category;
taxRate.set(JSON.parse(profile.dataset.defaultTaxRate));
taxRate.enable(category.value === "standard");
category.addEventListener("change", () => taxRate.enable(category.value === "standard"));

function showPrefixExample() {
  prefixNumber.textContent = `${prefix.value || "RE"}-${prefixNumber.dataset.year}-000001`;
}

function setPrefixLock(locked) {
  prefix.readOnly = locked;
  prefix.setAttribute("aria-describedby", `issuer-prefix-help issuer-prefix-example issuer-prefix-warning${locked ? " issuer-prefix-lock" : ""}`);
  prefixLock.hidden = !locked;
  if (locked) prefix.value = savedPrefix;
  showPrefixExample();
}

prefix.addEventListener("input", showPrefixExample);

function profileData() {
  const values = Object.fromEntries(new FormData(profile));
  const contact = {};
  for (const key of ["name", "email", "phone"]) {
    const field = `contact_${key}`;
    if (values[field].trim()) contact[key] = values[field].trim();
    delete values[field];
  }
  values.contact = Object.keys(contact).length ? contact : null;
  delete values["issuer-template"];
  if (prefix.readOnly) delete values.invoice_prefix;
  values.default_template = design.read();
  values.default_tax_rate = taxRate.read();
  values.payment_terms_days = Number(values.payment_terms_days);
  values.iban = values.iban.replace(/\s/g, "").toUpperCase() || null;
  return normalizeTaxIdentifiers(values, true, savedTaxNumber);
}

function updateTaxWarning() {
  document.getElementById("issuer-tax-warning").hidden = Boolean(
    profile.elements.tax_number.value.trim() || profile.elements.vat_id.value.trim()
  );
}

function saved(form, result) {
  version.textContent = String(result.version);
  savedPrefix = result.profile.invoice_prefix;
  document.getElementById("issuer-founding-notice").hidden = !result.founding_mode;
  if (form === profile) {
    for (const input of profile.querySelectorAll("[name]:not([data-design-id])")) {
      const value = input.name.startsWith("contact_")
        ? result.profile.contact?.[input.name.slice("contact_".length)]
        : result.profile[input.name];
      input.value = value ?? "";
    }
    savedTaxNumber = result.profile.tax_number ?? "";
    design.set(result.profile.default_template);
    taxRate.set(result.profile.default_tax_rate);
    taxRate.enable(category.value === "standard");
    updateTaxWarning();
    document.querySelector(".issuer-text strong").textContent = result.profile.name;
  } else {
    logo.reset();
    document.getElementById("logo-status").textContent = "Logo hinterlegt";
    logo.querySelector("button").textContent = "Logo ersetzen";
  }
  setPrefixLock(result.invoice_prefix_locked);
  showMessage(form.querySelector('[role="status"]'), form === profile ? "Profil gespeichert." : "Logo gespeichert.");
}

profile.addEventListener("input", updateTaxWarning);
updateTaxWarning();

async function save(event) {
  event.preventDefault();
  if (settings.inert || !conflict.hidden) return;
  const form = event.currentTarget;
  const error = form.querySelector('[role="alert"]');
  const headers = { "X-Issuer-Version": version.textContent };
  settings.inert = true;
  showMessage(error, "");
  try {
    const response = await (form === profile
      ? postJson(form.action, profileData(), headers)
      : postPng(form.action, logo.elements.logo.files[0], headers));
    saved(form, await response.json());
  } catch (problem) {
    settings.inert = false;
    if (form === profile && problem.status === 409 && problem.code === "invoice_prefix_locked") {
      setPrefixLock(true);
      showMessage(error, "Das Präfix wurde inzwischen gesperrt und auf den gespeicherten Wert zurückgesetzt. Bitte prüfen Sie Ihre übrigen Änderungen und speichern Sie erneut.");
      prefix.focus();
    } else if (problem.code === "issuer_changed") {
      conflict.querySelector("span").textContent = problem.message;
      conflict.hidden = false;
      for (const button of settings.querySelectorAll("button")) button.disabled = true;
      conflict.querySelector("a").focus();
    } else {
      showMessage(error, problem instanceof RequestError ? problem.message : "Bitte prüfen Sie den aktuellen Stand vor dem erneuten Speichern.");
      const field = problem.field?.replace(/^body\./, "").replace(/^contact\.(name|email|phone)$/, "contact_$1");
      if (field?.startsWith("default_template")) {
        profile.querySelector("[data-design-accent]").focus();
      } else if (field === "default_tax_rate") {
        profile.querySelector('[data-line="tax_rate_mode"]').focus();
      } else if (field) form.elements.namedItem(field)?.focus();
    }
  } finally {
    settings.inert = false;
  }
}

for (const form of [profile, logo]) {
  form.addEventListener("submit", save);
  form.addEventListener("input", () => {
    for (const notice of form.querySelectorAll('[role="alert"], [role="status"]')) showMessage(notice, "");
  });
}

settings.inert = false;
