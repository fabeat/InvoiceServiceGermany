import { bindCodepointLimits, postJson, RequestError, showMessage } from "./http.js";

const form = document.getElementById("delivery-form");
const dialog = document.getElementById("delivery-dialog");
const open = document.querySelector('[data-open-dialog="delivery-dialog"]');
const submit = form.querySelector('[type="submit"]');
const error = document.getElementById("delivery-error");
const reload = document.getElementById("delivery-reload");
const checkLengths = bindCodepointLimits(form);
let pending = false;
let uncertain = false;

open.disabled = false;
dialog.addEventListener("cancel", event => {
  if (pending) event.preventDefault();
});

form.addEventListener("submit", async event => {
  event.preventDefault();
  if (pending || uncertain) return;
  checkLengths();
  if (!form.reportValidity()) return;
  const recipient = form.elements.recipient.value.trim();
  const key = crypto.randomUUID();
  pending = true;
  submit.disabled = true;
  form.elements.recipient.readOnly = true;
  for (const button of form.querySelectorAll("[data-close-dialog]")) button.disabled = true;
  showMessage(error, "");
  try {
    const response = await postJson(form.action, { recipient }, {
      "Idempotency-Key": key, "X-Confirm": "send"
    });
    const delivery = await response.json();
    if (!delivery || typeof delivery.id !== "string"
        || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(delivery.id)) {
      throw new Error("Unzuordenbare Antwort");
    }
    uncertain = true;
    open.disabled = true;
    window.location.reload();
  } catch (problem) {
    uncertain = !(problem instanceof RequestError) || problem.status === 0
      || (problem.status === 409 && !["smtp_disabled", "smtp_unavailable"].includes(problem.code))
      || problem.status >= 500;
    if (uncertain) {
      open.disabled = true;
      reload.hidden = false;
      showMessage(error, "Die Versandantwort ist unklar. Bitte laden Sie den Beleg neu und prüfen Sie den Versandstatus vor einem weiteren Auftrag.");
    } else {
      showMessage(error, problem.message);
    }
  } finally {
    pending = false;
    submit.disabled = uncertain;
    form.elements.recipient.readOnly = uncertain;
    for (const button of form.querySelectorAll("[data-close-dialog]")) button.disabled = false;
  }
});
