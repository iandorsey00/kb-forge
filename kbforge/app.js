const selectedCollection = document.querySelector("[data-open-collection]");
if (selectedCollection) window.location.replace(selectedCollection.href);

const settingsForm = document.querySelector("[data-settings-form]");
if (settingsForm) {
    const groups = [...settingsForm.querySelectorAll("[data-setting-rows]")];
    function wireSettingRow(row) {
        const remove = row.querySelector("[data-setting-remove]");
        remove.hidden = false;
        remove.addEventListener("click", () => {
            const add = row.closest("[data-setting-rows]").querySelector("[data-setting-add]");
            row.remove();
            add.focus();
        });
        const type = row.querySelector('[data-setting-field="type"]');
        if (!type) return;
        let value = row.querySelector('[data-setting-field="default"]');
        function configureDefault() {
            const previous = value.value;
            const control = document.createElement(type.value === "boolean" ? "select" : "input");
            control.dataset.settingField = "default";
            if (type.value === "boolean") {
                for (const [label, key] of [["No default", ""], ["Yes", "true"], ["No", "false"]]) {
                    control.add(new Option(label, key));
                }
                control.value = ["true", "false"].includes(previous) ? previous : "";
            } else {
                control.type = "text";
                control.inputMode = type.value === "integer" ? "numeric" : "text";
                control.value = previous;
            }
            value.replaceWith(control);
            value = control;
        }
        type.addEventListener("input", configureDefault);
        configureDefault();
    }
    for (const group of groups) {
        for (const row of group.querySelectorAll("[data-setting-row]")) wireSettingRow(row);
        const add = group.querySelector("[data-setting-add]");
        add.hidden = false;
        add.addEventListener("click", () => {
            const row = group.querySelector("template").content.firstElementChild.cloneNode(true);
            group.querySelector("[data-setting-list]").append(row);
            wireSettingRow(row);
            row.querySelector("input").focus();
        });
    }
    for (const picker of settingsForm.querySelectorAll("[data-color-for]")) {
        picker.hidden = false;
        picker.addEventListener("input", () => {
            settingsForm.elements[picker.dataset.colorFor].value = picker.value;
        });
    }
    settingsForm.addEventListener("submit", () => {
        const payload = Object.fromEntries(groups.map(group => [
            group.dataset.settingRows,
            [...group.querySelectorAll("[data-setting-row]")].map(row => ({
                original: row.dataset.originalKey,
                ...Object.fromEntries([...row.querySelectorAll("[data-setting-field]")]
                    .map(control => [control.dataset.settingField, control.value]))
            }))
        ]));
        settingsForm.elements.settings_rows.value = JSON.stringify(payload);
    });
}

const restoreForm = document.querySelector("[data-restore-form]");
const restoreDialog = document.querySelector("[data-restore-dialog]");
if (restoreForm && typeof restoreDialog?.showModal === "function") {
    const locationLabel = restoreDialog.querySelector("[data-restore-location]");
    const entries = restoreDialog.querySelector("[data-restore-entries]");
    const up = restoreDialog.querySelector("[data-restore-up]");
    const select = restoreDialog.querySelector("[data-restore-select]");
    let mode, current, request;

    function choose(path) {
        restoreForm.elements[mode].value = path;
        restoreDialog.close();
    }

    async function browse(folder = "") {
        request?.abort();
        const pending = new AbortController();
        request = pending;
        locationLabel.textContent = "Loading folders…";
        if (restoreDialog.open) locationLabel.focus();
        entries.replaceChildren();
        up.disabled = select.disabled = true;
        try {
            const body = new URLSearchParams({_token: restoreForm.elements._token.value, mode, folder});
            const response = await fetch("/restore-chooser", {
                method: "POST", body, headers: {Accept: "text/plain"}, signal: pending.signal
            });
            if (!response.ok) throw new Error(await response.text());
            const result = await response.json();
            if (pending.signal.aborted) return;
            current = result;
            locationLabel.textContent = result.folder + (result.truncated ? " · First 500 matching entries" : "");
            up.disabled = !result.parent;
            select.disabled = false;
            for (const entry of result.entries) {
                const row = document.createElement("li");
                const button = document.createElement("button");
                button.type = "button";
                button.className = "secondary";
                button.textContent = entry.name + (entry.directory ? "/" : "");
                button.addEventListener("click", () => entry.directory ? browse(entry.path) : choose(entry.path));
                row.append(button);
                entries.append(row);
            }
            if (!result.entries.length) locationLabel.textContent += " · No matching entries";
        } catch (error) {
            if (!pending.signal.aborted) locationLabel.textContent = error.message;
        }
    }

    up.addEventListener("click", () => browse(current.parent));
    select.addEventListener("click", () => choose(current.folder));
    restoreDialog.addEventListener("close", () => {
        if (!restoreDialog.open) request?.abort();
    });
    for (const button of restoreForm.querySelectorAll("[data-restore-choose]")) {
        button.hidden = false;
        button.addEventListener("click", () => {
            mode = button.dataset.restoreChoose;
            select.hidden = mode !== "parent";
            restoreDialog.querySelector("h2").textContent = mode === "parent" ? "Choose destination parent" : "Choose backup ZIP";
            restoreDialog.showModal();
            browse(mode === "parent" ? restoreForm.elements.parent.value : "");
        });
    }
}

const restart = document.querySelector("[data-restart-ticket]");
if (restart) {
    const deadline = Date.now() + 180000;
    async function reconnect() {
        try {
            const response = await fetch("/restart-status?" + new URLSearchParams({ticket: restart.dataset.restartTicket}),
                {signal: AbortSignal.timeout(4000)});
            const outcome = await response.json();
            if (outcome.message && restart.textContent !== outcome.message) restart.textContent = outcome.message;
            if (outcome.status !== "waiting") {
                if (outcome.status === "ready" || outcome.status === "restored") {
                    try { sessionStorage.setItem("kbforge-restart-outcome", outcome.message); } catch { /* Optional. */ }
                    window.location.replace(restart.dataset.return);
                }
                return;
            }
        } catch { /* Expect a short outage when the listener changes processes. */ }
        if (Date.now() < deadline) setTimeout(reconnect, 750);
        else restart.textContent = "Reconnection timed out. Check the launcher’s terminal output before reloading.";
    }
    reconnect();
} else {
    try {
        const message = sessionStorage.getItem("kbforge-restart-outcome");
        if (message) {
            sessionStorage.removeItem("kbforge-restart-outcome");
            const notice = document.createElement("p");
            notice.setAttribute("role", "status");
            notice.className = "panel";
            notice.textContent = message;
            document.querySelector("main").prepend(notice);
        }
    } catch { /* Optional. */ }
}

const updatesLink = document.querySelector("#updates-link");
if (updatesLink) {
    async function refreshUpdateLabel() {
        if (document.hidden) return;
        try {
            const response = await fetch("/update-status");
            if (!response.ok) return;
            const label = await response.text();
            if (updatesLink.textContent !== label) {
                updatesLink.textContent = label;
                updatesLink.classList.toggle("update-available", label === "Update app…");
            }
        } catch {
            // Navigation stays available if a status request fails.
        }
    }
    refreshUpdateLabel();
    window.setInterval(refreshUpdateLabel, 30_000);
    document.addEventListener("visibilitychange", refreshUpdateLabel);
}

const updateDrafts = document.querySelector("[data-update-drafts]");
if (updateDrafts) {
    function checkRecoveryCopies() {
        try {
            const hasCopies = Object.keys(localStorage).some(key => key.startsWith("kbforge:draft:v1:"));
            updateDrafts.hidden = !hasCopies;
            updateDrafts.textContent = hasCopies
                ? "This browser has article recovery copies. Return to the editor and review saved or unsaved work before installing."
                : "";
        } catch {
            updateDrafts.hidden = false;
            updateDrafts.textContent = "Browser storage is unavailable. Check your open editors manually.";
        }
    }
    window.addEventListener("storage", checkRecoveryCopies);
    checkRecoveryCopies();
}

const catalogFilters = document.querySelector("#catalog-filters");
const preferenceKey = "kbforge:catalog-view:v2:" + document.body.dataset.collection;
const legacyGroupKey = "kbforge:catalog-group:" + document.body.dataset.collection;

function catalogPreferences() {
    try {
        const stored = JSON.parse(localStorage.getItem(preferenceKey) || "{}");
        const prefs = stored && typeof stored === "object" ? stored : {};
        if (typeof prefs.group !== "string") prefs.group = localStorage.getItem(legacyGroupKey);
        return prefs;
    } catch {
        return {};
    }
}

function rememberCatalog(preferences) {
    try { localStorage.setItem(preferenceKey, JSON.stringify(preferences)); } catch {
        // Catalog controls remain functional with storage disabled.
    }
}

const workspaceSearch = document.querySelector(".workspace-search");
if (workspaceSearch && document.body.dataset.collection) {
    const currentSearch = new URL(location.href).searchParams.get("q") ?? catalogPreferences().q;
    if (typeof currentSearch === "string") workspaceSearch.elements.q.value = currentSearch;
    workspaceSearch.addEventListener("submit", () => {
        rememberCatalog({...catalogPreferences(), q: workspaceSearch.elements.q.value});
    });
}

if (catalogFilters) {
    const fields = ["q", "language", "status", "owner", "review", "group", "sort", "view", "columns"];
    const navigation = new URL(location.href);
    if (navigation.searchParams.get("reset") === "1") {
        try {
            localStorage.removeItem(preferenceKey);
            localStorage.removeItem(legacyGroupKey);
        } catch { /* The server already rendered the default view. */ }
        if (workspaceSearch) workspaceSearch.elements.q.value = "";
        history.replaceState(null, "", navigation.pathname);
    } else {
        const prefs = catalogPreferences();
        let restore = false;
        for (const name of fields) {
            const field = catalogFilters.elements[name];
            const value = name === "view" && prefs.view === "compact" ? "browse" : prefs[name];
            if (navigation.searchParams.has(name) || typeof value !== "string" || value === field.value) continue;
            if (field.options && ![...field.options].some(option => option.value === value)) continue;
            navigation.searchParams.set(name, value);
            restore = true;
        }
        if (restore) location.replace(navigation);
    }
    catalogFilters.addEventListener("submit", () => {
        rememberCatalog(Object.fromEntries(new FormData(catalogFilters)));
    });
    for (const link of catalogFilters.querySelectorAll("[data-clear-filter]")) {
        link.addEventListener("click", () => rememberCatalog({...catalogPreferences(), [link.dataset.clearFilter]: ""}));
    }
    for (const column of catalogFilters.querySelectorAll("[data-catalog-column]")) {
        column.addEventListener("change", () => {
            const columns = [...catalogFilters.querySelectorAll("[data-catalog-column]:checked")];
            catalogFilters.elements.columns.value = columns.map(input => input.value).join(",") || "none";
            catalogFilters.requestSubmit();
        });
    }
    for (const name of ["group", "sort", "view"]) {
        catalogFilters.elements[name].addEventListener("change", () => catalogFilters.requestSubmit());
    }
}

const importSettings = document.querySelector("#import-settings");
if (importSettings) {
    const confirmImport = document.querySelector("#import-confirm");
    const staleMessage = document.querySelector("[data-import-stale]");
    const mode = importSettings.elements.mode;
    const hints = {
        new: "Create a draft at revision 1 using the next available ID.",
        update: "Retain the existing ID. Material changes advance its revision.",
        preserve: "Retain the source ID and revision for a migration or restoration.",
    };
    function changeImport(event) {
        if (event.target.form !== importSettings) return;
        if (event.target === mode) {
            document.querySelector("[data-import-mode-help]").textContent = hints[mode.value];
            for (const fields of importSettings.querySelectorAll("[data-mode-fields]")) {
                fields.disabled = fields.dataset.modeFields !== mode.value;
            }
        }
        if (confirmImport) {
            for (const control of confirmImport.querySelectorAll("input[type=checkbox],button")) {
                control.disabled = true;
            }
        }
        staleMessage.hidden = false;
    }
    document.addEventListener("input", changeImport);
    document.addEventListener("change", changeImport);
}

for (const menu of document.querySelectorAll(".action-menu")) {
    menu.addEventListener("keydown", event => {
        if (event.key === "Escape" && menu.open) {
            menu.open = false;
            menu.querySelector("summary").focus();
            event.preventDefault();
        }
    });
    document.addEventListener("click", event => {
        if (menu.open && !menu.contains(event.target)) menu.open = false;
    });
}

const classificationForms = new Set();
for (const root of document.querySelectorAll(".classification-field")) {
    const form = root.querySelector("input").form;
    if (!form) continue;
    if (!classificationForms.has(form)) {
        const format = document.createElement("input");
        format.type = "hidden";
        format.name = "classification_format";
        format.value = "json";
        form.append(format);
        classificationForms.add(form);
    }
    setupClassificationField(root, form);
}

for (const field of document.querySelectorAll("[data-boolean-control]")) {
    const select = field.querySelector("select");
    if (select.value && !["true", "false"].includes(select.value)) continue;
    const toggle = document.createElement("input");
    toggle.type = "checkbox";
    const label = field.cloneNode(false);
    label.removeAttribute("data-boolean-control");
    label.className = "check-inline";
    label.append(toggle, field.firstChild.textContent);
    const state = document.createElement("span");
    state.className = "muted";
    state.setAttribute("role", "status");
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "text-button";
    clear.textContent = "Clear";
    const group = document.createElement("div");
    group.className = "boolean-field";
    group.append(label, state, clear);
    field.after(group);
    field.hidden = true;
    function show() {
        toggle.checked = select.value === "true";
        state.textContent = select.value ? (toggle.checked ? "True" : "False") : "Not set";
        clear.hidden = !select.value;
    }
    function set(value) {
        select.value = value;
        select.dispatchEvent(new Event("input", {bubbles: true}));
        show();
    }
    toggle.addEventListener("change", () => set(toggle.checked ? "true" : "false"));
    clear.addEventListener("click", () => { set(""); toggle.focus(); });
    select.form?.addEventListener("kbforge:restore-draft", show);
    show();
}

function decodeClassificationValues(value) {
    try {
        const values = JSON.parse(value);
        if (Array.isArray(values) && values.every(item => typeof item === "string")) return values;
    } catch {
        // Drafts saved before the chip editor used comma-separated values.
    }
    return value.split(",").map(item => item.trim()).filter(Boolean);
}

function setupClassificationField(root, form) {
    const field = root.querySelector("input");
    const single = root.hasAttribute("data-single");
    const label = root.querySelector("label");
    const choices = JSON.parse(root.dataset.choices).map(choice =>
        typeof choice === "string" ? {value: choice, title: choice} : choice
    );
    const labels = new Map(choices.map(({value, title}) => [value, title]));
    const aliases = new Map(Object.entries(JSON.parse(root.dataset.aliases)));
    const searchKey = value => value.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
    const key = field.name === "related" ? value => value.trim() : searchKey;
    const canonical = value => aliases.get(searchKey(value)) ?? value.trim();
    const unique = values => {
        const names = new Map();
        for (const value of values) {
            const label = canonical(value);
            const normalized = key(label);
            if (normalized && !names.has(normalized)) names.set(normalized, label);
        }
        return names;
    };

    const control = document.createElement("div");
    control.className = "classification-control";
    const chips = document.createElement("ul");
    chips.className = "classification-chips";
    chips.setAttribute("aria-label", label.textContent + " selected values");
    const input = document.createElement("input");
    input.id = field.id + "-input";
    input.autocomplete = "off";
    if (single && field.hasAttribute("form")) input.setAttribute("form", form.id);
    input.placeholder = single ? "Type or select an owner" : "Type or select a value";
    input.setAttribute("role", "combobox");
    input.setAttribute("aria-autocomplete", "list");
    const suggestions = document.createElement("ul");
    suggestions.className = "classification-options";
    suggestions.id = field.id + "-suggestions";
    suggestions.setAttribute("role", "listbox");
    suggestions.setAttribute("aria-label", label.textContent + " suggestions");
    input.setAttribute("aria-controls", suggestions.id);
    label.htmlFor = input.id;
    field.type = "hidden";
    control.append(...(single ? [input, suggestions] : [chips, input, suggestions]));
    root.append(control);

    let stored = JSON.parse(root.dataset.values);
    let selected = unique(stored);
    if (single) input.value = field.value;
    const serialize = items => single ? (items[0] ?? "") : JSON.stringify(items);
    let offered = [];
    let active = -1;

    function hideOptions() {
        suggestions.hidden = true;
        active = -1;
        input.setAttribute("aria-expanded", "false");
        input.removeAttribute("aria-activedescendant");
    }

    function renderChips() {
        chips.hidden = !selected.size;
        input.required = single && field.required;
        chips.replaceChildren(...Array.from(selected, ([name, value]) => {
            const item = document.createElement("li");
            item.title = labels.get(value) ?? value;
            const button = document.createElement("button");
            button.type = "button";
            button.dataset.value = name;
            button.setAttribute("aria-label", "Remove " + value);
            button.textContent = "×";
            item.append(value, button);
            return item;
        }));
    }

    function withValues(values) {
        const incoming = unique(values);
        return single && incoming.size ? incoming : unique([...selected.values(), ...incoming.values()]);
    }

    function sync(pending = false) {
        const items = single ? [input.value.trim()] : pending && input.value.trim() ? [...withValues([input.value]).values()] : stored;
        const serialized = serialize(items);
        if (serialized === field.value) return;
        field.value = serialized;
        field.dispatchEvent(new Event("input", {bubbles: true}));
    }

    function add(values) {
        if (single) {
            input.value = values[0]?.trim() ?? "";
            sync();
            hideOptions();
            return;
        }
        const next = withValues(values);
        input.value = "";
        const changed = single
            ? next.values().next().value !== selected.values().next().value
            : next.size !== selected.size;
        if (changed) {
            selected = next;
            stored = [...selected.values()];
            renderChips();
        }
        sync();
        hideOptions();
    }

    function offer() {
        const query = searchKey(input.value);
        const aliasMatches = new Set(
            [...aliases].filter(([alias]) => alias.includes(query)).map(([, label]) => key(label))
        );
        offered = choices.filter(({value, title, keywords = ""}) =>
            (single || !selected.has(key(value))) &&
            (searchKey(title + " " + keywords).includes(query) || aliasMatches.has(key(value)))
        ).slice(0, 8);
        const typed = canonical(input.value);
        const name = key(typed);
        if (query && !selected.has(name) && !choices.some(choice => key(choice.value) === name)) {
            offered.push({value: typed, title: "Add “" + typed + "”"});
        }
        hideOptions();
        suggestions.replaceChildren(...offered.map(({title}, index) => {
            const option = document.createElement("li");
            option.id = suggestions.id + "-" + index;
            option.dataset.index = index;
            option.setAttribute("role", "option");
            option.setAttribute("aria-selected", "false");
            option.textContent = title;
            return option;
        }));
        suggestions.hidden = !offered.length;
        input.setAttribute("aria-expanded", String(!suggestions.hidden));
    }

    function move(direction) {
        if (suggestions.hidden) offer();
        if (!offered.length) return;
        suggestions.children[active]?.setAttribute("aria-selected", "false");
        active = active < 0 && direction === -1
            ? offered.length - 1
            : (active + direction + offered.length) % offered.length;
        const target = suggestions.children[active];
        target.setAttribute("aria-selected", "true");
        input.setAttribute("aria-activedescendant", target.id);
        target.scrollIntoView({block: "nearest"});
    }

    input.addEventListener("focus", offer);
    input.addEventListener("input", event => {
        if (event.isComposing) return;
        if (!single && input.value.includes(",")) {
            add(input.value.split(","));
        } else {
            sync(true);
            offer();
        }
    });
    input.addEventListener("paste", event => {
        const pasted = event.clipboardData.getData("text");
        if (single || !/[,\r\n]/.test(pasted)) return;
        event.preventDefault();
        input.setRangeText(pasted.replace(/[\r\n]+/g, ","));
        add(input.value.split(","));
    });
    input.addEventListener("keydown", event => {
        if (event.isComposing) return;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            move(event.key === "ArrowDown" ? 1 : -1);
        } else if (event.key === "Escape" && !suggestions.hidden) {
            event.preventDefault();
            hideOptions();
        } else if (event.key === "Enter" && (input.value.trim() || active !== -1)) {
            event.preventDefault();
            add([active === -1 ? input.value : offered[active].value]);
        }
    });
    suggestions.addEventListener("pointerdown", event => event.preventDefault());
    suggestions.addEventListener("click", event => {
        const option = event.target.closest("[data-index]");
        if (option) add([offered[option.dataset.index].value]);
    });
    chips.addEventListener("click", event => {
        const button = event.target.closest("button[data-value]");
        if (!button) return;
        selected.delete(button.dataset.value);
        stored = [...selected.values()];
        input.focus();
        renderChips();
        sync(true);
    });
    root.addEventListener("focusout", event => {
        if (!root.contains(event.relatedTarget)) add([input.value]);
    });
    form.addEventListener("submit", () => add([input.value]), {capture: true});
    form.addEventListener("kbforge:restore-draft", () => {
        stored = single ? [field.value] : decodeClassificationValues(field.value);
        selected = unique(stored);
        input.value = single ? field.value : "";
        field.value = serialize(stored);
        renderChips();
        hideOptions();
    });

    field.value = serialize(stored);
    renderChips();
    hideOptions();
}

const editor = document.querySelector("#article-editor");
const body = editor?.elements.body;
const save = document.querySelector("#editor-save");
if (editor) {
    const tools = document.querySelector("#markdown-tools");
    const modes = document.querySelector("#editor-modes");
    const panes = document.querySelector(".editor-panes");
    const source = document.querySelector(".editor-source");
    const preview = document.querySelector(".editor-preview");
    const previewStatus = document.querySelector("#editor-preview-status");
    const previewContent = document.querySelector("#editor-preview-content");
    const saveState = document.querySelector("#editor-save-state");
    const saveError = document.querySelector("#editor-save-error");
    const layout = editor.closest(".editor-layout");
    const lineCount = document.querySelector("#editor-line-count");
    const recovery = setupDraftRecovery(editor);
    let dirty = false;
    const activity = document.body.dataset.supervised && Array.from(crypto.getRandomValues(new Uint8Array(16)),
        value => value.toString(16).padStart(2, "0")).join("");
    function reportActivity() {
        if (!activity) return;
        const body = new URLSearchParams({_token: editor.elements._token.value, draft: activity, dirty: dirty ? "yes" : "no"});
        fetch("/editor-activity", {method: "POST", body, keepalive: true}).catch(() => {});
    }
    if (activity) setInterval(() => { if (dirty) reportActivity(); }, 20000);
    let timer;
    let pending;

    function showLineCount() {
        const lines = body.value.split("\n").length;
        lineCount.textContent = lines === 1 ? "1 line" : lines + " lines";
    }

    function queuePreview(delay) {
        clearTimeout(timer);
        pending?.abort();
        if (!preview.hidden) timer = setTimeout(renderPreview, delay);
    }

    async function renderPreview() {
        const markdown = body.value;
        pending = new AbortController();
        const {signal} = pending;
        previewStatus.textContent = "Rendering preview…";
        try {
            const response = await fetch(editor.dataset.preview, {
                method: "POST",
                headers: {Accept: "text/plain"},
                body: new URLSearchParams({_token: editor.elements._token.value, body: markdown}),
                signal,
            });
            if (!response.ok) {
                const reason = response.headers.get("Content-Type")?.startsWith("text/plain")
                    ? await response.text() : "Could not render the preview.";
                throw new Error(reason);
            }
            const html = await response.text();
            if (signal.aborted) return;
            const fragment = document.createElement("template");
            fragment.innerHTML = html;
            // Keep heading anchors local to the preview and article links away from the draft.
            for (const element of fragment.content.querySelectorAll("[id]")) {
                element.id = "preview-" + element.id;
            }
            for (const link of fragment.content.querySelectorAll("a[href]")) {
                const href = link.getAttribute("href");
                if (href.startsWith("#")) {
                    link.setAttribute("href", "#preview-" + href.slice(1));
                } else {
                    link.target = "_blank";
                    link.rel = "noopener noreferrer";
                }
            }
            previewContent.replaceChildren(fragment.content);
            previewStatus.textContent = "";
        } catch (error) {
            if (!signal.aborted) {
                previewContent.replaceChildren();
                previewStatus.textContent = error.message + " You can continue editing.";
            }
        }
    }

    function updateMode(mode) {
        panes.dataset.mode = mode;
        source.hidden = tools.hidden = mode === "preview";
        preview.hidden = mode === "write";
        for (const button of modes.querySelectorAll("button")) {
            button.setAttribute("aria-pressed", String(button.dataset.mode === mode));
        }
        queuePreview(0);
    }

    modes.addEventListener("click", event => {
        const button = event.target.closest("button[data-mode]");
        if (button) updateMode(button.dataset.mode);
    });

    tools.addEventListener("click", event => {
        const button = event.target.closest("button[data-format]");
        if (!button) return;
        const format = button.dataset.format;
        let {selectionStart: start, selectionEnd: end} = body;
        if (format === "heading" || format === "list") {
            start = start === 0 ? 0 : body.value.lastIndexOf("\n", start - 1) + 1;
            const lineEnd = body.value.indexOf("\n", end > start && body.value[end - 1] === "\n" ? end - 1 : end);
            end = lineEnd < 0 ? body.value.length : lineEnd;
        }
        const selected = body.value.slice(start, end);
        if (format === "mermaid") {
            const diagram = selected.trim() || "flowchart TD\n    A[Check status] --> B[Record result]";
            const before = start === 0 || body.value.slice(0, start).endsWith("\n\n") ? "" : "\n\n";
            const after = end === body.value.length ? "\n" : "\n\n";
            const fence = "```mermaid\n";
            body.focus();
            body.setRangeText(before + fence + diagram + "\n```" + after, start, end, "end");
            body.setSelectionRange(start + before.length + fence.length, start + before.length + fence.length + diagram.length);
            body.dispatchEvent(new Event("input", {bubbles: true}));
            return;
        }
        const replacement = {
            heading: () => "## " + (selected || "Heading"),
            list: () => (selected || "List item").split("\n").map(line => "- " + line).join("\n"),
            bold: () => "**" + (selected || "bold text") + "**",
            italic: () => "_" + (selected || "italic text") + "_",
            link: () => "[" + (selected || "link text") + "](https://example.com)",
        }[format]();
        body.focus();
        body.setRangeText(replacement, start, end, "end");
        if (format === "link") {
            body.setSelectionRange(start + replacement.lastIndexOf("(") + 1, start + replacement.length - 1);
        } else if (!selected) {
            const offset = {heading: 3, list: 2, bold: 2, italic: 1}[format];
            const suffix = format === "bold" || format === "italic" ? offset : 0;
            body.setSelectionRange(start + offset, start + replacement.length - suffix);
        }
        body.dispatchEvent(new Event("input", {bubbles: true}));
    });

    document.addEventListener("input", event => {
        if (event.target.form !== editor) return;
        recovery.changed();
        if (!dirty) {
            dirty = true;
            saveState.textContent = "Unsaved changes";
            reportActivity();
        }
        if (event.target === body) {
            showLineCount();
            queuePreview(450);
        }
    });

    document.addEventListener("invalid", event => {
        if (event.target.form !== editor && event.target.form?.id !== "image-upload") return;
        const section = event.target.closest("details");
        if (section) section.open = true;
    }, true);

    document.addEventListener("keydown", event => {
        if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "s") {
            event.preventDefault();
            save.click();
        }
    });

    editor.addEventListener("submit", async event => {
        event.preventDefault();
        if (save.disabled) return;
        recovery.checkpoint();
        const draft = new URLSearchParams(new FormData(editor));
        let focusRevision = false;
        saveError.hidden = true;
        save.disabled = layout.inert = true;
        saveState.textContent = "Saving…";
        try {
            const response = await fetch(editor.action, {
                method: "POST", headers: {Accept: "text/plain"}, body: draft,
            });
            const message = response.headers.get("Content-Type")?.startsWith("text/plain")
                ? await response.text() : "The server could not save this article.";
            if (!response.ok || !message.startsWith("/article?")) {
                const expired = response.status === 403 || response.status === 503;
                const stale = message.startsWith("The file changed ");
                if (expired || stale) {
                    recovery.blockedSave();
                    const reason = stale ? "The saved article changed while this editor was open."
                        : response.status === 403 ? "KB Forge could not accept this editor form." : message;
                    saveError.textContent = reason + " Download your edits before closing or reloading this tab. Open the latest editor separately to review the current article.";
                } else {
                    saveError.textContent = message + " Your draft is still in the editor.";
                }
                saveError.hidden = false;
                if (message.startsWith("Enter a revision note")) {
                    document.querySelector("#editor-revision").open = true;
                    focusRevision = true;
                }
                return;
            }
            dirty = false;
            reportActivity();
            recovery.saved();
            window.location.assign(message);
        } catch {
            saveError.textContent = "Could not reach KB Forge. Your draft is still in the editor.";
            saveError.hidden = false;
        } finally {
            save.disabled = layout.inert = false;
            if (focusRevision) editor.elements.change_summary.focus();
            saveState.textContent = dirty ? "Unsaved changes" : "";
        }
    });

    window.addEventListener("beforeunload", event => {
        if (dirty) {
            recovery.checkpoint();
            event.preventDefault();
            event.returnValue = "";
        }
    });

    tools.hidden = modes.hidden = lineCount.hidden = false;
    showLineCount();
}

const upload = document.querySelector("#image-upload");
if (upload) {
    const drawer = document.querySelector("#image-drawer");
    const input = upload.querySelector("#image-file");
    const queue = upload.querySelector("#image-queue");
    const status = upload.querySelector("#upload-error");
    const button = upload.querySelector("button[type=submit]");
    const library = upload.querySelector("#image-library");
    const widthInput = upload.elements.width;
    const entries = new Map();

    function imageWidth() {
        const width = widthInput.value;
        return /^[0-9]+$/.test(width) ? width + "px" : width;
    }

    function insertImages(references, override = upload.elements.indent.value) {
        if (body.closest(".editor-source").hidden) {
            document.querySelector('#editor-modes [data-mode="write"]').click();
        }
        const position = body.selectionEnd;
        const lineEnd = body.value.indexOf("\n", position);
        const insertAt = lineEnd < 0 ? body.value.length : lineEnd;
        const lineStart = position === 0 ? 0 : body.value.lastIndexOf("\n", position - 1) + 1;
        const line = body.value.slice(lineStart, insertAt);
        const marker = line.match(/^ *(?:[-+*]|\d{1,9}[.)]) +/);
        const indent = " ".repeat(override === "" ? (marker?.[0].length ?? 0) : Number(override));
        const images = references.map(reference => indent + reference).join("\n\n");
        body.setRangeText((insertAt ? "\n\n" : "") + images + "\n", insertAt, insertAt, "end");
        body.focus();
        body.dispatchEvent(new Event("input", {bubbles: true}));
    }

    function addAssetActions(item) {
        for (const label of ["Insert", "Copy Markdown"]) {
            const control = document.createElement("button");
            control.type = "button";
            control.className = "button secondary";
            control.textContent = label;
            control.setAttribute("aria-label", label + " for " + item.dataset.asset);
            control.addEventListener("click", async () => {
                if (!widthInput.reportValidity()) return;
                if (label === "Insert" && !upload.elements.indent.reportValidity()) return;
                const name = item.dataset.asset;
                const description = upload.elements.reuse_alt.value.trim()
                    || name.replace(/\.[^.]+$/, "").replace(/-/g, " ");
                const alt = description.replace(/[\\[\]]/g, "\\$&");
                const width = imageWidth();
                const markdown = `![${alt}](assets/${name})` + (width ? `{width=${width}}` : "");
                if (label === "Insert") {
                    insertImages([markdown]);
                    status.textContent = "Image inserted. Edit the alternative text if needed, then save.";
                    return;
                }
                try {
                    await navigator.clipboard.writeText(markdown);
                    status.textContent = "Markdown copied.";
                } catch {
                    const fallback = document.createElement("input");
                    fallback.readOnly = true;
                    fallback.value = markdown;
                    fallback.setAttribute("aria-label", "Image Markdown");
                    status.replaceChildren("Copy the selected Markdown.", fallback);
                    fallback.select();
                }
            });
            item.append(control);
        }
    }

    for (const item of library.children) addAssetActions(item);
    document.querySelector("#open-image-drawer").addEventListener("click", () => {
        drawer.open = true;
        drawer.querySelector("summary").focus();
    });

    function queueImages(files) {
        if (button.disabled) return;
        drawer.open = true;
        const rejected = [];
        for (const file of files) {
            if (!/\.(png|jpe?g|gif|webp|svg)$/i.test(file.name) || file.size > 8 * 1024 * 1024 || !file.size) {
                rejected.push(file.name);
                continue;
            }
            const row = document.createElement("div");
            row.className = "image-entry";
            const label = document.createElement("label");
            label.textContent = "Alternative text for " + file.name;
            const alt = document.createElement("input");
            alt.required = true;
            alt.value = file.name.replace(/\.[^.]+$/, "").replace(/[-_]+/g, " ");
            label.append(alt);
            const remove = document.createElement("button");
            remove.type = "button";
            remove.className = "button secondary";
            remove.textContent = "Remove";
            remove.setAttribute("aria-label", "Remove " + file.name);
            remove.addEventListener("click", () => {
                entries.delete(row);
                row.remove();
            });
            row.append(label, remove);
            queue.append(row);
            entries.set(row, {file, alt});
        }
        status.textContent = rejected.length
            ? "Use PNG, JPEG, GIF, WebP, or SVG up to 8 MiB. Skipped " + rejected.join(", ") + "."
            : entries.size + " image(s) ready. Review the alternative text, then attach.";
    }

    input.addEventListener("change", () => {
        queueImages(input.files);
        input.value = "";
    });

    for (const target of [upload, body]) {
        target.addEventListener("dragover", event => {
            if (event.dataTransfer.types.includes("Files")) event.preventDefault();
        });
        target.addEventListener("drop", event => {
            if (!event.dataTransfer.files.length) return;
            event.preventDefault();
            queueImages(event.dataTransfer.files);
        });
    }

    body.addEventListener("paste", event => {
        const files = [...event.clipboardData.files].filter(file => file.type.startsWith("image/"));
        if (!files.length || event.clipboardData.getData("text/plain")) return;
        event.preventDefault();
        queueImages(files);
    });

    function readImage(file) {
        return new Promise((resolve, reject) => {
            const reader = new FileReader();
            reader.onerror = () => reject(new Error("Could not read the file."));
            reader.onload = () => resolve(
                reader.result.split(",")[1].replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "")
            );
            reader.readAsDataURL(file);
        });
    }

    upload.addEventListener("submit", async event => {
        event.preventDefault();
        if (button.disabled) return;
        if (!entries.size) {
            status.textContent = "Choose at least one image.";
            return;
        }
        const width = imageWidth();
        const indent = upload.elements.indent.value;
        const references = [];
        const failed = [];
        button.disabled = input.disabled = save.disabled = true;
        for (const control of queue.querySelectorAll("input,button")) control.disabled = true;
        try {
            for (const [row, {file, alt}] of entries) {
                status.textContent = "Attaching " + file.name + "…";
                try {
                    const form = new URLSearchParams({
                        _token: upload.elements._token.value,
                        filename: file.name,
                        alt: alt.value,
                        width,
                        insert: "draft",
                        image: await readImage(file),
                    });
                    const response = await fetch(upload.action, {
                        method: "POST", headers: {Accept: "text/plain"}, body: form,
                    });
                    if (!response.ok) {
                        const reason = response.headers.get("Content-Type")?.startsWith("text/plain")
                            ? await response.text() : "Upload failed.";
                        throw new Error(reason);
                    }
                    const {markdown, name} = await response.json();
                    references.push(markdown);
                    const item = document.createElement("li");
                    item.dataset.asset = name;
                    const filename = document.createElement("code");
                    filename.textContent = name;
                    item.append(filename);
                    addAssetActions(item);
                    library.append(item);
                    upload.querySelector("#image-empty").hidden = true;
                    upload.querySelector("#reuse-alt-label").hidden = false;
                    entries.delete(row);
                    row.remove();
                } catch (error) {
                    failed.push(file.name + " — " + error.message);
                }
            }
            if (references.length) {
                insertImages(references, indent);
            }
            const inserted = references.length ? references.length + " image(s) inserted. Save the article. " : "";
            status.textContent = inserted + (failed.length ? "Some images could not be attached. " + failed.join(" ") : "");
        } finally {
            button.disabled = input.disabled = save.disabled = false;
            for (const control of queue.querySelectorAll("input,button")) control.disabled = false;
        }
    });
}

const importUpload = document.querySelector("[data-import-upload]");
if (importUpload) {
    importUpload.addEventListener("submit", event => {
        if (importUpload.elements.file_data.value) return;
        event.preventDefault();
        const input = importUpload.querySelector("input[type=file]");
        const message = importUpload.querySelector("[data-import-status]");
        const button = importUpload.querySelector("button");
        const file = input.files[0];
        if (!file || file.size > 16 * 1024 * 1024) {
            message.textContent = "Choose a source file up to 16 MiB.";
            return;
        }
        button.disabled = true;
        message.textContent = importUpload.dataset.importUpload || "Inspecting source…";
        const reader = new FileReader();
        reader.onerror = () => {
            message.textContent = "Could not read the selected file.";
            button.disabled = false;
        };
        reader.onload = () => {
            importUpload.elements.filename.value = file.name;
            importUpload.elements.file_data.value = String(reader.result).split(",")[1]
                .replaceAll("+", "-").replaceAll("/", "_");
            importUpload.submit();
        };
        reader.readAsDataURL(file);
    });
}


const bulkSelection = document.querySelector("#bulk-selection");
if (bulkSelection) {
    const choices = [...document.querySelectorAll(".catalog-select")];
    const buttons = bulkSelection.querySelectorAll("button");
    const key = "kbforge:catalog-selection:" + document.body.dataset.collection;
    const scope = bulkSelection.dataset.selectionScope;
    const selected = new Set(choices.filter(choice => choice.checked).map(choice => choice.value));
    function restoreSelection() {
        try {
            const saved = JSON.parse(sessionStorage.getItem(key) || "null");
            if (saved?.scope !== scope || !Array.isArray(saved.editions)) return;
            selected.clear();
            for (const edition of saved.editions) if (typeof edition === "string") selected.add(edition);
        } catch {
            // Selection on the current page still works without browser storage.
        }
    }
    if (new URL(location.href).searchParams.has("page")) restoreSelection();
    else {
        try { sessionStorage.removeItem(key); } catch { /* Storage is optional. */ }
    }
    const refresh = () => {
        for (const choice of choices) choice.checked = selected.has(choice.value);
        const count = selected.size;
        for (const button of buttons) button.disabled = !count;
        bulkSelection.querySelector("[role=status]").textContent = count ? count + " selected" : "";
    };
    function saveSelection() {
        try {
            sessionStorage.setItem(key, JSON.stringify({scope, editions: [...selected]}));
        } catch { /* Storage is optional. */ }
    }
    document.querySelector(".catalog-results").addEventListener("change", (event) => {
        if (!choices.includes(event.target)) return;
        if (event.target.checked) selected.add(event.target.value);
        else selected.delete(event.target.value);
        refresh();
        saveSelection();
    });
    window.addEventListener("pageshow", (event) => {
        if (event.persisted) {
            restoreSelection();
            refresh();
        }
    });
    bulkSelection.addEventListener("formdata", (event) => {
        event.formData.delete("edition");
        for (const edition of selected) event.formData.append("edition", edition);
    });
    bulkSelection.addEventListener("submit", () => {
        try { sessionStorage.removeItem(key); } catch { /* Storage is optional. */ }
    });
    refresh();
}


for (const publication of document.querySelectorAll("[data-publication-operation]")) {
    const status = publication.querySelector("[role=status]");
    if (status) {
        publication.addEventListener("submit", () => { status.hidden = false; });
        addEventListener("pageshow", () => { status.hidden = true; });
    }
}


const bulkSettings = document.querySelector("#bulk-settings");
if (bulkSettings) {
    const {field, operation} = bulkSettings.elements;
    const panels = [...bulkSettings.querySelectorAll("[data-bulk-field]")];
    function updateBulkField() {
        const multi = ["categories", "products", "tags", "regions", "countries"].includes(field.value);
        for (const option of operation.options) {
            const allowed = option.value === "replace" ||
                (option.value === "clear" && field.value && field.value !== "owner") ||
                (multi && ["add", "remove"].includes(option.value));
            option.hidden = option.disabled = !allowed;
        }
        if (!operation.value || operation.selectedOptions[0]?.disabled) operation.value = "replace";
        const operationLabel = bulkSettings.querySelector("[data-operation-label]");
        operationLabel.hidden = operation.disabled = !multi;
        for (const panel of panels) {
            panel.hidden = panel.disabled = panel.dataset.bulkField !== field.value || (multi && operation.value === "clear");
            const clear = panel.querySelector("[name=clear_value]");
            const input = panel.querySelector("[data-bulk-value]");
            if (clear) input.hidden = input.disabled = clear.checked;
        }
    }
    field.addEventListener("change", updateBulkField);
    bulkSettings.addEventListener("change", event => {
        if (event.target === operation || event.target.name === "clear_value") updateBulkField();
    });
    updateBulkField();
}


const publicationSettings = document.querySelector("#publication-settings");
if (publicationSettings) {
    const key = "kbforge:publication-formats:" + document.body.dataset.collection + ":" + publicationSettings.dataset.destination;
    const {pdf, api} = publicationSettings.elements;
    try {
        if (publicationSettings.dataset.restoreOptions === "yes") {
            const saved = JSON.parse(localStorage.getItem(key));
            if (typeof saved?.pdf === "boolean") pdf.checked = saved.pdf;
            if (typeof saved?.api === "boolean") api.checked = saved.api;
        }
    } catch { /* Optional browser preferences. */ }
    publicationSettings.addEventListener("change", () => {
        try { localStorage.setItem(key, JSON.stringify({pdf: pdf.checked, api: api.checked})); }
        catch { /* Optional browser preferences. */ }
        invalidatePreview("#publish-confirm");
    });
}

function invalidatePreview(checkbox) {
    const form = document.querySelector(checkbox)?.form;
    if (!form) return;
    const button = form.querySelector("button");
    if (button.disabled) return;
    button.disabled = true;
    const message = document.createElement("p");
    message.setAttribute("role", "status");
    message.textContent = "Options changed. Run the preview again to confirm.";
    form.append(message);
}

if (bulkSettings) {
    for (const event of ["input", "change"]) {
        bulkSettings.addEventListener(event, () => invalidatePreview("#bulk-confirm"));
    }
}
