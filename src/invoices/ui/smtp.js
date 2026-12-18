import { bindCodepointLimits, postJson, RequestError, showMessage } from "./http.js";

const form = document.getElementById("smtp-form");
const mode = form.elements.mode;
const server = document.getElementById("smtp-server");
const password = form.elements.password;
const version = document.getElementById("smtp-version");
const hint = document.getElementById("smtp-password-hint");
const reload = document.getElementById("smtp-reload");
const removal = document.getElementById("smtp-removal");
const confirmRemoval = document.getElementById("smtp-confirm-removal");
const checkLengths = bindCodepointLimits(form);
const button = form.querySelector('[type="submit"]');
const error = form.querySelector('[role="alert"]');
const status = form.querySelector('[role="status"]');
let pending = false;
let requiresReload = false;

function updateFields() {
  const company = mode.value === "company";
  const removesCompany = form.dataset.mode === "company" && !company;
  server.hidden = !company;
  server.disabled = !company || pending;
  removal.hidden = !removesCompany;
  confirmRemoval.disabled = !removesCompany || pending;
  confirmRemoval.required = removesCompany;
  if (!removesCompany) confirmRemoval.checked = false;
  if (!company) password.value = "";
  checkLengths();
  password.required = company && form.dataset.passwordSet !== "true";
  button.disabled = pending || requiresReload || Boolean(mode.selectedOptions[0]?.disabled);
}

updateFields();
mode.addEventListener("change", () => {
  confirmRemoval.checked = false;
  updateFields();
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (pending || requiresReload) return;
  updateFields();
  if (!form.reportValidity()) return;
  const change = { mode: mode.value, version: Number(form.dataset.version) };
  if (mode.value === "company") {
    const port = Number(form.elements.port.value);
    change.server = {
      host: form.elements.host.value.trim(), port,
      security: port === 465 ? "tls" : "starttls",
      username: form.elements.username.value,
      sender: form.elements.sender.value.trim(),
      sender_name: form.elements.sender_name.value.trim()
    };
    if (password.value) change.password = password.value;
  }
  password.value = "";
  pending = true;
  mode.disabled = true;
  updateFields();
  showMessage(error, "");
  showMessage(status, "");
  try {
    const response = await postJson(form.action, change);
    const settings = await response.json();
    form.dataset.version = String(settings.version);
    form.dataset.mode = settings.mode;
    form.dataset.passwordSet = String(settings.password_set);
    version.textContent = String(settings.version);
    mode.value = settings.mode;
    confirmRemoval.checked = false;
    for (const name of ["host", "port", "username", "sender", "sender_name"]) {
      form.elements[name].value = settings.server
        ? String(settings.server[name]) : (name === "port" ? "587" : "");
    }
    hint.textContent = settings.password_set
      ? "Ein Passwort ist gespeichert. Leer lassen, um es beizubehalten."
      : "Geben Sie das Passwort für den eigenen Zugang ein.";
    showMessage(status, "Einstellungen gespeichert.");
  } catch (problem) {
    showMessage(error, problem instanceof RequestError ? problem.message : "Bitte prüfen Sie den aktuellen Stand.");
    if (problem instanceof RequestError && problem.field === "body.password") password.focus();
    if (!(problem instanceof RequestError) || problem.status === 0 || problem.status === 403
        || problem.status === 409 || problem.status >= 500) {
      requiresReload = true;
      reload.hidden = false;
    }
  } finally {
    pending = false;
    mode.disabled = false;
    updateFields();
  }
});
