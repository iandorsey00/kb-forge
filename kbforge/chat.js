"use strict";
const $ = selector => document.querySelector(selector);
const form = $("form"), field = $("textarea"), language = $("select");
const log = $("#conversation"), main = $("main"), scope = $("#scope").textContent;
const progress = $(".progress"), statusLine = $(".progress strong");
const questions = [];
let pending, sequence = 0, toastTimer, previousMode = "chat", prepared = false;

const english = {
    intro: "Ask a question for a cited answer, or find passages to read in the original documentation.",
    trouble: "What should I check if…", needs: "What do I need to…",
    hint: "Ctrl / ⌘ + Enter to ask · Check the sources before acting.",
    placeholder: "Ask a question or follow up…",
    search:"Searching documentation", select:"Finding relevant articles", read:"Reading the selected documentation",
    write:"Preparing the answer", verify:"Checking citations",
    initial: "The first request may take several minutes while documents and PDFs are indexed.",
    normal: "Changed documents may need indexing.",
    stopped: "Stopped waiting. Local processing may still finish.",
    failed: "Chat unavailable. Retry or browse the documentation.",
    incomplete: "documents have incomplete search coverage.",
};
const chinese = {
    Chat:"对话", "+ New chat":"+ 新对话", "Local processing · This tab only":"本地处理 · 仅限此标签页",
    "Internal review · Includes unapproved drafts":"内部审核 · 含未批准的草稿",
    "Internal review · Published editions only":"内部审核 · 仅已发布版本",
    "Published documentation":"已发布文档", "Ask the documentation":"向知识库提问",
    intro:"提出问题并查看附有引用的答案，或查找原始文档中的相关段落。",
    "Troubleshoot a problem":"排查问题", "Check requirements":"查看要求",
    trouble:"如果出现以下情况，应该检查什么…", needs:"我需要满足哪些条件才能…",
    hint:"按 Ctrl / ⌘ + Enter 提问 · 操作前请核对来源。",
    placeholder:"提问或继续追问…", Question:"问题", Language:"语言", Ask:"提问", "Find passages":"查找段落",
    "Waiting for a local answer":"正在等待本地回答", "Searching documentation":"正在搜索文档",
    search:"正在搜索文档", select:"正在查找相关文章", read:"正在阅读所选文档",
    write:"正在准备回答", verify:"正在检查引用",
    initial:"首次请求可能需要几分钟来索引文档和 PDF。", normal:"已更改的文档可能需要重新索引。",
    Cancel:"取消", Retry:"重试", stopped:"已停止等待。本地处理可能仍在进行。", failed:"对话不可用。请重试或浏览文档。",
    "Matching passages":"匹配段落", Answer:"回答", "Copy answer":"复制回答", "Copy with citations":"连同引用复制",
    "Copied":"已复制", "Copy unavailable":"无法复制", "Sources":"来源", "Unapproved draft":"未批准的草稿",
    Published:"已发布", Revision:"修订版", "Back to claim":"返回引用", "Performance":"性能详情",
    incomplete:"份文档的搜索覆盖不完整。", "Open source":"查看来源", "Source":"来源",
};
const t = key => (language.value.startsWith("zh") && chinese[key]) || english[key] || key;
function localize() {
    document.documentElement.lang = language.value;
    document.querySelectorAll("[data-label]").forEach(el => el.textContent = t(el.dataset.label));
    $("#scope").textContent = t(scope);
    field.placeholder = t("placeholder");
    field.setAttribute("aria-label", t("Question"));
    language.setAttribute("aria-label", t("Language"));
}
function add(parent, tag, text, name) {
    const node = document.createElement(tag);
    if (text != null) node.textContent = text;
    if (name) node.className = name;
    parent.append(node);
    return node;
}
function action(parent, label, handler) {
    const button = add(parent, "button", t(label));
    button.type = "button";
    button.onclick = handler;
    return button;
}
function toast(text) {
    clearTimeout(toastTimer);
    $("#feedback").textContent = text;
    toastTimer = setTimeout(() => $("#feedback").textContent = "", 2400);
}
async function copy(text) {
    try {
        await navigator.clipboard.writeText(text);
        toast(t("Copied"));
    } catch {
        // HTTP on a private reader can lack the secure Clipboard API.
        const area = add(document.body, "textarea");
        area.value = text;
        area.style.position = "fixed";
        area.select();
        try { toast(t(document.execCommand("copy") ? "Copied" : "Copy unavailable")); }
        catch { toast(t("Copy unavailable")); }
        area.remove();
    }
}
function sourceURL(raw) {
    try {
        const url = new URL(raw, location.origin);
        if (url.origin === location.origin && !url.username && !url.password &&
            ["http:", "https:"].includes(url.protocol)) return url.href;
    } catch { /* An invalid URL never prevents inspecting its text. */ }
}
function references(parent, sources) {
    const details = new Map();
    const box = add(parent, "div", null, "sources");
    box.hidden = !sources.length;
    if (sources.length) add(box, "small", t("Sources"));
    return sources.map((s, i) => {
        const key = JSON.stringify([s.id, s.language, s.revision, s.status, s.url, s.excerpt]);
        if (details.has(key)) return details.get(key);
        const item = add(box, "details");
        details.set(key, item);
        item.id = "source-" + sequence + "-" + i;
        const label = add(item, "summary", "[" + (i+1) + "] " + s.title + " ");
        const draft = s.status === "draft";
        add(label, "span", t(draft ? "Unapproved draft" : "Published"), draft ? "badge caution" : "badge");
        add(item, "small", [s.id, s.heading, s.language, t("Revision") + " " + s.revision].filter(Boolean).join(" · "));
        add(item, "blockquote", s.excerpt);
        const link = sourceURL(s.url);
        if (link) {
            const a = add(item, "a", t("Open source"));
            a.href = link;
            a.target = "_blank";
            a.rel = "noopener noreferrer";
        }
        const back = action(item, "Back to claim", () => item.claim?.focus());
        back.hidden = true;
        return item;
    });
}
function answer(parent, text, refs) {
    let list;
    for (const line of text.split("\n").filter(Boolean)) {
        const step = line.match(/^(\d+)\. (.+)/);
        if (!step) list = null;
        else if (!list || step[1] === "1") list = add(parent, "ol");
        const body = add(list || parent, step ? "li" : "p");
        if (!line.includes("[") && !/[.。?？]$/.test(line)) body.className = "model";
        if (/^(warning|caution|警告|注意)/i.test(line)) body.className = "notice";
        if (/(?:\(unapproved draft\)|（未批准的草稿）)$/.test(line)) body.className = "badge caution";
        for (const token of (step ? step[2] : line).split(/(\[\d+\])/)) {
            const ref = /^\[\d+\]$/.test(token) && refs[Number(token.slice(1,-1))-1];
            if (!ref) { body.append(token); continue; }
            const link = add(body, "a", token, "ref");
            link.href = "#" + ref.id;
            link.setAttribute("aria-label", t("Source") + " " + token);
            link.setAttribute("aria-controls", ref.id);
            link.onclick = event => {
                event.preventDefault();
                ref.open = true;
                ref.claim = link;
                ref.querySelector("button").hidden = false;
                ref.querySelector("summary").focus();
                ref.scrollIntoView({block:"nearest"});
            };
        }
    }
}
function warnings(parent, messages) {
    const coverage = new Set(), ids = new Set();
    for (const message of messages) {
        if (/PDF coverage|PDF extraction failed|PDF unavailable|OCR unavailable|could not be rendered/.test(message)) {
            coverage.add(message);
            ids.add(message.split(" ")[0]);
        } else add(parent, "p", message, "notice");
    }
    if (coverage.size) {
        const panel = add(parent, "details", null, "coverage");
        add(panel, "summary", ids.size + " " + (ids.size === 1 && t("incomplete") === english.incomplete ?
            "document has incomplete search coverage." : t("incomplete")));
        const list = add(panel, "ul");
        coverage.forEach(message => add(list, "li", message));
    }
}
function render(turn, result, mode) {
    const article = add(turn, "article");
    add(article, "h3", t(mode === "search" ? "Matching passages" : "Answer"));
    const content = add(article, "div", null, "answer");
    const refs = references(article, result.sources);
    answer(content, result.answer, refs);
    warnings(article, result.warnings);
    if (form.elements._token.value && result.retrieval?.path) {
        const detail = add(article, "details", null, "metrics");
        add(detail, "summary", t("Performance"));
        add(detail, "pre", JSON.stringify(result.retrieval, null, 2));
    }
    if (result.answer) {
        const actions = add(turn, "div", null, "actions");
        action(actions, "Copy answer", () => copy(result.answer.replace(/ \[\d+\]/g, "")));
        if (refs.length) action(actions, "Copy with citations", () => copy([result.answer, ...result.sources.map(
            (s,i) => ["["+(i+1)+"]",s.title,s.id,s.heading,s.status,s.language,t("Revision")+" "+s.revision,
                      sourceURL(s.url)].filter(Boolean).join(" · "))].join("\n")));
    }
}
function finish(message) {
    if (!pending) return;
    clearInterval(pending.timer);
    clearTimeout(pending.poll);
    pending = null;
    field.readOnly = false;
    form.querySelectorAll("button").forEach(b => b.disabled = false);
    form.removeAttribute("aria-busy");
    progress.hidden = !message;
    $("#cancel").hidden = true;
    $("#retry").hidden = !message;
    statusLine.className = "";
    statusLine.textContent = message || "";
    $("#elapsed").textContent = $("#note").textContent = "";
}
function cancel() {
    if (!pending) return;
    pending.controller.abort();
    pending.turn.remove();
    $("#intro").hidden = !!log.childElementCount;
    finish(t("stopped"));
}
function clearChat() {
    cancel();
    progress.hidden = true;
    questions.length = 0;
    prepared = false;
    log.replaceChildren();
    field.value = "";
    $("#intro").hidden = false;
    main.scrollTop = 0;
    localize();
}
$("#clear").onclick = language.onchange = clearChat;
$("#cancel").onclick = cancel;
$("#retry").onclick = () => form.requestSubmit(form.querySelector('[value="'+previousMode+'"]'));
window.addEventListener("pagehide", clearChat);
field.onkeydown = event => {
    if ((event.ctrlKey || event.metaKey) && event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        form.requestSubmit(form.querySelector('[value="chat"]'));
    }
};
document.querySelectorAll("[data-prompt]").forEach(b => b.onclick = () => {
    field.value = t(b.dataset.prompt).replace("…", " ");
    field.focus();
});
form.onsubmit = async event => {
    event.preventDefault();
    const question = field.value.trim();
    if (!question || pending) return;
    previousMode = event.submitter?.value || "chat";
    const data = new URLSearchParams(new FormData(form));
    data.set("language", language.value);
    data.set("mode", previousMode);
    data.set("history", JSON.stringify(questions.slice(-4)));
    $("#intro").hidden = true;
    const turn = add(log, "section");
    add(turn, "h2", question);
    const request = pending = {controller:new AbortController(), turn};
    sequence++;
    field.readOnly = true;
    form.setAttribute("aria-busy","true");
    form.querySelectorAll("button").forEach(b => b.disabled = true);
    progress.hidden = $("#cancel").hidden = false;
    $("#retry").hidden = true;
    statusLine.className = "busy";
    statusLine.textContent = t(previousMode === "search" ? "Searching documentation" : "Waiting for a local answer");
    $("#note").textContent = t(prepared ? "normal" : "initial");
    const start = performance.now();
    const tick = () => $("#elapsed").textContent = Math.floor((performance.now()-start)/1000) + " s";
    tick();
    request.timer = setInterval(tick, 1000);
    if (form.dataset.progress === "1" && previousMode === "chat") {
        const ticket = Array.from(crypto.getRandomValues(new Uint8Array(16)),
                                 b => b.toString(16).padStart(2,"0")).join("");
        data.set("ticket",ticket);
        const poll = async () => {
            try {
                const body = new URLSearchParams({_token:data.get("_token"),mode:"progress",ticket});
                const response = await fetch("/chat", {method:"POST", body, headers:{"X-KB-Chat":"1"},
                    signal:request.controller.signal, cache:"no-store"});
                if (!response.ok) return;
                const {stage} = await response.json();
                if (pending !== request) return;
                if (["search","select","read","write","verify"].includes(stage) && request.stage !== stage) {
                    statusLine.textContent = t(stage);
                    request.stage = stage;
                }
                request.poll = setTimeout(poll, 700);
            } catch { /* Keep elapsed time visible if progress is unavailable. */ }
        };
        request.poll = setTimeout(poll, 700);
    }
    main.scrollTop = main.scrollHeight;
    try {
        const response = await fetch("/chat", {method:"POST",body:data,headers:{"X-KB-Chat":"1"},
                                                signal:request.controller.signal,cache:"no-store"});
        if (!response.ok) throw Error();
        const result = await response.json();
        if (pending !== request) return;
        const following = main.scrollHeight - main.clientHeight - main.scrollTop < 24;
        render(turn, result, previousMode);
        prepared = true;
        questions.push(question);
        field.value = "";
        finish();
        if (following) turn.scrollIntoView({block:"start"});
    } catch {
        if (pending !== request) return;
        turn.remove();
        $("#intro").hidden = !!log.childElementCount;
        finish(t("failed"));
    }
};
localize();
