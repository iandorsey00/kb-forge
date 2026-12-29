"use strict";
const form = document.querySelector("form");
const language = document.querySelector("select");
const log = document.querySelector("main");
const statusLine = document.querySelector('[role="status"]');
const questions = [];
let pending;

function add(parent, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
}

function clearChat() {
    pending?.abort();
    pending = null;
    questions.length = 0;
    log.replaceChildren();
    form.reset();
    statusLine.textContent = "";
    form.querySelectorAll("button").forEach(button => button.disabled = false);
}

document.querySelector("#clear").onclick = language.onchange = clearChat;
window.addEventListener("pagehide", clearChat);
form.onsubmit = async event => {
    event.preventDefault();
    const question = form.question.value.trim();
    if (!question || pending) return;
    const request = pending = new AbortController();
    const data = new URLSearchParams(new FormData(form));
    data.set("language", language.value);
    data.set("mode", event.submitter?.value || "chat");
    data.set("history", JSON.stringify(questions.slice(-4)));
    form.querySelectorAll("button").forEach(button => button.disabled = true);
    statusLine.textContent = "Searching local documentation… First indexing may take several minutes.";
    try {
        const response = await fetch("/chat", {method: "POST", body: data,
            headers: {"X-KB-Chat": "1"}, signal: request.signal, cache: "no-store"});
        if (!response.ok) throw Error();
        const result = await response.json();
        if (pending !== request) return;
        const turn = add(log, "section", "");
        add(turn, "h2", question);
        if (result.answer) add(turn, "p", result.answer);
        for (const warning of result.warnings) add(turn, "p", warning);
        result.sources.forEach((source, i) => {
            const detail = add(turn, "details", "");
            const label = add(detail, "summary", "[" + (i+1) + "] ");
            add(label, "strong", source.status + " · ");
            label.append(source.title + " · " + source.heading);
            add(detail, "p", source.excerpt);
            const link = add(detail, "a", source.id + " · " + source.language + " · revision " + source.revision);
            const url = new URL(source.url, location.origin);
            if (url.origin === location.origin) link.href = url;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
        });
        questions.push(question);
        form.question.value = "";
        statusLine.textContent = "";
        turn.scrollIntoView();
        form.question.focus({preventScroll: true});
    } catch {
        if (!request.signal.aborted) statusLine.textContent = "Chat unavailable. Retry or browse KB Forge.";
    } finally {
        if (pending === request) {
            pending = null;
            form.querySelectorAll("button").forEach(button => button.disabled = false);
        }
    }
};
