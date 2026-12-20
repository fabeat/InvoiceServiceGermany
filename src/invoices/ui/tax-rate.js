const choices = new Set(["standard", "reduced", "7.8", "5.5"]);
const ratePattern = /^(?:100(?:\.0{1,2})?|[1-9][0-9]?(?:\.[0-9]{1,2})?|0\.(?:[1-9][0-9]?|0[1-9]))(?![\s\S])/;

export function validRate(value) {
  return typeof value === "string" && (choices.has(value) || ratePattern.test(value));
}

export function rateLabel(value) {
  if (!value || value === "standard") return "Regelsatz (19 %, im 2. Halbjahr 2020 16 %)";
  if (value === "reduced") return "Ermäßigter Satz (7 %, im 2. Halbjahr 2020 5 %)";
  return `${value.replace(".", ",")} %`;
}

export function createTaxRate(root, inherit = false) {
  const mode = root.querySelector('[data-line="tax_rate_mode"]');
  const custom = root.querySelector('[data-line="tax_rate_custom"]');
  const help = root.querySelector("[data-rate-help]");
  const inherited = mode.querySelector('option[value=""]');
  let defaultRate = null;
  let enabled = true;

  function update() {
    const isCustom = mode.value === "custom";
    custom.closest("label").hidden = !isCustom;
    custom.disabled = !enabled || !isCustom;
    custom.required = enabled && isCustom;
    mode.disabled = !enabled;
    const value = custom.value.trim().replace(",", ".");
    const error = isCustom && !ratePattern.test(value)
      ? "Bitte geben Sie einen Satz von 0,01 bis 100 mit höchstens zwei Nachkommastellen ein." : "";
    custom.setCustomValidity(error);
    if (inherit) inherited.textContent = `Wie im Profil · ${rateLabel(defaultRate)}`;
    const selected = mode.value === "" ? defaultRate : isCustom ? value : mode.value;
    help.textContent = isCustom && !value
      ? "Geben Sie einen festen Satz ein und prüfen Sie seine Gültigkeit für den Leistungszeitraum."
      : !selected || selected === "standard" || selected === "reduced"
      ? `${rateLabel(selected)}. Der Satz richtet sich nach dem Leistungszeitraum.`
      : "Fester Steuersatz. Bitte prüfen Sie seine Gültigkeit für den Leistungszeitraum.";
  }

  function set(value) {
    if (value == null || value === "") {
      mode.value = "";
      custom.value = "";
    } else if (choices.has(value)) {
      mode.value = value;
      custom.value = "";
    } else {
      mode.value = "custom";
      custom.value = String(value).replace(".", ",");
    }
    update();
  }

  function read() {
    if (!enabled || !mode.value) return null;
    return mode.value === "custom" ? custom.value.trim().replace(",", ".") : mode.value;
  }

  mode.addEventListener("change", update);
  custom.addEventListener("input", update);
  update();
  return {
    read, set,
    enable(value) {
      enabled = value;
      root.hidden = !value;
      update();
    },
    setDefault(value) {
      defaultRate = value ?? null;
      update();
    }
  };
}
