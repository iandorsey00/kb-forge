{
    const upload = document.querySelector("[data-document-upload]");
    if (upload) {
        const input = upload.querySelector("input[type=file]");
        const button = upload.querySelector("button");
        const status = upload.querySelector("[data-document-upload-status]");
        const MiB = 1024 * 1024;
        function encodedFile(file) {
            return new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onerror = () => reject(new Error("Could not read this file."));
                reader.onload = () => resolve(String(reader.result).split(",")[1].replaceAll("+", "-").replaceAll("/", "_"));
                reader.readAsDataURL(file);
            });
        }
        upload.addEventListener("submit", async event => {
            event.preventDefault();
            const files = Array.from(input.files);
            if (files.length > 10 || files.reduce((sum, file) => sum + file.size, 0) > 80 * MiB) {
                status.textContent = "Select up to 10 files and 80 MiB at a time.";
                return;
            }
            button.disabled = input.disabled = true;
            const errors = [];
            for (const file of files) {
                status.textContent = "Adding " + file.name + "…";
                try {
                    if (!/\.(docx|pdf)$/i.test(file.name) || file.size > 16 * MiB) {
                        throw new Error("Choose a DOCX or PDF file up to 16 MiB.");
                    }
                    const body = new URLSearchParams({
                        _token: upload.elements._token.value, action: "upload", filename: file.name,
                        file_data: await encodedFile(file),
                    });
                    const result = await fetch("/import/documents", {method: "POST", headers: {Accept: "text/plain"}, body});
                    if (!result.ok) throw new Error((await result.text()) || "Could not add the file.");
                } catch (error) {
                    errors.push(file.name + " — " + error.message);
                }
            }
            if (!errors.length) {
                window.location.assign("/import/documents");
            } else {
                status.textContent = errors.join(" ") + " Refresh the batch to see files that were added.";
                button.disabled = input.disabled = false;
            }
        });
    }

    const progress = document.querySelector("[data-document-progress]");
    if (progress) {
        const original = JSON.parse(progress.dataset.documentProgress);
        let tries = 0;
        async function checkBatch() {
            try {
                const response = await fetch("/import/documents?status=yes");
                if (!response.ok) throw new Error();
                const state = await response.json();
                if (Object.keys(state).length !== Object.keys(original).length ||
                        Object.keys(state).some(key => state[key] !== original[key])) {
                    window.location.assign("/import/documents");
                    return;
                }
                if (Object.values(state).some(value => ["running", "stopping"].includes(value)) || ++tries < 4) {
                    window.setTimeout(checkBatch, 1500);
                } else {
                    progress.textContent = "No conversion in progress.";
                }
            } catch {
                progress.textContent = "Use Refresh batch to check conversion progress.";
            }
        }
        window.setTimeout(checkBatch, 1500);
    }
}
