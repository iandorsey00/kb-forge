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
