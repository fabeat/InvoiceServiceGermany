import assert from "node:assert/strict";
import test from "node:test";
import { createTaxRate, rateLabel, validRate } from "../../src/invoices/ui/tax-rate.js";

function control(inherit) {
  const option = { textContent: "" };
  const mode = {
    value: "", disabled: false,
    querySelector: () => option,
    addEventListener(type, handler) { this[type] = handler; }
  };
  const label = { hidden: true };
  const custom = {
    value: "", disabled: false, required: false, validationMessage: "",
    closest: () => label,
    setCustomValidity(message) { this.validationMessage = message; },
    addEventListener(type, handler) { this[type] = handler; }
  };
  const help = { textContent: "" };
  const root = {
    hidden: false,
    querySelector(selector) {
      if (selector.includes("tax_rate_mode")) return mode;
      if (selector.includes("tax_rate_custom")) return custom;
      return help;
    }
  };
  return { api: createTaxRate(root, inherit), root, mode, custom, label, help, option };
}

test("Erlaubte Dezimaltexte und benannte Sätze", () => {
  for (const value of ["standard", "reduced", "7.8", "5.5", "0.01", "0.10", "99.99", "100", "100.00"]) {
    assert.equal(validRate(value), true, value);
  }
  for (const value of ["", "0", "0.00", "100.01", "1.234", "7,8", "01", "-1", "standard\n", 19]) {
    assert.equal(validRate(value), false, String(value));
  }
  assert.equal(rateLabel("reduced"), "Ermäßigter Satz (7 %)");
  assert.equal(rateLabel("standard"), "Regelsatz (19 %)");
  for (const rate of ["16", "5"]) {
    const { api, mode } = control(true);
    api.set(rate);
    assert.equal(mode.value, "custom");
    assert.equal(api.read(), rate);
  }
});

test("Vorgabe und Überschreibung bleiben bei einem Wechsel der Kategorie erhalten", () => {
  const { api, root, mode, custom, label, help, option } = control(true);
  api.setDefault("reduced");
  assert.match(option.textContent, /Wie im Profil.*Ermäßigter Satz/);
  assert.equal(api.read(), null);
  api.set("7.80");
  assert.equal(mode.value, "custom");
  assert.equal(custom.value, "7,80");
  assert.equal(label.hidden, false);
  assert.equal(api.read(), "7.80");
  assert.match(help.textContent, /Gültigkeit/);
  api.enable(false);
  assert.equal(root.hidden, true);
  assert.equal(api.read(), null);
  api.enable(true);
  assert.equal(api.read(), "7.80");
  custom.value = "0,00";
  custom.input();
  assert.notEqual(custom.validationMessage, "");
  custom.value = "0,01";
  custom.input();
  assert.equal(custom.validationMessage, "");
  assert.equal(api.read(), "0.01");
  mode.value = "";
  mode.change();
  assert.equal(api.read(), null);
  assert.equal(label.hidden, true);
});
