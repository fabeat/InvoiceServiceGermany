const picker = document.querySelector(".accounting-picker");
const download = document.querySelector(".accounting-download");
const check = document.querySelector(".accounting-check-originals");

if (picker) {
  const updateActions = () => {
    const fields = new FormData(picker);
    const year = fields.get("year");
    const kind = fields.get("kind");
    const month = String(fields.get("month")).padStart(2, "0");
    const quarter = fields.get("quarter");
    const period = kind === "year" ? year : kind === "quarter" ? `${year}-Q${quarter}` : `${year}-${month}`;

    if (download) {
      const changed = period !== new FormData(download).get("period");
      download.querySelector("button").disabled = changed;
      document.querySelector("#accounting-stale").hidden = !changed;
    }
    if (check) {
      const changed = period !== check.value;
      check.disabled = changed;
      document.querySelector(".accounting-check-stale").hidden = !changed;
    }
  };

  picker.addEventListener("input", updateActions);
  picker.addEventListener("change", updateActions);
  window.addEventListener("pageshow", updateActions);
  updateActions();
}
