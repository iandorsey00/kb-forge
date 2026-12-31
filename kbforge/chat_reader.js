// This workspace-only panel shares the open article. It never submits to ordinary Chat.
(() => {
    "use strict";
    const trigger = document.querySelector("#ask-article");
    const panel = document.querySelector("#article-reader");
    const original = document.querySelector("main > article.publication");
    const form = panel.querySelector("form");
    const edition = panel.dataset;
    const t = (en, zh) => panel.lang.startsWith("zh") ? zh : en;
    const status = value => value === "draft" ? t("Unapproved draft", "未批准的草稿") : t("Published", "已发布");
    const revision = value => t("Revision ", "修订版 ") + value;

    function add(parent, tag, text, className) {
        const el = document.createElement(tag);
        if (text) el.textContent = text;
        if (className) el.className = className;
        parent.append(el);
        return el;
    }
    function action(parent, label, fn) {
        const button = add(parent, "button", label, "secondary");
        button.type = "button";
        button.onclick = fn;
        return button;
    }
    function reveal(node) {
        node.tabIndex = -1;
        node.focus({preventScroll:true});
        node.scrollIntoView({block:"start"});
    }
    // Time to first visible native article, independently of the review service.
    function whenVisible(node, callback) {
        const observer = new IntersectionObserver(entries => {
            const visible = entries.find(e => e.isIntersecting);
            if (visible) {
                observer.disconnect();
                callback(Math.round(visible.time));
            }
        });
        observer.observe(node);
        return observer;
    }
    const header = add(panel, "header");
    panel.prepend(header);
    const ribbon = add(header, "div", null, "reader-row");
    add(ribbon, "strong", trigger.textContent);
    add(ribbon, "strong", status(edition.status), "reader-badge " + edition.status);
    add(header, "h2", original.querySelector("header h1").textContent);
    add(header, "small", [edition.id, panel.lang, revision(edition.revision), edition.products].filter(Boolean).join(" · "));
    const links = add(header, "div", null, "reader-row");
    action(links, t("Read original", "查看原文"), () => reveal(original));
    add(links, "a", t("Change article", "更换文章")).href = "/catalog";
    add(links, "a", t("Open Chat", "知识库对话")).href = "/chat";
    const clear = action(links, t("Clear", "清除"), () => {
        reset();
        panel.hidden = true;
        trigger.setAttribute("aria-expanded", "false");
        trigger.focus();
    });
    clear.id = "reader-clear";

    const log = add(panel, "div", null, "reader-log");
    log.setAttribute("role", "log");
    log.setAttribute("aria-label", t("Conversation", "对话"));
    log.tabIndex = 0;
    const more = action(panel, t("More below ↓", "继续查看 ↓"), () => {
        log.scrollBy(0, Math.max(1, log.clientHeight - 30));
        log.focus({preventScroll:true});
    });
    more.className = "reader-more secondary";
    more.hidden = true;
    function updateScroll() {
        more.hidden = log.scrollTop + log.clientHeight >= log.scrollHeight - 2;
    }
    const resize = new ResizeObserver(updateScroll);
    resize.observe(log);
    log.addEventListener("scroll", updateScroll);
    log.addEventListener("toggle", updateScroll, true);
    panel.append(form);
    const section = add(form, "select");
    section.setAttribute("aria-label", t("Section", "章节"));
    section.add(new Option(t("Whole article", "全文"), ""));
    const headings = new Map();
    for (const h of original.querySelectorAll(":is(h1,h2,h3,h4,h5,h6)[id]")) {
        const name = h.textContent.trim();
        if (!name || name.length > 256) continue;
        if (headings.has(name)) {
            // A heading by itself cannot distinguish two sections with this name.
            const item = headings.get(name);
            item.disabled = true;
            item.textContent = name + t(" (repeated)", "（重复）");
            continue;
        }
        const option = new Option(t("Section · ", "章节 · ") + name, name);
        headings.set(name, option);
        section.add(option);
    }
    section.hidden = !headings.size;
    const field = add(form, "textarea");
    field.placeholder = t("Ask a question or follow up…", "提问或继续追问…");
    field.setAttribute("aria-label", t("Question", "问题"));
    field.required = true;
    field.maxLength = 1000;
    field.rows = 2;
    const actions = add(form, "div", null, "reader-row");
    const ask = add(actions, "button", t("Ask", "提问"));
    ask.type = "submit";
    const cancel = action(actions, t("Cancel", "取消"), () => stop(t("Canceled", "已取消")));
    const retry = action(actions, t("Retry", "重试"), () => form.requestSubmit(ask));
    cancel.id = "reader-cancel";
    retry.id = "reader-retry";
    cancel.hidden = retry.hidden = true;
    const feedback = add(actions, "span", "Ctrl / ⌘ + Enter");
    feedback.setAttribute("role", "status");
    const elapsed = add(actions, "small");
    const timing = add(panel, "small");
    whenVisible(original, ms => timing.textContent = t("Original visible · ", "原文可见 · ") + ms + " ms");

    // Application references and literal brackets in documentary text never share a parser.
    function sourceURL(source) {
        const url = new URL(source.url, location.origin);
        if (url.origin !== location.origin || url.username || url.password ||
            !["/article", "/pdf"].includes(url.pathname) || url.searchParams.get("id") !== source.id ||
            url.searchParams.get("language") !== source.language) throw Error();
        return url;
    }
    function render(result, question, start) {
        const turn = document.createElement("section");
        add(turn, "h3", question);
        if (result.notice) add(turn, "p", result.notice,
            result.classification === "safety_stop" ? "notice check-danger" : "notice");
        const plain = [], cited = [], notes = new Map();
        const generated = result.claims.some(c => c.kind === "generated");
        let previous, previousHeading, previousSource;
        for (const claim of result.claims) {
            const source = result.sources[claim.source - 1];
            if (!Number.isInteger(claim.source) || !source || !["generated", "quotation"].includes(claim.kind) ||
                !["draft", "published"].includes(source.status) || source.language !== panel.lang ||
                (result.classification !== "safety_stop" && !sameEdition(source))) throw Error();
            const url = sourceURL(source);
            if (!sameEdition(source) && source.id !== previousSource) {
                const safety = [source.title, status(source.status), revision(source.revision)].join(" · ");
                add(turn, "strong", safety, "reader-kind");
                plain.push(safety);
                cited.push(safety);
            }
            previousSource = source.id;
            if (generated && previous !== claim.kind) {
                previous = claim.kind;
                const label = claim.kind === "generated" ? t("Generated explanation", "生成的解释") :
                    t("From the article", "文章原文");
                add(turn, "strong", label, "reader-kind");
                plain.push(label);
                cited.push(label);
            }
            if (source.heading && previousHeading !== source.heading) {
                add(turn, "h4", source.heading);
                plain.push(source.heading);
                cited.push(source.heading);
            }
            previousHeading = source.heading;
            const text = (claim.prefix || "") + claim.text;
            const pair = add(turn, "div", null, "reader-claim");
            add(pair, "p", text, claim.kind);
            const key = t("Source ", "来源 ") + claim.source;
            const label = [key, source.title, source.id, source.heading, source.language,
                revision(source.revision), status(source.status)].filter(Boolean).join(" · ");
            const details = add(pair, "details");
            add(details, "summary", key);
            add(details, "small", label);
            add(details, "blockquote", source.excerpt);
            const link = add(details, "a", t("Open source", "查看来源"));
            link.href = url.href;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            if (url.pathname === "/article" && sameEdition(source)) {
                // Jump within the original rendered edition, even if it has since been edited on disk.
                link.onclick = event => {
                    event.preventDefault();
                    const id = decodeURIComponent(url.hash.slice(1));
                    reveal((id && original.querySelector("#" + CSS.escape(id))) || original);
                };
            }
            plain.push(text);
            cited.push(text + " (" + key + ")");
            notes.set(key, label + " · " + url.href);
        }
        if (!result.notice && !plain.length) throw Error();
        if (plain.length) {
            const controls = add(turn, "div", null, "reader-row");
            async function copy(lines) {
                try {
                    await navigator.clipboard.writeText([result.notice, ...lines].filter(Boolean).join("\n"));
                    feedback.textContent = t("Copied", "已复制");
                } catch {
                    feedback.textContent = t("Copy unavailable", "无法复制");
                }
            }
            action(controls, t("Copy answer", "复制回答"), () => copy(plain));
            action(controls, t("Copy with citations", "连同引用复制"), () => copy([...cited, ...notes.values()]));
        }
        const latency = add(turn, "small");
        log.append(turn);
        observers.push(whenVisible(turn.querySelector(".reader-claim") || turn.querySelector(".notice"), ms => {
            latency.textContent = t("Answer visible · ", "回答可见 · ") + Math.round(ms - start) + " ms";
        }));
        turn.scrollIntoView({block:"nearest"});
        log.scrollTop = turn.offsetTop - log.offsetTop;
        updateScroll();
    }

    const questions = [], observers = [];
    let pending, hazard;
    function sameEdition(source) {
        return source.id === edition.id && source.language === panel.lang &&
            String(source.revision) === edition.revision && source.status === edition.status;
    }
    function stop(message = "") {
        if (pending) {
            pending.abort();
            clearInterval(pending.timer);
            pending = null;
        }
        ask.disabled = field.readOnly = false;
        form.removeAttribute("aria-busy");
        cancel.hidden = true;
        retry.hidden = !message;
        elapsed.textContent = "";
        feedback.textContent = message;
    }
    function reset(keepHazard = false) {
        if (keepHazard !== true) hazard = undefined;
        stop();
        observers.splice(0).forEach(o => o.disconnect());
        questions.length = 0;
        field.value = "";
        section.value = "";
        log.replaceChildren();
        more.hidden = true;
    }
    function invalidate() {
        reset();
        delete form.dataset.locator;
        trigger.hidden = form.hidden = true;
        add(panel, "p", t("Source or access changed. Reopen the article.", "来源或权限已更改。请重新打开文章。"), "notice")
            .setAttribute("role", "alert");
    }
    trigger.hidden = false;
    trigger.onclick = () => {
        panel.hidden = false;
        trigger.setAttribute("aria-expanded", "true");
        field.focus({preventScroll:true});
        panel.scrollIntoView({block:"nearest"});
    };
    section.onchange = () => {
        const chosen = section.value;
        const draft = field.value;
        reset(true);
        section.value = chosen;
        field.value = draft;
        field.focus();
    };
    field.onkeydown = e => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter" && !e.isComposing) {
            e.preventDefault();
            form.requestSubmit(ask);
        }
    };
    window.addEventListener("pagehide", reset);
    window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
    form.onsubmit = async e => {
        e.preventDefault();
        const question = field.value.trim();
        if (!question || pending || panel.hidden || !form.dataset.locator) return;
        const data = new URLSearchParams(new FormData(form));
        data.set("locator", form.dataset.locator);
        data.set("version", "1");
        data.set("mode", "assist");
        data.set("question", question);
        // Keep an unresolved emergency in the bounded context, even when
        // several subsequent questions or a section change would evict it.
        const history = questions.slice(-4);
        if (hazard && !history.includes(hazard)) {
            if (history.length === 4) history.shift();
            history.unshift(hazard);
        }
        data.set("history", JSON.stringify(history));
        data.set("section", section.value);
        const request = pending = new AbortController();
        form.setAttribute("aria-busy", "true");
        ask.disabled = field.readOnly = true;
        cancel.hidden = false;
        retry.hidden = true;
        feedback.textContent = t("Reading article…", "正在阅读文章…");
        const start = performance.now();
        const tick = () => elapsed.textContent = Math.floor((performance.now() - start) / 1000) + " s";
        tick();
        request.timer = setInterval(tick, 1000);
        try {
            const response = await fetch("/chat/reader", {method:"POST", body:data, headers:{"X-KB-Chat":"1"},
                signal:request.signal, cache:"no-store", redirect:"error"});
            if (pending !== request) return;
            if ([400, 403, 404, 409].includes(response.status)) return invalidate();
            if (!response.ok) throw Error();
            const result = await response.json();
            if (pending !== request) return;
            if (result.version !== 1 || !result.edition || !sameEdition(result.edition)) return invalidate();
            render(result, question, start);
            if (["provider_failure", "invalid_generation"].includes(result.classification)) {
                return stop(t("No verified reply", "无法验证回答"));
            }
            if (result.classification === "safety_stop") {
                hazard ||= question;
            } else {
                hazard = undefined;
            }
            questions.push(question);
            field.value = "";
            stop();
        } catch {
            if (pending === request) stop(t("Unavailable. Check the original.", "服务不可用，请查看原文。"));
        }
    };
})();
