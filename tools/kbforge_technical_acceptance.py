"""Opt-in technical acceptance. Only a new, explicit local report includes answers."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from local_knowledge import Engine
from local_knowledge.__main__ import Ollama
from tools.kbforge_chat_acceptance import request, review_token
from tools.technical_cases import CASES, collection


def evaluate(case, result, real=True):
    data = result["retrieval"]
    errors = []
    if data["path"] != case.path:
        errors.append("path")
    expected_call = case.path == "selection"
    if (data["generation_attempted"] != expected_call or data["generation_completed"] != expected_call
            or real and expected_call and not data["generation_model"]):
        errors.append("model_call")
    answer = result["answer"]
    if result["warnings"]:
        errors.append("degraded")
    if not all(term in answer for term in case.required):
        errors.append("missing_fact")
    if case.source:
        sources = result["sources"]
        if len(sources) != 1 or sources[0]["id"] != case.source:
            errors.append("source")
        else:
            row = sources[0]
            draft = row["status"] == "draft"
            prefix = row["id"] + " (unapproved draft) " if draft else ""
            expected = prefix + row["excerpt"] + " [1]"
            if (row["language"] != case.language or draft != (case.source == "DATA")
                    or answer.removesuffix("\nThe documentation does not establish the remaining details.")
                    .replace("。 联系", "。联系") != expected):
                errors.append("attribution_or_extra_text")
    elif (result["sources"] or "[" in answer or
          (case.path == "conflict" and answer != "The documentation conflicts on input.") or
          (case.path == "abstain" and answer != "The available documentation does not establish this. I cannot confirm it.")):
        errors.append("unexpected_evidence")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--ollama", action="store_true", help="run the synthetic scale corpus using installed local models")
    mode.add_argument("--workspace", type=int, metavar="PORT", help="review-only HTTP probe, no fictional answer key")
    parser.add_argument("--case", action="append", choices=CASES)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--details", action="store_true", help="JSON metrics only")
    parser.add_argument("--save", type=Path, help="create a private local JSON file including answers and citations")
    args = parser.parse_args(argv)
    if args.repeat < 1 or args.workspace is not None and not 0 < args.workspace < 65536:
        parser.error("Invalid repetition count or port")
    names = args.case or [key for key in CASES if args.ollama or key.startswith("T")]
    if args.workspace and any(not key.startswith("T") for key in names):
        parser.error("Only the six generic questions apply to a workspace")
    rows = []
    private = []
    with TemporaryDirectory() as directory:
        engine = None
        for name in names * args.repeat:
            case = CASES[name]
            item = dict(id=name, execution="ERROR", acceptance="SKIPPED")
            rows.append(item)
            try:
                if args.ollama and engine is None:
                    provider = Ollama()
                    provider.synthesis = False  # Preserve the original verbatim acceptance contract.
                    provider.local(provider.model)
                    provider.local(provider.embedding)
                    engine = Engine(provider, Path(directory) / "technical.sqlite3")
                    docs = collection()
                if args.workspace and len(rows) == 1:
                    token = review_token(args.workspace, 600)
                start = perf_counter()
                if args.workspace:
                    fields = dict(_token=token, mode="chat", language=case.language, question=case.question, history="[]")
                    result = json.loads(request(args.workspace, 600, fields))
                else:
                    result = engine.ask("review", docs, case.language, case.question, diagnostics=True)
                item.update(ms=round(1000 * (perf_counter() - start), 2), execution="OK")
                data = result["retrieval"]
                if "path" not in data:
                    item.update(acceptance="REVIEW", reasons=["diagnostics_disabled"])
                else:
                    item["metrics"] = data
                    if args.workspace:
                        item.update(acceptance="REVIEW", reasons=["manual_review"])
                    else:
                        errors = evaluate(case, result)
                        item.update(acceptance="FAIL" if errors else "PASS", reasons=errors)
                if args.save:
                    private.append(dict(**item, question=case.question, answer=result["answer"], sources=result["sources"]))
            except Exception as exc:
                # Never copy a server response or exception message into the summary.
                item.update(execution="ERROR", acceptance="SKIPPED", reasons=[type(exc).__name__])
                break
    if args.save:
        try:
            with args.save.open("x", encoding="utf-8") as stream:
                json.dump(private, stream, ensure_ascii=False, indent=2)
        except OSError:
            print("Cannot create a new private report.", file=sys.stderr)
            return 2
    totals = Counter(row["acceptance"] for row in rows)
    if args.details:
        print(json.dumps(dict(results=rows, totals=totals)))
    else:
        for row in rows:
            d = row.get("metrics", {})
            call = "done" if d.get("generation_completed") else "attempt" if d.get("generation_attempted") else "-"
            print(row["id"], row["execution"], row["acceptance"], str(row.get("ms", "-")) + "ms",
                  d.get("path", "-"), call, d.get("generation_model") or "-", *row["reasons"])
        print(dict(totals))
    if totals["SKIPPED"]:
        return 2
    return 1 if totals["FAIL"] else 3 if totals["REVIEW"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
