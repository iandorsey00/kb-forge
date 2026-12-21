"use strict";

const maxCsvBytes = 512 * 1024;

for (const form of document.querySelectorAll("[data-source-csv]")) {
  const picker = form.querySelector("[data-csv-file]");
  const text = form.elements.csv;
  const status = form.querySelector("[data-csv-status]");
  const button = form.querySelector("button[type=submit], button");
  picker.addEventListener("change", async () => {
    const file = picker.files[0];
    button.disabled = Boolean(file && file.size <= maxCsvBytes);
    if (!file) return;
    text.value = "";
    if (file.size > maxCsvBytes) {
      status.textContent = "Choose a CSV file of up to 512 KiB.";
      return;
    }
    try {
      const contents = await file.text();
      if (picker.files[0] === file) {
        text.value = contents;
        status.textContent = "CSV loaded. Preview the assignments to check for conflicts.";
      }
    } catch {
      if (picker.files[0] === file) {
        status.textContent = "The CSV could not be read. You can paste its contents instead.";
      }
    } finally {
      if (picker.files[0] === file) button.disabled = false;
    }
  });
}
