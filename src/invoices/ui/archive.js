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
  pending = true;
  updateButton();
  showMessage(error, "");
  showMessage(status, "");
  try {
    const response = await postJson(form.action, {
      mode: mode.value,
      ...(mode.value === "s3" ? { s3_encrypted: form.dataset.encrypted === "true" } : {}),
      version: Number(form.dataset.version)
    });
    const settings = await response.json();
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
