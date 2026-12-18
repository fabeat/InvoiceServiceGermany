const palette = { teal: "#17685e", navy: "#203c68", berry: "#862852" };
const defaults = { classic: "#17685e", modern: "#156b83", minimal: "#222222", plain: "#d5d5d5" };
const hex = /^#[0-9a-f]{6}$/i;

export function createDesign(root) {
  const radios = [...root.querySelectorAll("[data-design-id]")];
  const color = root.querySelector("[data-design-color]");
  const text = root.querySelector("[data-design-accent]");
  const reset = root.querySelector("[data-design-reset]");
  let accent = null;

  function id() {
    return radios.find(radio => radio.checked)?.value || "classic";
  }

  function display() {
    const value = accent == null ? defaults[id()] : (palette[accent] || accent);
    color.value = value;
    text.value = value.toUpperCase();
    text.setCustomValidity("");
    text.removeAttribute("aria-invalid");
  }

  function set(value) {
    const template = value || { id: "classic" };
    radios.forEach(radio => { radio.checked = radio.value === (template.id || "classic"); });
    accent = template.accent ?? null;
    display();
  }

  function validate() {
    const valid = hex.test(text.value);
    text.setCustomValidity(valid ? "" : "Bitte geben Sie einen Hex-Farbwert wie #17685E ein.");
    if (valid) text.removeAttribute("aria-invalid");
    else text.setAttribute("aria-invalid", "true");
    return valid;
  }

  function read() {
    if (!validate()) {
      text.focus();
      text.reportValidity();
      const problem = new Error("Bitte prüfen Sie den Hex-Farbwert der Gestaltung.");
      problem.field = "template.accent";
      throw problem;
    }
    return { id: id(), ...(accent == null ? {} : { accent }) };
  }

  for (const radio of radios) {
    radio.addEventListener("change", () => {
      if (accent == null) display();
    });
  }
  color.addEventListener("input", () => {
    accent = color.value;
    display();
  });
  color.addEventListener("change", () => {
    if (color.value.toLowerCase() !== text.value.toLowerCase()) {
      accent = color.value;
      display();
    }
  });
  text.addEventListener("input", () => {
    if (validate()) {
      accent = text.value;
      color.value = accent;
    }
  });
  reset.addEventListener("click", () => {
    accent = null;
    display();
    root.dispatchEvent(new Event("input", { bubbles: true }));
  });

  set(JSON.parse(root.dataset.design));
  return { read, set };
}
