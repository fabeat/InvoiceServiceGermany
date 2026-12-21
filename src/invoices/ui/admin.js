import { normalizeTaxIdentifiers, postJson, showMessage } from "./http.js";

const layout = document.querySelector(".admin-layout");
const root = layout.dataset.uiRoot;
const secretDialog = document.getElementById("admin-key-dialog");
const secret = document.getElementById("admin-key-secret");
const copyStatus = document.getElementById("admin-copy-status");
const revokeDialog = document.getElementById("admin-revoke-dialog");
const revokeError = revokeDialog.querySelector('[role="alert"]');
const confirmRevoke = document.getElementById("admin-confirm-revoke");
let pendingRevoke = null;
let keyShown = false;

function enableForm(form, handler) {
  if (!form) return;
  const submit = form.querySelector('button[type="submit"]');
  const error = form.querySelector('[role="alert"]');
  submit.disabled = false;
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (submit.disabled) return;
    showMessage(error, "");
    submit.disabled = true;
    try {
      await handler(form);
    } catch (problem) {
      showMessage(error, problem.message || "Die Anfrage konnte nicht verarbeitet werden.");
    } finally {
      submit.disabled = false;
    }
  });
}

function companyAddress(result, suffix) {
  if (typeof result.issuer_id !== "string" ||
      !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(result.issuer_id)) {
    throw new Error("Die Unternehmensadresse konnte nicht bestimmt werden. Bitte laden Sie die Verwaltung neu.");
  }
  return `/ui/c/${result.issuer_id}/${suffix}`;
}

enableForm(document.getElementById("admin-company-select"), async form => {
  const values = new FormData(form);
  const response = await postJson(`${root}/admin/select`, { external_id: values.get("external_id") });
  window.location.assign(companyAddress(await response.json(), ""));
});

enableForm(document.getElementById("admin-company-form"), async form => {
  const values = normalizeTaxIdentifiers(Object.fromEntries(new FormData(form)), false);
  const response = await postJson(`${root}/admin/companies`, values);
  window.location.assign(companyAddress(await response.json(), "issuer"));
});

for (const form of document.querySelectorAll("form[data-kind]")) {
  enableForm(form, async current => {
    const values = new FormData(current);
    const scopes = values.getAll("scopes");
    if (!scopes.length) throw new Error("Bitte wählen Sie mindestens eine Berechtigung aus.");
    let response;
    try {
      response = await postJson(`${root}/admin/keys`, { kind: current.dataset.kind, scopes });
      const result = await response.json();
      if (typeof result.key !== "string" || !result.key) throw new Error();
      secret.value = result.key;
    } catch (problem) {
      if (response || problem.status === 0 || problem.status >= 500) {
        throw new Error("Der Schlüssel könnte bereits erstellt sein. Bitte laden Sie die Verwaltung neu und prüfen Sie die Schlüsselkennungen.");
      }
      throw problem;
    }
    keyShown = true;
    showMessage(copyStatus, "");
    secretDialog.showModal();
    secret.focus();
    secret.select();
  });
}

document.getElementById("admin-copy-key").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(secret.value);
    showMessage(copyStatus, "Schlüssel kopiert.");
  } catch {
    secret.focus();
    secret.select();
    showMessage(copyStatus, "Bitte kopieren Sie den markierten Schlüssel manuell.");
  }
});

document.getElementById("admin-close-key").addEventListener("click", () => secretDialog.close());
secretDialog.addEventListener("close", () => {
  secret.value = "";
  showMessage(copyStatus, "");
  if (keyShown) window.location.reload();
});

for (const button of document.querySelectorAll("[data-revoke-kind]")) {
  button.disabled = false;
  button.addEventListener("click", () => {
    pendingRevoke = { kind: button.dataset.revokeKind, digest: button.dataset.revokeDigest };
    document.getElementById("admin-revoke-description").textContent = pendingRevoke.kind === "platform"
      ? "Dieser Plattformschlüssel kann danach nicht mehr verwendet werden."
      : "Dieser Unternehmensschlüssel kann danach nicht mehr verwendet werden.";
    document.getElementById("admin-revoke-id").textContent = pendingRevoke.digest;
    showMessage(revokeError, "");
    revokeDialog.showModal();
  });
}

document.getElementById("admin-cancel-revoke").addEventListener("click", () => revokeDialog.close());
revokeDialog.addEventListener("close", () => { pendingRevoke = null; });
confirmRevoke.addEventListener("click", async () => {
  if (!pendingRevoke || confirmRevoke.disabled) return;
  confirmRevoke.disabled = true;
  showMessage(revokeError, "");
  try {
    await postJson(`${root}/admin/revoke`, pendingRevoke);
    window.location.reload();
  } catch (problem) {
    showMessage(revokeError, problem.message || "Der Schlüssel konnte nicht widerrufen werden.");
  } finally {
    confirmRevoke.disabled = false;
  }
});
