(() => {
    const search = document.querySelector("#reader-search");
    const input = search.querySelector("#reader-query");
    const status = search.querySelector("[role=status]");
    const grouping = search.querySelector("#reader-group");
    const list = document.querySelector("#reader-list");
    const sections = document.querySelector("#reader-groups");
    const updates = document.querySelector(".reader-updates");
    const index = [...list.children].map(item => ({
        item,
        text: item.dataset.search.normalize("NFKC").toLowerCase(),
        groups: JSON.parse(item.dataset.groups),
        copies: [],
    }));
    search.hidden = false;
    search.addEventListener("submit", event => event.preventDefault());

    function filter() {
        const query = input.value.normalize("NFKC").toLowerCase().trim();
        const terms = query ? query.split(/\s+/) : [];
        if (updates) updates.hidden = Boolean(query);
        let matches = 0;
        for (const {item, text, copies} of index) {
            const visible = terms.every(term => text.includes(term));
            item.hidden = !visible;
            for (const copy of copies) copy.hidden = !visible;
            if (visible) matches += 1;
        }
        for (const section of sections.children) {
            section.hidden = !section.querySelector("li:not([hidden])");
        }
        status.textContent = query
            ? (matches ? status.dataset.count.replace("{count}", String(matches)) : status.dataset.empty)
            : "";
    }

    function regroup() {
        sections.replaceChildren();
        for (const entry of index) entry.copies = [];
        const field = grouping.value;
        list.hidden = Boolean(field);
        if (field) {
            const groups = new Map();
            for (const entry of index) {
                const labels = entry.groups[field];
                for (const label of labels.length ? labels : [""]) {
                    const key = label.toLowerCase();
                    if (!groups.has(key)) groups.set(key, {label, entries: []});
                    groups.get(key).entries.push(entry);
                }
            }
            const ordered = [...groups.values()].sort((a, b) =>
                Number(!a.label) - Number(!b.label) ||
                a.label.localeCompare(b.label, undefined, {sensitivity: "base"})
            );
            for (const {label, entries} of ordered) {
                const section = document.createElement("section");
                const heading = document.createElement("h3");
                heading.textContent = label || grouping.dataset.unspecified;
                const items = document.createElement("ul");
                items.className = "reader-list";
                section.append(heading, items);
                for (const entry of entries) {
                    const copy = entry.item.cloneNode(true);
                    const title = copy.querySelector("h3");
                    const subheading = document.createElement("h4");
                    subheading.append(...title.childNodes);
                    title.replaceWith(subheading);
                    items.append(copy);
                    entry.copies.push(copy);
                }
                sections.append(section);
            }
        }
        filter();
    }

    input.addEventListener("input", filter);
    input.addEventListener("search", filter);
    const defaultGroup = grouping.value;
    const storageKey = "kbforge:reader-group:" + location.pathname.replace(/\/index\.html$/, "/");
    function restoreGrouping() {
        const query = new URLSearchParams(location.search);
        let preferred = query.get("group");
        if (!query.has("group")) {
            try {
                preferred = localStorage.getItem(storageKey);
            } catch {
                // Opening a static export with restricted storage still works.
            }
        }
        if (preferred === "none") preferred = "";
        grouping.value = [...grouping.options].some(option => option.value === preferred) ? preferred : defaultGroup;
        regroup();
    }

    grouping.addEventListener("change", () => {
        try {
            localStorage.setItem(storageKey, grouping.value || "none");
        } catch {
            // Storage is optional.
        }
        regroup();
    });
    window.addEventListener("pageshow", event => {
        if (event.persisted) restoreGrouping();
    });
    restoreGrouping();
})();
