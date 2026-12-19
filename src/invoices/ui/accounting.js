const picker = document.querySelector(".accounting-picker");
const download = document.querySelector(".accounting-download");
const status = document.querySelector("#accounting-stale");

if (picker && download && status) {
  const updateDownload = () => {
    const fields = new FormData(picker);
    const year = fields.get("year");
    const kind = fields.get("kind");
    const month = String(fields.get("month")).padStart(2, "0");
    const quarter = fields.get("quarter");
    const period = kind === "year" ? year : kind === "quarter" ? `${year}-Q${quarter}` : `${year}-${month}`;
    const changed = period !== new FormData(download).get("period");
    download.querySelector("button").disabled = changed;
    status.hidden = !changed;
  };

  picker.addEventListener("input", updateDownload);
  picker.addEventListener("change", updateDownload);
  window.addEventListener("pageshow", updateDownload);
  updateDownload();
}
