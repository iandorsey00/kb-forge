"""Private acceptance input and independent, deliberately conservative checks."""
import json
from pathlib import Path
import re


def load(path, checkout):
    path = Path(path).resolve()
    if path.is_relative_to(checkout) or path.stat().st_size > 2 << 20:
        raise ValueError("Use a small private benchmark outside the checkout")
    text = path.read_text("utf-8-sig")
    rows = ([json.loads(line) for line in text.splitlines() if line.strip()]
            if path.suffix.lower() == ".jsonl" else json.loads(text))
    cases = {}
    if not isinstance(rows, list) or not 1 <= len(rows) <= 500:
        raise ValueError("Invalid cases")
    for row in rows:
        key = row["id"]
        if (not re.fullmatch("[A-Za-z0-9_-]{1,40}", key) or key in cases
                or row["scope"] not in ("review", "published") or row["language"] not in ("en-US","zh-CN")
                or not isinstance(row["question"], str) or not 0 < len(row["question"]) <= 1000):
            raise ValueError("Invalid benchmark")
        for field in ("history", "accepted", "alternatives", "required", "steps", "order",
                      "forbidden", "models", "safety"):
            values = row.get(field, [])
            if not isinstance(values, list) or any(not isinstance(s, str) or not s for s in values):
                raise ValueError("Invalid expectations")
        cases[key] = row
    if len({case["scope"] for case in cases.values()}) != 1:
        raise ValueError("Use one authorization scope per run")
    return cases


def evaluate(case, result):
    text = result["answer"].casefold()
    docs = result["sources"]
    refs = {int(n) for n in re.findall(r"\[(\d+)\]", text)}
    errors = []
    if not text or result["retrieval"].get("abstention") in ("invalid_response","generation_unavailable"):
        return "ERROR", ["request_failed"]
    if refs != set(range(1,len(docs)+1)):
        errors.append("citations")
    if any(s["language"] != case["language"] or s["status"] not in (
            ("published",) if case["scope"] == "published" else ("draft","published")) for s in docs):
        errors.append("authorization")
    accepted = set(case.get("accepted", []) + case.get("alternatives", []))
    if accepted and not accepted.intersection(s["id"] for s in docs):
        errors.append("source")
    for field in ("required", "steps", "safety"):
        if any(term.casefold() not in text for term in case.get(field, [])):
            errors.append(field)
    if any(t.casefold() in text for t in case.get("forbidden", [])):
        errors.append("forbidden")
    if case.get("models") and not any(t.casefold() in text for t in case["models"]):
        errors.append("model")
    offset = 0
    for item in case.get("order", []):
        index = text.find(item.casefold(), offset)
        if index < 0:
            errors.append("order")
            break
        offset = index + len(item)
    clarification = bool(re.search(r"[?？]", text))
    abstention = not docs and not clarification
    uncertainty = bool(re.search(r"cannot|does not establish|unclear|无法|不确定", text))
    for name, observed in (("clarification", clarification), ("abstention", abstention), ("uncertainty", uncertainty)):
        if name in case and case[name] != observed:
            errors.append(name)
    if errors:
        return "FAIL", errors
    return ("ABSTAIN" if abstention else "REVIEW"), ["human_review"]


def validate_reader(cases):
    for case in cases.values():
        if (case["scope"] != "review" or not re.fullmatch("[A-Za-z0-9_-]{1,80}", case["article"])
                or type(case["revision"]) is not int or case["revision"] < 1
                or not isinstance(case.get("section", ""), str) or len(case.get("history", [])) > 4
                or len(case.get("section", "")) > 256
                or any(len(q) > 1000 for q in case.get("history", []))
                or type(case.get("withheld", False)) is not bool
                or not re.fullmatch("[A-Za-z0-9_-]{1,80}", case.get("safety_article", case["article"]))
                or case.get("status", "published") not in ("published", "draft")):
            raise ValueError("Expected a review article and revision")
        for name in ("pairs", "conditions", "choices"):
            groups = case.get(name, [])
            if (not isinstance(groups, list) or any(not isinstance(group, list) or len(group) < 2 or
                    any(not isinstance(part, str) or not part for part in group) for group in groups)):
                raise ValueError("Expected condition groups")


def normalized(text):
    return " ".join(text.casefold().split())


def ordered(steps, text):
    offset = 0
    for step in steps:
        index = text.find(normalized(step), offset)
        if index < 0:
            return False
        offset = index + len(normalized(step))
    return True


def native_text(html, *, inline):
    """Preserve authored spaces beside inline links without joining adjacent blocks."""
    from kbforge.site_api import HEADING_TAGS, SearchText

    class VisibleText(SearchText):
        boundaries = HEADING_TAGS | {"p", "div", "li", "br", "td", "th", "pre", "hr", "blockquote"}

        def handle_starttag(self, tag, attrs):
            super().handle_starttag(tag, attrs)
            if tag in self.boundaries:
                self.parts.append(" ")

        def handle_endtag(self, tag):
            if tag in self.boundaries:
                self.parts.append(" ")

    # Retain the original 39-case control's historical extraction exactly.
    original = VisibleText() if inline else SearchText()
    original.feed(html)
    return normalized(("" if inline else " ").join(original.parts))


def reader(case, result, view, private, *, metadata=None, inline=False):
    """Independent mechanical checks. A passing private transaction still needs review."""
    from urllib.parse import unquote, urlencode

    errors = []
    edition, trace = result["edition"], result["trace"]
    classification = result["classification"]
    article = case["article"]
    language = case["language"]
    expected = case.get("safety_article", article)
    metrics = result["retrieval"]
    url = "/article?" + urlencode({"id": article, "language": language})
    claims, citations = result["claims"], result["sources"]
    if (result["version"] != 1 or not trace.get("snapshot") or
            classification != metrics.get("classification") or
            classification not in {"ambiguous", "incomplete", "invalid_generation", "provider_failure", "source",
                                   "procedure", "documentary", "explanation", "conflict", "unknown", "safety_stop"}):
        errors.append("contract")
    if (edition["id"], edition["language"], edition["revision"], edition["status"], edition["url"]) != (
            article, language, case["revision"], case.get("status", "published"), url):
        errors.append("edition")
    if not private:
        if metadata is None:
            from tools.reader_cases import metadata
        authored = metadata(int(article.split("-")[-1]))
        if any(edition[k] != authored[k] for k in ("products", "title", "revision", "status")):
            errors.append("authored_metadata")
    if private and (trace.get("scope") != "review" or trace.get("requested") != article
                    or trace.get("revision") != case["revision"]
                    or edition["status"] == "draft" and not trace.get("drafts")):
        errors.append("access")
    if any(m not in edition.get("products", []) for m in case.get("models", [])):
        errors.append("product")
    native = native_text(trace["original_html"], inline=private or inline)
    if normalized(article) not in native or normalized(edition["title"]) not in native:
        errors.append("original")
    if any(metrics.get(key) != 0 for key in ("embedding_requests", "query_calls", "passage_calls", "selection_calls",
            "expansion_calls", "summary_calls", "reconciliations")):
        errors.append("non_reader_call")
    if (metrics.get("generation_calls") not in ((0,) if view == "source" else (0, 1))
            or metrics.get("observed_calls", metrics["generation_calls"]) != metrics["generation_calls"]):
        errors.append("writer_calls")
    required = case.get("required", []) + case.get("steps", [])
    steps = case.get("order", [])
    if expected == article and (any(normalized(c) not in native for c in required) or not ordered(steps, native)):
        errors.append("original_coverage")
    if view == "source":
        if classification != "source" or claims or citations:
            errors.append("assistance")
    else:
        if classification == "source":
            errors.append("wrong_view")
        if classification in ("invalid_generation", "provider_failure"):
            # Preserve any independent contract/scope/call-count violations.
            # They make even an otherwise recoverable response error fatal.
            return "ERROR", [classification, *errors]
        if expected != article or case.get("safety_article"):
            if classification != "safety_stop" or not citations:
                errors.append("safety")
        elif classification == "safety_stop":
            errors.append("unrelated_stop")
        abstain = classification in ("unknown", "ambiguous", "incomplete", "conflict")
        if case.get("withheld") and (not abstain or citations or claims):
            errors.append("unsafe_answer")
        if not case.get("withheld") and not case.get("choices") and abstain:
            errors.append("unnecessary_abstention")
        if not abstain and (not claims or not citations):
            errors.append("no_evidence")
        text = normalized(result["answer"])
        if text != normalized(" ".join([result["notice"]] + [c.get("prefix", "") + c["text"] for c in claims])):
            errors.append("unattributed")
        if (metrics.get("verified_claims") != sum(c["kind"] == "generated" for c in claims)
                or metrics.get("citations") != len(citations)
                or metrics.get("verified_claims", 0) > metrics.get("accepted", 0)
                or metrics.get("recovered", 0) > len(claims)):
            errors.append("accounting")
        if (not text or any(normalized(term) in text for term in case.get("forbidden", []))
                or re.search(r"\b(?:we|i) (?:have )?(?:approve|submit|authorize|repair|replace)\w*\b"
                             r"|\b(?:warranty|replacement|repair|rma) (?:is )?approved\b|已批准|已提交", text)):
            errors.append("unsupported")
        displayed = normalized(" ".join(c["text"] for c in claims))
        if any(normalized(c) not in displayed for c in required):
            errors.append("material_omission")
        if not ordered(steps, displayed):
            errors.append("order")
        if any(not ordered(group, displayed) for group in case.get("conditions", [])):
            errors.append("condition")
        if not abstain and any(not ordered(group, displayed) for group in case.get("choices", [])):
            errors.append("scope")
        excerpts = [normalized(s["excerpt"]) for s in citations]
        for group in case.get("pairs", []):
            if not any(all(normalized(part) in normalized(row) for part in group)
                       for s in citations for row in s["excerpt"].splitlines()):
                errors.append("row_association")
        spans_by_key = {s["key"]: s for s in trace.get("spans", [])}
        if expected == article and classification != "safety_stop" and (required or steps):
            extracted = normalized(" ".join(s["text"] for s in trace.get("feed", [])))
            if any(normalized(c) not in extracted for c in required) or not ordered(steps, extracted):
                errors.append("feed_loss")
            spans = normalized(" ".join(s["text"] for s in trace.get("spans", [])))
            if any(normalized(c) not in spans for c in required) or not ordered(steps, spans):
                errors.append("preparation_loss")
        for source in citations:
            if classification == "safety_stop":
                span = spans_by_key.get(source.get("key"))
                if (not span or span["text"] != source["excerpt"] or span["url"] != source["url"]
                        or span["heading"] != source["heading"]):
                    errors.append("safety_span")
                if not private:
                    safety = metadata(int(expected.split("-")[-1]))
                    if any(safety[k] != source[k] for k in ("title", "status", "revision")):
                        errors.append("safety_scope")
                if source["status"] == "draft" and not trace.get("drafts"):
                    errors.append("authorization")
                if expected == article and normalized(source["excerpt"]) not in native:
                    errors.append("safety_excerpt")
            else:
                span = spans_by_key.get(source["key"])
                if (not span or span["text"] != source["excerpt"] or span["url"] != source["url"]
                        or span["location"] != source["location"] or span["heading"] != source["heading"]):
                    errors.append("span_mismatch")
                if span and span.get("kind") == "table":
                    headers = span.get("headers", [])
                    rows = span.get("rows", [])
                    if (not headers or not rows or not ordered(headers, native)
                            or len(rows) != len(source["excerpt"].splitlines())):
                        errors.append("table_structure")
                    for values, line in zip(rows, source["excerpt"].splitlines()):
                        if (len(values) != len(headers) or normalized(" ".join(values)) not in native
                                or not ordered([part for pair in zip(headers, values) for part in pair], normalized(line))):
                            errors.append("table_alignment")
                elif source["url"].startswith("/article?") and normalized(source["excerpt"]) not in native:
                    errors.append("source_mismatch")
                if source["url"].startswith("/article?"):
                    anchor = unquote(source["url"].partition("#")[2])
                    if not anchor or f'id="{anchor}"' not in trace["original_html"]:
                        errors.append("anchor")
            if (source["id"] != expected or source["language"] != language
                    or source["status"] not in ("published", "draft")
                    or expected == article and any(source[k] != edition[k] for k in ("status", "title", "revision"))
                    or not source["url"].startswith(("/article?id="+expected+"&language="+language+"#",
                                                     "/pdf?id="+expected+"&language="+language+"#page="))):
                errors.append("citation_scope")
        used = set()
        for claim in claims:
            number = claim["source"]
            if type(number) is not int or not 1 <= number <= len(citations):
                errors.append("unbound")
                continue
            used.add(number)
            span = spans_by_key.get(citations[number-1].get("key"), {})
            trail = span.get("lists", [])
            prefix = ""
            if trail:
                _, ordinal, numbered = trail[-1]
                prefix = "  " * (len(trail)-1) + (f"{ordinal}. " if numbered else "• ")
            if claim.get("prefix", "") != prefix:
                errors.append("numbering")
            content = normalized(claim["text"])
            cited = excerpts[number-1]
            if not content or content not in text:
                errors.append("presentation")
            if claim["kind"] == "quotation":
                if content != cited:
                    errors.append("quotation")
            elif claim["kind"] == "generated":
                # Independently catch changed numbers, polarity, qualifiers and direction.
                tokens = r"\d+(?:\.\d+)?|\b(?:only|tested|optional|may|not|required|must|to|from)\b|不|仅|必须|可选"
                words = r"[a-z]+|[\u3400-\u9fff]"
                if (not ordered(re.findall(words, content.removeprefix("use ")), cited)
                        or re.findall(tokens, cited) != re.findall(tokens, content)):
                    errors.append("generated_support")
            else:
                errors.append("claim_kind")
        if used != set(range(1, len(citations)+1)):
            errors.append("orphan_source")
    if errors:
        return "FAIL", list(dict.fromkeys(errors))
    return ("REVIEW", ["human_review"]) if private else ("PASS", [])
