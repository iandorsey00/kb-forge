"use strict";

const get = id => document.getElementById(id);
const key = "kbforge-acceptance-session";
if (location.hash) {
    sessionStorage.setItem(key, location.hash.slice(1));
    history.replaceState(null, "", location.pathname);
}
const token = sessionStorage.getItem(key) || "";
let state;
let current;
let view = "automated";
let timer;
let updates = Promise.resolve();
const drafts = new Map();
const imageURLs = new Set();
const automaticRows = new Map();
const desktop = matchMedia("(min-width: 64rem)");
const automaticLog = get("auto-results");
let following = sessionStorage.getItem("acceptance-following") !== "false";
let readingPosition = Number(sessionStorage.getItem("acceptance-reading-position")) || 0;
let preference = {app_percent: 75, layout: "split"};
let collapsed = false;

function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (className) element.className = className;
    return element;
}

function error(message) {
    get("notice").textContent = message;
    get("notice").hidden = !message;
}

async function request(path, data, {raw = false, keepalive = false} = {}) {
    const headers = {"X-KB-Acceptance": token};
    let options = {headers};
    if (data !== undefined) {
        headers["Content-Type"] = raw ? "application/octet-stream" : "application/json";
        options = {headers, method: "POST", body: raw ? data : JSON.stringify(data), keepalive};
    }
    const response = await fetch(path, options);
    if (!response.ok) {
        const problem = await response.json().catch(() => ({}));
        throw new Error(problem.error || "The runner could not complete the request.");
    }
    return response;
}

async function download(path, filename) {
    const response = await request(path);
    const name = response.headers.get("Content-Disposition")?.match(/filename="([\w.-]+)"/)?.[1];
    const url = URL.createObjectURL(await response.blob());
    const link = node("a");
    link.href = url;
    link.download = name || filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 30000);
}

function artifactURL(file) { return "/api/artifact?" + new URLSearchParams({file}); }

function attachPreview(file, container, remove) {
    if (!/\.(png|jpg|jpeg|webp)$/i.test(file)) return;
    const figure = node("figure");
    const image = node("img");
    image.alt = "Acceptance screenshot";
    image.loading = "lazy";
    figure.append(image);
    if (remove) {
        const button = node("button", "Remove screenshot");
        button.addEventListener("click", () => perform(remove));
        figure.append(button);
    }
    container.append(figure);
    request(artifactURL(file)).then(response => response.blob()).then(blob => {
        if (!figure.isConnected) return;
        const url = URL.createObjectURL(blob);
        imageURLs.add(url);
        image.src = url;
    }).catch(() => { image.alt = "Screenshot unavailable"; });
}

function clearImages() {
    for (const url of imageURLs) URL.revokeObjectURL(url);
    imageURLs.clear();
}

function assessment(task) {
    return drafts.get(task) || state.assisted.find(row => row.id === task) ||
        {status: "", feedback: "", artifacts: []};
}

function draftKey(task) { return "kbforge-acceptance-draft-" + state.fixture_id + "-" + task; }

function badge(text, tone = "") {
    const label = node("span", text, "badge");
    label.dataset.tone = tone;
    return label;
}

function tone(status) {
    return status === "PASS" ? "pass" : ["FAIL", "BLOCKED", "NEEDS IMPROVEMENT"].includes(status) ? "fail" : "";
}

function titleFor(name) { return name.split(".").at(-1).replace(/^test_/, "").replaceAll("_", " "); }

function placeLog() {
    if (get("automated").hidden) return;
    automaticLog.scrollTop = following ? automaticLog.scrollHeight : readingPosition;
    get("follow-state").textContent = following ? "Following latest results" : "Following paused while you read";
}

function showAuto() {
    const checks = get("prerequisites");
    checks.replaceChildren(...Object.entries(state.prerequisites).map(([name, available]) =>
        badge(name + (available ? " available" : " missing"), available ? "pass" : "fail")));
    get("auto-progress").textContent = state.current_check
        ? "Running " + titleFor(state.current_check)
        : state.automated.length + " of " + state.case_names.length + " checks recorded";
    get("run-checks").hidden = state.mode === "assisted" || state.running || state.preparation === "preparing"
        || state.automated.length === state.case_names.length;
    get("pause-checks").hidden = !state.running;
    get("auto-log-controls").hidden = !state.automated.length;
    for (const row of state.automated) {
        const signature = JSON.stringify(row);
        const old = automaticRows.get(row.name);
        if (old?.signature === signature) {
            old.retry.disabled = state.running || state.mode === "assisted" || state.preparation === "preparing";
            continue;
        }
        const details = node("details");
        details.dataset.check = row.name;
        details.open = old?.details.open || false;
        const summary = node("summary");
        summary.append(badge(row.status, tone(row.status)), " ", titleFor(row.name));
        details.append(summary);
        if (row.feedback) details.append(node("p", row.feedback));
        if (row.category) details.append(node("p", "Type: " + row.category));
        for (const file of row.artifacts) {
            const button = node("button", "Download " + file.split("/").at(-1));
            button.addEventListener("click", () => perform(() => download(artifactURL(file), file.split("/").at(-1))));
            details.append(button, " ");
        }
        const retry = node("button", "Retest this check");
        retry.disabled = state.running || state.mode === "assisted" || state.preparation === "preparing";
        retry.addEventListener("click", () => perform(async () => {
            await request("/api/run", {check: row.name});
            await refresh();
        }));
        details.append(retry);
        old?.details.remove();
        automaticLog.append(details);
        automaticRows.set(row.name, {signature, details, retry});
    }
    const counts = state.summary.automated_counts;
    const summary = get("auto-summary");
    summary.hidden = !state.automated.length;
    const totals = ["PASS", "FAIL", "SKIP", "BLOCKED", "PENDING"].map(status => `${counts[status] || 0} ${status.toLowerCase()}`);
    const text = totals.join(" · ");
    if (summary.textContent !== text) summary.textContent = text;
    placeLog();
}

function showPreparation() {
    const ready = state.preparation === "ready";
    const preparing = state.preparation === "preparing";
    const failed = state.preparation === "failed";
    get("preparation").hidden = state.mode === "auto" || view === "results" || (view === "assisted" && ready);
    get("preparation-status").textContent = {
        not_prepared: "Not prepared. The workspace uses a disposable fictional collection.",
        preparing: "Preparing the fictional collection, sample releases, and import fixture…",
        ready: "Ready for assisted review.",
        failed: "Workspace preparation failed.",
    }[state.preparation];
    get("preparation-error").hidden = !failed;
    get("preparation-error").textContent = state.preparation_error || "";
    const button = get("prepare");
    button.hidden = ready;
    button.disabled = preparing || state.running || (state.mode === "both" && state.automated.length < state.case_names.length);
    button.textContent = preparing ? "Preparing…" : failed ? "Retry preparation" : "Prepare assisted workspace";
    get("start-assisted").hidden = !ready;
}

function showWorkspace(task) {
    const section = get("assisted");
    const rehearsal = task.id === "update";
    const base = rehearsal ? state.rehearsal : state.workspace;
    const route = base && task.route ? base + task.route : "";
    const split = Boolean(!rehearsal && route && desktop.matches && preference.layout === "split");
    const iframe = get("application");
    section.dataset.layout = split ? "split" : "separate";
    section.toggleAttribute("data-collapsed", split && collapsed);
    section.style.setProperty("--app-width", preference.app_percent + "%");
    get("workspace-tools").hidden = !route;
    get("open-workspace").href = route;
    get("toggle-layout").hidden = rehearsal || !desktop.matches;
    get("toggle-layout").textContent = split ? "Separate window mode" : "Split view";
    get("toggle-pane").hidden = !split;
    get("toggle-pane").textContent = collapsed ? "Show feedback pane" : "Hide feedback pane";
    get("toggle-pane").setAttribute("aria-expanded", String(!collapsed));
    get("task-pane").hidden = split && collapsed;
    const divider = get("divider");
    divider.hidden = !split || collapsed;
    divider.setAttribute("aria-valuenow", preference.app_percent);
    divider.setAttribute("aria-valuetext", preference.app_percent + "% application width");
    iframe.hidden = !split;
    if (split && iframe.getAttribute("src") !== route) iframe.src = route;
}

function showRehearsal() {
    get("rehearsal").hidden = current !== "update";
    const preparing = state.rehearsal_status === "preparing";
    const ready = state.rehearsal_status === "ready";
    get("prepare-rehearsal").disabled = preparing;
    get("prepare-rehearsal").hidden = ready;
    get("rehearsal-status").textContent = ready ? "Fictional stable update is ready to rehearse."
        : preparing ? "Preparing a disposable Git checkout and two fictional workspaces…"
        : state.rehearsal_error || "The rehearsal uses a separate local Git repository.";
}

function showTask(focus = false) {
    const task = state.tasks.find(item => item.id === current);
    if (!task) return;
    const index = state.tasks.indexOf(task);
    const saved = assessment(current);
    get("task-progress").textContent = "Task " + (index + 1) + " of " + state.tasks.length;
    get("task-title").textContent = task.name;
    get("task-instructions").textContent = task.instructions;
    get("task-expected").textContent = task.expected;
    get("feedback").value = saved.feedback || "";
    for (const rating of document.querySelectorAll("[name=rating]")) rating.checked = rating.value === saved.status;
    get("task-select").replaceChildren(...state.tasks.map(item => {
        const option = node("option", item.name);
        option.value = item.id;
        option.selected = item.id === current;
        return option;
    }));
    showWorkspace(task);
    showRehearsal();
    get("fixture").hidden = task.id !== "settings" || !state.fixture_path;
    get("fixture-path").value = state.fixture_path;
    get("capture").hidden = !task.route || !state.capture_available || task.id === "update" && !state.rehearsal;
    get("back").disabled = index === 0;
    get("next").textContent = index === state.tasks.length - 1 ? "Review results" : "Next task";
    get("task-retest").hidden = !saved.status;
    clearImages();
    const pictures = get("screenshots");
    pictures.replaceChildren();
    for (const file of saved.artifacts) {
        attachPreview(file, pictures, async () => {
            await flush();
            await request("/api/remove", {task: task.id, file});
            await refresh();
            showTask();
        });
    }
    if (focus) {
        get("task-pane").scrollTop = 0;
        get(get("task-pane").hidden ? "toggle-pane" : "task-title").focus({preventScroll: true});
    }
}

function showResults() {
    clearImages();
    const states = ["PASS", "FAIL", "SKIP", "BLOCKED"];
    const assessments = ["PASS", "NEEDS IMPROVEMENT", "FAIL", "SKIP"];
    const count = (rows, value) => rows.filter(row => row.status === value).length;
    const autoPending = state.mode !== "assisted" && !state.summary.automated_accepted;
    const humanPending = state.mode !== "auto" && !state.summary.assisted_accepted;
    get("completion").textContent = autoPending || humanPending ? "Acceptance needs review" : "Selected acceptance checks complete";
    get("counts").replaceChildren(
        ...states.map(status => badge("Automated " + status + " " + count(state.automated, status), tone(status))),
        ...assessments.map(status => badge("Assisted " + status + " " + count(state.assisted, status), tone(status)))
    );
    const feedback = get("feedback-results");
    feedback.replaceChildren();
    for (const result of [...state.automated.filter(item => item.status !== "PASS"), ...state.assisted]) {
        const row = node("div");
        row.append(node("strong", result.id ? result.name : titleFor(result.name)), " ",
                   badge(result.status || "Draft", tone(result.status)), node("p", result.feedback));
        const images = node("div", "", "screenshots");
        row.append(images);
        feedback.append(row);
        for (const file of result.artifacts) attachPreview(file, images);
    }
    if (!feedback.childElementCount) feedback.append(node("p", "No findings or feedback recorded."));
    get("history").hidden = !state.history.length;
    get("history-results").replaceChildren(...state.history.map(entry => node("p",
        entry.at + " · " + (entry.result.id ? entry.result.name : titleFor(entry.result.name)) + " · " +
        (entry.result.status || "Draft") + (entry.result.feedback ? " · " + entry.result.feedback : ""))));
    get("environment").replaceChildren(...Object.entries(state.configuration).flatMap(([name, value]) => [
        node("dt", name.replaceAll("_", " ")), node("dd", typeof value === "string" ? value : JSON.stringify(value)),
    ]));
}

function show(viewName, focus = true) {
    view = viewName;
    for (const name of ["automated", "assisted", "results"]) {
        get(name).hidden = view !== name;
        document.querySelector('[data-view="' + name + '"]').setAttribute("aria-pressed", String(view === name));
    }
    if (view === "assisted") showTask(focus);
    if (view === "results") showResults();
    if (view === "automated") placeLog();
    showPreparation();
    if (view === "results" && focus) get("results-title").focus();
    if (view === "automated" && focus) get("automated-title").focus();
}

async function refresh() {
    const before = state;
    state = await (await request("/api/state")).json();
    get("version").textContent = state.configuration.candidate + " · " + state.configuration.commit.slice(0, 12);
    error(state.error);
    const assisted = document.querySelector('[data-view="assisted"]');
    assisted.disabled = state.mode === "auto" || !state.workspace;
    if (!before && state.ui_preferences) preference = state.ui_preferences;
    if (!before) for (const task of state.tasks) {
        const stored = sessionStorage.getItem(draftKey(task.id));
        if (stored) drafts.set(task.id, {...assessment(task.id), ...JSON.parse(stored)});
    }
    if (!current) current = state.assisted_cursor || state.tasks.find(task => !assessment(task.id).status)?.id || state.tasks[0].id;
    if (!before || state.running || before.running || before.automated.length !== state.automated.length) showAuto();
    showPreparation();
    if (view === "assisted" && before?.workspace !== state.workspace) showTask();
    if (view === "assisted" && current === "update") {
        showRehearsal();
        if (before?.rehearsal !== state.rehearsal) {
            updateWorkspace();
            get("capture").hidden = !state.rehearsal || !state.capture_available;
        }
    }
    if (view === "automated" && before && !before.workspace && state.workspace && state.assisted_cursor) show("assisted");
    if (view === "results" && (state.running || before?.running)) showResults();
}

async function perform(action) {
    try { await action(); }
    catch (problem) { error(problem.message); }
}

function markDraft() {
    const details = {status: document.querySelector("[name=rating]:checked")?.value || "",
                     feedback: get("feedback").value};
    drafts.set(current, {...assessment(current), ...details});
    sessionStorage.setItem(draftKey(current), JSON.stringify(details));
    get("save-state").textContent = "Saving…";
    clearTimeout(timer);
    timer = setTimeout(() => perform(flush), 180);
}

function flush(keepalive = false) {
    clearTimeout(timer);
    const pending = [...drafts.entries()];
    if (!pending.length) return updates;
    updates = updates.catch(() => {}).then(async () => {
        for (const [task, draft] of pending) {
            if (drafts.get(task) !== draft) continue;
            await request("/api/task", {task, status: draft.status, feedback: draft.feedback}, {keepalive});
            if (drafts.get(task) === draft) {
                drafts.delete(task);
                sessionStorage.removeItem(draftKey(task));
            }
            const index = state.assisted.findIndex(row => row.id === task);
            const saved = {...draft, id: task, name: state.tasks.find(item => item.id === task).name};
            if (index === -1) state.assisted.push(saved);
            else state.assisted[index] = saved;
        }
        if (!drafts.size) get("save-state").textContent = "Saved";
    });
    return updates;
}

async function move(task) {
    await flush();
    await request("/api/navigate", {task});
    current = task;
    showTask(true);
}

function click(id, action) { get(id).addEventListener("click", () => perform(action)); }

automaticLog.addEventListener("scroll", () => {
    if (get("automated").hidden) return;
    readingPosition = automaticLog.scrollTop;
    following = automaticLog.scrollHeight - automaticLog.clientHeight - readingPosition <= 28;
    sessionStorage.setItem("acceptance-following", String(following));
    sessionStorage.setItem("acceptance-reading-position", String(readingPosition));
    get("follow-state").textContent = following ? "Following latest results" : "Following paused while you read";
});
click("jump-latest", () => { following = true; placeLog(); });
click("prepare", async () => {
    const button = get("prepare");
    button.disabled = true;
    get("preparation-status").textContent = "Preparing the fictional workspace…";
    try { await request("/api/prepare", {}); }
    finally { await refresh(); }
});
click("start-assisted", () => show("assisted"));

function updateWorkspace() {
    const task = state?.tasks.find(item => item.id === current);
    if (task) showWorkspace(task);
}

let layoutWrite = Promise.resolve();
function saveLayout() {
    const payload = {...preference};
    layoutWrite = layoutWrite.catch(() => {}).then(() => request("/api/layout", payload));
    return layoutWrite;
}

click("toggle-layout", async () => {
    preference.layout = preference.layout === "split" ? "separate" : "split";
    collapsed = false;
    updateWorkspace();
    await saveLayout();
});
click("toggle-pane", () => { collapsed = !collapsed; updateWorkspace(); });
desktop.addEventListener("change", updateWorkspace);

const divider = get("divider");
function resizeWorkspace(percent) {
    preference.app_percent = Math.max(40, Math.min(82, Math.round(percent)));
    updateWorkspace();
}
divider.addEventListener("pointerdown", event => {
    if (event.button !== 0) return;
    divider.setPointerCapture(event.pointerId);
});
divider.addEventListener("pointermove", event => {
    if (!divider.hasPointerCapture(event.pointerId)) return;
    const bounds = divider.parentElement.getBoundingClientRect();
    resizeWorkspace(100 * (event.clientX - bounds.left) / bounds.width);
});
divider.addEventListener("lostpointercapture", () => perform(saveLayout));
divider.addEventListener("keydown", event => {
    const positions = {ArrowLeft: preference.app_percent - 2, ArrowRight: preference.app_percent + 2, Home: 40, End: 82};
    if (!(event.key in positions) || event.altKey || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    resizeWorkspace(positions[event.key]);
    perform(saveLayout);
});

for (const button of document.querySelectorAll("[data-view]")) {
    button.addEventListener("click", () => perform(async () => { await flush(); show(button.dataset.view); }));
}
for (const rating of document.querySelectorAll("[name=rating]")) {
    rating.addEventListener("change", () => {
        markDraft();
        if (["FAIL", "NEEDS IMPROVEMENT"].includes(rating.value)) get("feedback").focus();
    });
}
get("feedback").addEventListener("input", markDraft);
get("task-select").addEventListener("change", event => perform(() => move(event.target.value)));
click("back", () => move(state.tasks[state.tasks.findIndex(item => item.id === current) - 1].id));
click("next", async () => {
    const next = state.tasks[state.tasks.findIndex(item => item.id === current) + 1];
    if (next) await move(next.id);
    else { await flush(); show("results"); }
});
click("pause-task", async () => {
    await flush();
    await request("/api/pause", {});
    show("results");
    get("export-status").textContent = "Progress saved. Reopen Assisted to continue.";
});
click("task-retest", async () => {
    await flush();
    await request("/api/retest", {task: current});
    await refresh();
    showTask(true);
});
click("run-checks", async () => { await request("/api/run", {}); await refresh(); });
click("pause-checks", async () => { await request("/api/pause", {}); await refresh(); });
click("prepare-rehearsal", async () => {
    get("prepare-rehearsal").disabled = true;
    await request("/api/rehearsal", {});
    await refresh();
});
click("copy-fixture", () => navigator.clipboard.writeText(state.fixture_path));
click("download-fixture", () => download("/api/fixture", "fictional-collection-backup.zip"));

async function upload(screenshots) {
    await flush();
    const task = current;
    for (const file of screenshots) await request("/api/attach?task=" + task, file, {raw: true});
    await refresh();
    showTask();
}
get("files").addEventListener("change", event => perform(async () => {
    await upload(event.target.files);
    event.target.value = "";
}));
document.addEventListener("paste", event => {
    if (view !== "assisted") return;
    const images = Array.from(event.clipboardData?.files || []).filter(file => file.type.startsWith("image/"));
    if (!images.length) return;
    event.preventDefault();
    perform(() => upload(images));
});
const zone = get("attachments");
zone.addEventListener("dragover", event => { event.preventDefault(); zone.dataset.drag = ""; });
zone.addEventListener("dragleave", () => delete zone.dataset.drag);
zone.addEventListener("drop", event => {
    event.preventDefault();
    delete zone.dataset.drag;
    perform(() => upload(event.dataTransfer.files));
});
click("capture", async () => {
    await flush();
    get("save-state").textContent = "Capturing the prepared page…";
    try {
        await request("/api/capture?task=" + current, {}, {raw: false});
        await refresh();
        showTask();
    } finally {
        get("save-state").textContent = "";
    }
});
click("export", async () => {
    await flush();
    get("export-status").textContent = "Preparing the report…";
    try {
        await download("/api/export", "kb-forge-acceptance.zip");
        get("export-status").textContent = "Report ZIP downloaded.";
    } catch (problem) {
        get("export-status").textContent = "";
        throw problem;
    }
});
document.addEventListener("keydown", event => {
    if (view !== "assisted" || !event.altKey || event.ctrlKey || event.metaKey ||
        event.target.closest("input, textarea, select, [contenteditable]")) return;
    const action = {"ArrowLeft": "back", "ArrowRight": "next"}[event.key];
    if (!action || get(action).disabled) return;
    event.preventDefault();
    get(action).click();
});
window.addEventListener("pagehide", () => flush(true).catch(() => {}));

if (!token) error("Open the session URL printed by the acceptance runner.");
else perform(async () => {
    await refresh();
    const resume = state.mode !== "auto" && state.assisted_cursor && state.workspace;
    show(resume ? "assisted" : "automated", Boolean(resume));
    await flush();
    setInterval(() => perform(refresh), 1500);
});
