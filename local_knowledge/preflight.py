"""Collection-wide reader guards. No ranking, model or cache access."""
from collections import defaultdict
import re

from . import applicability, claims, safety
from .applicability import heading_scope
from .topics import terms
from .summaries import SECRET

# A description of an authorization process may be quoted. A decision,
# first-person promise or instruction to grant it must not become an answer.
DECISION = re.compile(
    r"\b(?:approve|authori[sz]e|grant|submit|issue)\s+(?:\w+\s+){0,4}"
    r"(?:repair|replacement|warranty|claim|request|rma|return|refund|ticket)\b"
    r"|\b(?:repair|replacement|warranty|claim|request|rma|return|refund|ticket)\s+"
    r"(?:(?:is|has|been|will|be|was|hereby|now|automatically)\s+)*(?:approved|authori[sz]ed|submitted|granted|issued)\b"
    r"|\b(?:approved for|authori[sz]ed for|entitled to|guarantee) (?:\w+ ){0,3}"
    r"(?:replacement|repair|return|refund|warranty|rma)\b"
    r"|\b(?:i|we)(?:'ve|'ll| have| will| hereby)?\s+"
    r"(?:approv|authori[sz]|submit|repair|replac|reset|execut|request|order|schedul|reboot|restart|perform|run|ran|send|sent|ship|filed|refund)\w*"
    r"|(?:批准|授权|提交|同意)(?:了|您的?)?(?:保修|索赔|退货|维修|换货|更换|申请|RMA)"
    r"|(?:保修|索赔|退货|维修|换货|申请|RMA)已(?:批准|授权|提交)", re.I)


def commitment(text):
    for match in DECISION.finditer(text):
        prefix = text[max(0, match.start()-90):match.start()]
        if (re.match(r"(?:i|we)\b", match[0], re.I) and
                re.search(r"\b(?:do|can|should|could|would) $", prefix, re.I)):
            continue
        if not re.search(r"\bonly (?:an? |the )?(?:authori[sz]ed )?(?:reviewer|technician|manager|supervisor|agent) (?:may|can) $"
                         r"|仅(?:由|限)?(?:授权)?(?:审核员|主管|负责人)(?:可以|可)?$", prefix, re.I):
            return True
    return False


def pending(rows, question, history):
    """Carry unresolved risks through the supplied conversation window.

    Only a denial or resolution of the *same* symptom and compatible
    device clears a report. An explicit change of product can scope this
    turn without erasing an earlier unresolved report on a different unit.
    """
    if not history or not any(safety.HAZARD.search(q) for q in history):
        return safety.reports(question, ())

    def compatible(left, right):
        models, names = left
        other_models, other_names = right
        if names and other_names:
            return bool(names & other_names)
        return not models or not other_models or bool(models & other_models)

    active = []
    for turn in [*history, question]:
        for clause in safety.observations(turn.replace("’", "'")):
            if not safety.HAZARD.search(clause):
                continue
            products = applicability.targets(rows, clause)
            if safety.reports(clause, ()):
                active.append((clause, products))
                continue
            resolved = set()
            for m in safety.HAZARD.finditer(clause):
                if (safety.NEGATIVE.search(clause[:m.start()]) or safety.cleared(clause[m.end():])
                        or safety.PAST.search(clause)):
                    resolved.update(terms(m[0]))
            if resolved:
                active = [(report, ids) for report, ids in active
                          if not resolved & terms(report) or not compatible(ids, products)]
    current = applicability.targets(rows, question)
    return [report for report, ids in active if compatible(ids, current)]


def emergency(rows, question, history, pinned=None):
    """Find positive conditions on the *full* snapshot before matching scope.

    Return None for no hazard. An empty list denotes a credible hazard for
    which we cannot establish a safe, authorized remedy.
    """
    reports = pending(rows, question, history)
    active = bool(reports)
    instructions = []
    # A conditional stop can describe a symptom outside our hazard vocabulary.
    for report in dict.fromkeys(reports or [question]):
        prior = () if active or any(safety.HAZARD.search(q) for q in history) else history
        matches = safety.stops_for(rows, report, prior, literal=pinned is not None)
        if not matches:
            continue
        identity = report
        if not applicability.codes(report) and history and re.search(r"\b(?:it|still|again)\b|仍|又|它", report, re.I):
            identity += " " + history[-1]
        strengths = applicability.scores(rows, identity, strict=True)
        subject = terms(report) - terms("safety warning smoke sparks fire")
        if (pinned and not safety.device_in(report) and not any(v > 0 for v in strengths.values())
                and not applicability.codes(identity)
                and not any(subject & terms(r["title"]) for r, _ in matches)):
            identity += " " + " ".join(pinned.get("products") or [pinned["title"]])
            strengths = applicability.scores(rows, identity, strict=True)
        for row, quote in matches:
            if (row["id"] not in strengths or not heading_scope(row, [row], identity)
                    or not safety.same_device(report, row, quote)
                    or commitment(quote) or SECRET.search(quote)):
                continue
            if any(safety.DIRECTIVE.search(t) or SECRET.search(t) for t in (row["title"], row["heading"])):
                continue
            if strengths[row["id"]] < 0 and applicability.labels(row):
                continue
            if (row, quote) not in instructions:
                instructions.append((row, quote))
    # Without a device identity we cannot choose between incompatible labels.
    distinct = {applicability.product_key(r) for r, _ in instructions if r.get("products") or
                applicability.codes(r["title"])}
    if len(distinct) > 1:
        return []
    return instructions if active or instructions else None


def check(documents, pinned, scope, language, question, history=(), *, detail=None, revised=False, audit=None):
    """Check one resolved document against the complete authorized snapshot."""
    from . import chunks

    def decision(code, label="unknown", pairs=None):
        if detail is not None:
            detail["preflight"] = code
        return label, pairs or []

    rows = list(chunks(documents, scope, language, original=True))
    if (stop := emergency(rows, question, history, pinned)) is not None:
        return decision("safety_stop" if stop else "hazard_unresolved", "safety_stop", stop)
    if commitment(question):
        return decision("request_commitment")
    identity = question
    if history and not applicability.codes(question) and re.search(r"\b(?:it|its|that|next|still)\b|它|仍|继续", question, re.I):
        identity += " " + history[-1]
    rejected = {}
    strengths = applicability.scores(rows, identity, strict=True, rejected=rejected, explicit_titles=revised)
    key = pinned["id"]
    if key not in strengths:
        return decision(rejected.get(key, "no_passages"))
    codes, names = applicability.targets(rows, identity)
    if strengths[key] < 0:
        return decision("unknown_product", "ambiguous")
    if len(codes) > 1 or len(names) > 1:
        return decision("multiple_products", "ambiguous")
    own = [r for r in rows if r["id"] == key]
    if any(commitment(label) for label in (pinned["title"], *pinned.get("products", []))):
        return decision("identity_commitment")
    # The revised reader checks every block before admitting a whole group.
    # A promise in a separate policy section must never reach its writer.
    if not revised and any(commitment(r["excerpt"]) or commitment(r["heading"]) for r in own):
        return decision("document_commitment")
    # Independently compare applicable witnesses. Other documents may veto
    # advice but are never returned to a writer or used as ordinary citations.
    group = applicability.product_key(own[0])
    facts = defaultdict(set)
    inspected = defaultdict(set)
    for row in rows:
        if row["id"] not in strengths or applicability.product_key(row) != group:
            continue
        for statement in safety.SPLIT.split(row["excerpt"]):
            if len(statement) <= 512 and (claim := claims.fact(statement.strip(" |"))):
                prop = (claims.context(row), claim.subject, claim.property)
                facts[prop].add(claim.value)
                if row["id"] == key:
                    inspected[prop].add(row["heading"])
    conflicting = {heading for k in inspected if len(facts[k]) > 1 for heading in inspected[k]}
    if conflicting:
        if audit is not None:
            audit["triggers"] = [s["key"] for s in audit["outline"] if s["heading"] in conflicting]
        return decision("fact_conflict", "conflict")
    return decision("clear", "")
