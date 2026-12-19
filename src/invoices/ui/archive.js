import { postJson, RequestError, showMessage } from "./http.js";

const form = document.getElementById("archive-form");
const mode = document.getElementById("archive-mode");
const version = document.getElementById("archive-version");
const lock = document.getElementById("archive-lock");
const reload = document.getElementById("archive-reload");
const button = form.querySelector('button[type="submit"]');
const error = form.querySelector('[role="alert"]');
const status = form.querySelector('[role="status"]');

let pending = false;
let requiresReload = false;

function updateButton() {
  if (button) {
    button.disabled = pending || requiresReload || form.dataset.locked === "true"
      || Boolean(mode.selectedOptions[0]?.disabled);
  }
  mode.disabled = pending || form.dataset.locked === "true";
}

updateButton();
mode.addEventListener("change", updateButton);

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!button || button.disabled || form.dataset.locked === "true") return;
  const selection = mode.value;
  if (selection === "s3-plaintext") {
    if (form.dataset.s3PlaintextAvailable !== "true") return;
    if (!window.confirm("Möchten Sie zu S3 ohne clientseitige Verschlüsselung wechseln? "
      + "Der S3-Anbieter kann die Rechnung einschließlich XML und Anlagen lesen.")) {
      mode.value = "s3";
      updateButton();
      return;
    }
  }
  pending = true;
  updateButton();
  showMessage(error, "");
  showMessage(status, "");
  try {
    const response = await postJson(form.action, {
      mode: selection === "s3-plaintext" ? "s3" : selection,
      ...(selection === "s3-plaintext" ? { s3_encrypted: false }
        : selection === "s3" ? { s3_encrypted: form.dataset.encrypted === "true" } : {}),
      version: Number(form.dataset.version)
    });
    const settings = await response.json();
    if (form.dataset.s3PlaintextAvailable === "true") {
      window.location.reload();
      return;
    }
    form.dataset.version = String(settings.version);
    version.textContent = String(settings.version);
    mode.value = settings.mode;
    if (settings.locked) {
      form.dataset.locked = "true";
      mode.disabled = true;
      lock.hidden = false;
    }
    showMessage(status, "Archivwahl gespeichert.");
  } catch (problem) {
    showMessage(error, problem instanceof RequestError ? problem.message : "Bitte prüfen Sie den aktuellen Stand.");
    if (!(problem instanceof RequestError) || problem.status === 0
      || problem.status === 403 || problem.status === 409 || problem.status >= 500) {
      requiresReload = true;
      reload.hidden = false;
    }
  } finally {
    pending = false;
    updateButton();
  }
});
