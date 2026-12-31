(() => {
  "use strict";
  const byId = id => document.getElementById(id);
  const root = byId("knowledge-search");
  const view = byId("search-results-view");
  const reader = byId("search-reader");
  const article = byId("search-document");
  const form = byId("search-form");
  const status = byId("search-status");
  const retry = byId("search-retry");
  const cancel = byId("search-cancel");
  const list = byId("search-results");
  const readStatus = byId("search-reader-status");
  const zh = {
    title:"智能搜索", query:"搜索文档", submit:"搜索", placeholder:"型号、故障现象、错误代码或问题",
    cancel:"取消", language:"语言", allLanguages:"所有语言", status:"状态", allStatuses:"全部状态",
    published:"已发布", draft:"未经批准的草稿", product:"产品", category:"分类或类型", lexical:"仅关键词",
    retry:"重试", previous:"上一个", next:"下一个", back:"返回搜索结果", clear:"清除高亮",
    original:"完整文章", originalPdf:"原始 PDF", empty:"输入型号、错误代码或问题，查找原始文档。",
    loading:"正在搜索…", stopped:"搜索已取消。", failed:"无法完成请求。请重试，或重新加载此页面。",
    noResults:"未找到匹配的文档。请尝试更简短的词语或减少筛选条件。",
    preparing:"正在索引", markdown:"篇文章", pdf:"个 PDF", missing:"部分内容无法提取。请核对原文。",
    fallback:"语义搜索暂不可用，正在显示关键词结果。", partialMode:"部分内容仅支持关键词搜索。",
    semanticBusy:"语义搜索正在处理其他请求。", matches:"个匹配版本", match:"个匹配版本", item:"列表项", table:"原始表格", revision:"修订版", open:"打开文章",
    more:"其他匹配位置", page:"第 {n} 页", ocr:"OCR 文本可能不准确", extracted:"PDF 提取文本",
    partial:"提取不完整", columns:"列标题", omitted:"请打开原文查看完整段落。", titleHit:"标题匹配", identifier:"编号匹配",
    phrase:"短语匹配", passage:"正文匹配", heading:"标题匹配", related:"相关内容", productHit:"产品匹配",
    listed:"文档元数据列出该产品；请核对具体适用条件。", exclusion:"文档包含排除说明。请核对原文。",
    alias:"文档提及匹配的别名；请核对适用范围。", mentioned:"提及型号；适用范围未确认。",
    unknown:"", changed:"文档或访问权限已更改。请重新搜索。", location:"无法恢复确切位置。请查看原文。",
    semantic:"相关内容已标记。", refresh:"刷新结果", keyboard:"使用 Alt + ↑ / ↓ 切换匹配位置。"
  };
  const en = {
    placeholder:"Model, symptom, error code or question",
    empty:"Enter a model, error code or question to find the original documentation.",
    loading:"Searching…", stopped:"Search cancelled.", failed:"The request could not be completed. Retry or reload this page.",
    noResults:"No matching documentation. Try a shorter term or fewer filters.", preparing:"Indexing",
    markdown:"articles", pdf:"PDFs", missing:"Some content could not be fully extracted. Check the original.",
    fallback:"Semantic search is unavailable. Showing keyword results.", partialMode:"Some content is searchable by keyword only.",
    semanticBusy:"Semantic search is busy.", matches:"matching editions", match:"matching edition", item:"List item", table:"Original table", revision:"Revision", open:"Open article",
    more:"More matching locations", page:"Page {n}", ocr:"Approximate OCR text", extracted:"Extracted PDF text",
    partial:"Partial extraction", columns:"Column headings", omitted:"Open the source to read the complete passage.", titleHit:"Matched title",
    identifier:"Matched identifier", phrase:"Matched phrase", passage:"Matched passage", heading:"Matched heading",
    related:"Related content", productHit:"Matched product", listed:"Product listed in metadata. Verify the documented scope.",
    exclusion:"The document contains an exclusion. Check the original wording.",
    alias:"A documented alias matched. Verify its scope.", mentioned:"Model mentioned. Applicability is unconfirmed.",
    unknown:"", changed:"This edition or your access has changed. Search again.",
    location:"Exact location could not be restored. The original article is shown.",
    semantic:"Related content is marked.", refresh:"Refresh results", keyboard:"Use Alt + ↑ / ↓ to move between matches."
  };
  for (const node of root.querySelectorAll("[data-label]")) en[node.dataset.label] = node.textContent;
  let locale = "en";
  const t = key => (locale === "zh-CN" ? zh : en)[key] || "";
  let controller, timer, data, activeFields, page = 1, focusFrom, returnY;
  let hits = [], selected = 0, clear = false, message = "", loading = false;

  function renderLocale() {
    root.lang = locale;
    for (const node of root.querySelectorAll("[data-label]")) node.textContent = t(node.dataset.label);
    byId("search-query").placeholder = t("placeholder");
    byId("search-locale").textContent = locale === "en" ? "简体中文" : "English";
    byId("search-locale").lang = locale === "en" ? "zh-CN" : "en";
    const draft = form.querySelector('option[value="draft"]');
    draft.hidden = root.dataset.scope !== "review";
    if (data) renderResults();
    else status.textContent = t(message || "empty");
    if (!reader.hidden) position(false);
  }
  byId("search-locale").onclick = () => {
    locale = locale === "en" ? "zh-CN" : "en";
    renderLocale();
  };

  function element(tag, text, className) {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    if (className) node.className = className;
    return node;
  }
  function action(text, callback) {
    const button = element("button", text, "secondary");
    button.type = "button";
    button.onclick = callback;
    return button;
  }
  function link(text, url) {
    const a = element("a", text);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    return a;
  }
  function literalRanges(text, literals) {
    const spans = [];
    for (const term of literals) {
      if (!term) continue;
      let at = text.indexOf(term);
      while (at !== -1) {
        spans.push([at, at + term.length]);
        at = text.indexOf(term, at + term.length);
      }
    }
    const merged = [];
    for (const range of spans.sort((a, b) => a[0] - b[0] || a[1] - b[1])) {
      const previous = merged.at(-1);
      if (previous && range[0] <= previous[1]) previous[1] = Math.max(previous[1], range[1]);
      else merged.push(range);
    }
    return merged;
  }
  function excerpt(hit) {
    const p = element("p", null, "search-excerpt");
    if (hit.omitted) {
      p.textContent = t("omitted");
      return p;
    }
    let end = 0;
    for (const [start, stop] of literalRanges(hit.excerpt, hit.matches)) {
      p.append(hit.excerpt.slice(end, start), element("mark", hit.excerpt.slice(start, stop)));
      end = stop;
    }
    p.append(hit.excerpt.slice(end));
    return p;
  }
  function describeHit(result, hit) {
    const details = element("div", null, "search-hit");
    const signal = t({title:"titleHit", product:"productHit"}[hit.signal] || hit.signal);
    const heading = hit.page ? t("page").replace("{n}", hit.page) : hit.heading;
    const item = hit.number === null ? "" : t("item") + " " + hit.number;
    details.append(element("p", [heading, item, signal].filter(Boolean).join(" · "), "search-location"));
    if (hit.page) details.append(element("small", [t(hit.ocr ? "ocr" : "extracted"),
                                                    hit.partial && t("partial")].filter(Boolean).join(" · ")));
    if (hit.columns) details.append(element("small", t("columns") + " · " + hit.columns));
    details.append(excerpt(hit));
    if (hit.pdf) details.append(link(t("originalPdf") + " · " + heading, hit.pdf));
    else details.append(action(t("open"), event => open(result, hit, event.currentTarget)));
    return details;
  }
  function renderResults() {
    if (!data) return;
    const fragment = document.createDocumentFragment();
    for (const result of data.results) {
      const card = element("section", null, "search-result");
      card.lang = result.language;
      const header = element("header");
      header.append(element("h2", result.title),
        element("span", t(result.status), "search-edition " + result.status));
      card.append(header, element("p", [result.id, result.language, t("revision") + " " + result.revision,
                                      ...result.products].join(" · "), "search-metadata"));
      if (result.applicability !== "unknown") card.append(element("p", t(result.applicability), "search-qualification"));
      card.append(describeHit(result, result.passages[0]));
      const links = element("div", null, "search-result-links");
      if (result.passages[0].pdf)
        links.append(action(t("open"), event => open(result, null, event.currentTarget)));
      if (result.pdf && !result.passages[0].pdf) links.append(link(t("originalPdf"), result.pdf));
      card.append(links);
      if (result.passages.length > 1) {
        const more = element("details");
        more.append(element("summary", t("more") + " (" + (result.passages.length - 1) + ")"));
        for (const hit of result.passages.slice(1)) more.append(describeHit(result, hit));
        card.append(more);
      }
      fragment.append(card);
    }
    list.replaceChildren(fragment);
    const coverage = data.coverage;
    const pending = coverage.markdown_pending + coverage.pdf_pending;
    const notices = [
      data.results.length ? data.total + " " + t(data.total === 1 ? "match" : "matches") : pending ? "" : t("noResults"),
      pending ? t("preparing") + " · " + coverage.markdown_pending + " " + t("markdown") +
                " · " + coverage.pdf_pending + " " + t("pdf") : "",
      coverage.unavailable || coverage.partial ? t("missing") : "",
      t({fallback:"fallback", "hybrid-partial":"partialMode", busy:"semanticBusy"}[data.mode]),
      loading ? t("loading") : message ? t(message) : ""
    ];
    status.textContent = notices.filter(Boolean).join("  ");
    byId("search-pages").hidden = page === 1 && data.total <= 10;
    byId("search-prev-page").disabled = page <= 1;
    byId("search-next-page").disabled = page * 10 >= data.total;
    byId("search-page").textContent = t("page").replace("{n}", page);
  }
  async function post(url, fields, signal) {
    const response = await fetch(url, {
      method:"POST", headers:{"X-KB-Search":"1"},
      body:new URLSearchParams(fields), signal, cache:"no-store", referrerPolicy:"no-referrer"
    });
    if (!response.ok) throw new Error(response.status === 409 || response.status === 403 ? "changed" : "failed");
    return response.json();
  }
  function abort() {
    window.clearTimeout(timer);
    controller?.abort();
    controller = null;
    cancel.hidden = true;
    loading = false;
  }
  async function run(fields, newSearch = false) {
    abort();
    if (newSearch) {
      list.replaceChildren();
      data = null;
      byId("search-pages").hidden = true;
    }
    const request = controller = new AbortController();
    message = "";
    loading = true;
    cancel.hidden = false;
    retry.hidden = true;
    if (!data) status.textContent = t("loading");
    const start = performance.now();
    const base = {...fields, page};
    delete base.lexical;
    try {
      const keyword = await post("/search", {...base, mode:"lexical"}, request.signal);
      if (request !== controller) return;
      data = keyword;
      loading = false;
      renderResults();
      await new Promise(resolve => requestAnimationFrame(resolve));
      root.dataset.firstResultsMs = Math.round(performance.now() - start);
      if (root.dataset.semantic === "1" && !fields.lexical && keyword.coverage.markdown_pending === 0) {
        const intelligent = await post("/search", {...base, mode:"hybrid"}, request.signal);
        if (request !== controller) return;
        data = intelligent;
        renderResults();
      }
      if (data.coverage.markdown_pending + data.coverage.pdf_pending && !request.signal.aborted) {
        // Keep focused results stable while a technician is interacting with them.
        timer = window.setTimeout(() => {
          if (!reader.hidden || list.contains(document.activeElement) || list.querySelector("details[open]")) {
            retry.textContent = t("refresh");
            retry.hidden = false;
          } else run(fields);
        }, keyword.coverage.markdown_pending ? 450 : 1800);
      }
    } catch (error) {
      if (!request.signal.aborted && controller === request) {
        message = error.message === "changed" ? "changed" : "failed";
        retry.textContent = t("retry");
        retry.hidden = false;
      }
    } finally {
      if (controller === request) {
        loading = false;
        cancel.hidden = true;
        if (data && message) status.textContent += " " + t(message);
        else if (!data) status.textContent = t(message || "empty");
      }
    }
  }
  form.onsubmit = event => {
    event.preventDefault();
    activeFields = Object.fromEntries(new FormData(form));
    if (!activeFields.q.trim()) return;
    page = 1;
    run(activeFields, true);
  };
  retry.onclick = () => activeFields && run(activeFields);
  cancel.onclick = () => {
    abort();
    message = "stopped";
    if (data) renderResults();
    else status.textContent = t(message);
    retry.hidden = false;
  };
  byId("search-prev-page").onclick = () => { page--; run(activeFields, true); };
  byId("search-next-page").onclick = () => { page++; run(activeFields, true); };

  async function open(result, selectedHit, origin) {
    abort();
    focusFrom = origin;
    returnY = window.scrollY;
    const request = controller = new AbortController();
    status.textContent = t("loading");
    retry.hidden = true;
    const candidates = result.passages.filter(hit => hit.location);
    if (!selectedHit) candidates.unshift({location:result.article, matches:[]});
    const wanted = selectedHit ? candidates.indexOf(selectedHit) : 0;
    try {
      const rawPdf = result.pdf ? new URL(result.pdf, location.href).searchParams.get("location") : "";
      const started = performance.now();
      const opened = await post("/search/read", {
        _token:form.elements._token.value, locations:JSON.stringify(candidates.map(hit => hit.location)), pdf:rawPdf
      }, request.signal);
      if (request !== controller) return;
      // The response is the same-origin, server-rendered Pandoc article.
      // User queries and excerpts are inserted only as text and Range objects.
      root.dataset.articleResponseMs = Math.round(performance.now() - started);
      const html = new DOMParser().parseFromString(opened.html, "text/html");
      article.replaceChildren(...html.body.children);
      for (const table of article.querySelectorAll("table")) {
        const wrapper = element("div", null, "search-table");
        table.before(wrapper);
        wrapper.append(table);
        if (wrapper.scrollWidth > wrapper.clientWidth) {
          wrapper.tabIndex = 0;
          wrapper.setAttribute("role", "region");
          wrapper.setAttribute("aria-label", t("table"));
        }
      }
      hits = candidates.map((hit, i) => {
        const {position:n, exact} = opened.positions[i];
        return {...hit, exact, node:n === null ? null : n === 0 ? article.querySelector("h1") :
                article.querySelector('[data-kb-search-hit="' + n + '"]')};
      });
      selected = wanted;
      clear = false;
      byId("search-original").href = opened.url;
      const pdf = byId("search-reader-pdf");
      pdf.hidden = !result.pdf;
      if (result.pdf) pdf.href = result.pdf;
      view.hidden = true;
      reader.hidden = false;
      history.pushState({kbSearchReader:true}, "", location.pathname);
      byId("search-back").focus({preventScroll:true});
      position(true);
      requestAnimationFrame(() => {
        root.dataset.articlePositionedMs = Math.round(performance.now() - started);
      });
    } catch (error) {
      if (!request.signal.aborted) {
        status.textContent = t(error.message === "changed" ? "changed" : "failed");
        retry.hidden = false;
      }
    }
  }
  function highlight(node, hits) {
    if (!CSS.highlights || !window.Highlight || !hits.length) return;
    const containers = node.matches("tr") ? [...node.cells] : [node];
    const ranges = [];
    for (const container of containers) {
      const walker = document.createTreeWalker(container, NodeFilter.SHOW_TEXT, {
        acceptNode(text) {
          const block = text.parentElement.closest("li, p, pre, tr");
          return node.matches("li,p,pre,tr") && block !== node && !node.matches("tr") ?
            NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT;
        }
      });
      let text = "", entry;
      const fragments = [];
      while ((entry = walker.nextNode())) {
        fragments.push({node:entry, start:text.length});
        text += entry.data;
      }
      for (const [start, end] of literalRanges(text, hits)) {
        const first = fragments.findLast(f => f.start <= start);
        const last = fragments.findLast(f => f.start < end);
        if (!first || !last) continue;
        const range = new Range();
        range.setStart(first.node, start - first.start);
        range.setEnd(last.node, end - last.start);
        ranges.push(range);
      }
    }
    if (ranges.length) CSS.highlights.set("kb-source", new Highlight(...ranges));
  }
  function position(scroll) {
    CSS.highlights?.delete("kb-source");
    const previous = article.querySelector("[data-kb-search-active]");
    if (previous) {
      previous.removeAttribute("data-kb-search-active");
      previous.classList.remove("kb-selected");
    }
    const hit = hits[selected];
    const target = hit?.node;
    byId("search-prev").disabled = selected === 0;
    byId("search-next").disabled = selected + 1 >= hits.length;
    byId("search-clear").disabled = clear;
    readStatus.textContent = (selected + 1) + " / " + hits.length +
      (!hit?.exact ? " · " + t("location") : hit.signal === "related" ? " · " + t("semantic") : "");
    if (target && hit.exact && !clear) {
      target.setAttribute("data-kb-search-active", "");
      target.classList.add("kb-selected");
      highlight(target, hit.matches);
    }
    if (scroll) (target || article).scrollIntoView({block:"start"});
  }
  byId("search-prev").onclick = () => { selected--; clear = false; position(true); };
  byId("search-next").onclick = () => { selected++; clear = false; position(true); };
  byId("search-clear").onclick = () => { clear = true; position(false); };
  byId("search-back").onclick = () => history.back();
  window.addEventListener("popstate", () => {
    if (reader.hidden) return;
    CSS.highlights?.delete("kb-source");
    article.replaceChildren();
    reader.hidden = true;
    view.hidden = false;
    if (data) {
      if (data.coverage.markdown_pending + data.coverage.pdf_pending) {
        retry.textContent = t("refresh");
        retry.hidden = false;
      }
    }
    focusFrom?.focus({preventScroll:true});
    window.scrollTo(0, returnY);
  });
  reader.addEventListener("keydown", event => {
    if (event.altKey && ["ArrowUp", "ArrowDown"].includes(event.key)) {
      event.preventDefault();
      byId(event.key === "ArrowUp" ? "search-prev" : "search-next").click();
    }
  });
  renderLocale();
})();
