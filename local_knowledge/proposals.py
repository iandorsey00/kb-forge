"""Classify article writer output without retaining arbitrary model content."""
import json
import re

from .diagnostics import reject
from .safety import WARNING
from .units import ESCALATION, SINGLE, anchored
from .query import intent


def recover(options, question, data):
    """Only an unambiguous, complete, low-risk how-to may stand alone."""
    row, _ = next(iter(options.values()))
    if (data.get("partial_context") or data.get("uncovered_categories") or
            row.get("_kind") != "procedure" or row.get("_bundle") or
            any(r is not row for r, _ in options.values()) or
            [part for _, part in options.values()] != row["_claims"] or
            SINGLE.search(question) or not re.search(r"\bhow (?:do|can|to)|如何|怎样", question, re.I) or
            not anchored(row["heading"], intent(question), question) or
            any(ESCALATION.match(part) or WARNING.search(part) for _, part in options.values())):
        return None
    return next(iter(options))


def parse(raw, options, question, natural, data):
    data.update(proposal_count=0, parsed_claims=0, invalid_claims=0)

    def failed(reason):
        data.update(generation_completed=False, response_issue=reason, validated_keys=0)
        reject(reason)
        key = recover(options, question, data) if natural else None
        if key:
            data.update(documentary_fallback=reason)
            # Seed existing unit recovery with one key. No invented rewrite.
            return dict(outcome="answer", claims=[key], wording=[None])
        raise ValueError("Invalid article response")

    if natural and isinstance(raw,str) and raw.strip() == "UNKNOWN":
        data["response_issue"] = "model_unknown"
        return dict(outcome="unknown", claims=[])
    if raw is None or isinstance(raw, str) and not raw.strip():
        return failed("empty_text")
    try:
        plan = json.loads(raw)
    except (TypeError, ValueError, RecursionError):
        return failed("malformed_json")
    if plan == [] or plan == {} or plan == "":
        return failed("empty_array" if plan == [] else "empty_object" if plan == {} else "empty_text")
    if (not isinstance(plan, dict) or set(plan) not in ({"outcome", "claims"}, {"outcome", "claims", "wording"})
            or plan["outcome"] not in ("answer", "partial", "unknown", "conflict")
            or not isinstance(plan["claims"], list) or len(plan["claims"]) > 40):
        return failed("invalid_structure")
    proposals = plan["claims"]
    data["proposal_count"] = len(proposals)
    if not proposals:
        if plan["outcome"] not in ("unknown", "conflict"):
            return failed("empty_claims")
        data["response_issue"] = "model_" + plan["outcome"]
    elif plan["outcome"] == "unknown":
        return failed("invalid_structure")
    elif natural or any(isinstance(c, dict) for c in proposals):
        if "wording" in plan:
            return failed("invalid_structure")
        valid = []
        for c in proposals:
            if (not isinstance(c,dict) or set(c) != {"key","text"} or not isinstance(c["key"],str)
                    or not isinstance(c["text"],str) or not c["text"].strip()):
                data["response_issue"] = "invalid_structure"
            elif c["key"] not in options:
                data["response_issue"] = "invalid_reference"
            else:
                valid.append(c)
        data["invalid_claims"] = len(proposals) - len(valid)
        reject("invalid_claim", data["invalid_claims"])
        if not valid:
            return failed(data["response_issue"])
        plan["claims"] = [c["key"] for c in valid]
        plan["wording"] = [c["text"] for c in valid]
    elif any(not isinstance(k,str) or k not in options for k in proposals):
        return failed("invalid_reference")
    data["parsed_claims"] = len(plan["claims"])
    return plan
