"""Durable, opt-in Chat acceptance. Only --private prints source material."""
import argparse
from collections import Counter
from concurrent.futures import Future, wait
from hashlib import sha256
from threading import Event, Thread
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from http.client import HTTPException
from pathlib import Path
import re
import secrets
from statistics import mean, median
import subprocess
import sys
import unicodedata
from time import monotonic, sleep, time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from local_knowledge import Engine
from local_knowledge.diagnostics import cancel as cancel_request
from local_knowledge.reader import DIAGNOSTIC_CODES
from local_knowledge.__main__ import Ollama
from tools.kbforge_chat_acceptance import Form, request, review_token
from tools import support_cases, article_cases, benchmark, index_client, reader_trial
from tools.manual_cases import evaluate, manuals, questions

OUTCOMES = {"PASS", "FAIL", "ABSTAIN", "REVIEW", "ERROR", "SKIPPED", "CANCELED"}
DEFAULT_ROOT = Path(os.getenv("LOCALAPPDATA", Path.home())) / "KBForgeChatPilot" / "runs"
TIMINGS = ("original_ms", "validation_ms", "process_cpu_ms", "reauthorization_ms", "coverage_ms", "recovery_ms", "expansion_ms", "selection_ms", "total_ms", "retrieval_ms", "semantic_ms", "extraction_ms", "revalidation_ms", "generation_ms", "preparation_ms")
COUNTS = ("service_version", "available", "omitted", "selections", "exact", "reader_version", "output_budget", "summary_calls", "reconciliations", "proposed", "accepted", "recovered", "request_bytes", "observed_calls",
          "schema_version", "packet_bytes", "populated_claims", "invalid_structure", "invalid_reference", "unsupported_rewrite", "selected_evidence",
          "budget_limit", "prompt_upper_bound", "full_packet_bytes", "eligible_spans", "delivered_spans", "citable_spans",
          "blocking_issues", "nonblocking_issues", "resolved_references",
          "original_selection_count", "complementary_considered", "complementary_accepted",
          "complementary_restored", "proposal_count", "parsed_claims", "invalid_claims",
          "selection_prompt_eval_count", "selection_eval_count", "eligible_articles", "product_boosts", "product_penalties", "product_exclusions", "primary_rank",
          "reading_chars", "summary_hits", "summary_misses", "summary_candidates", "selection_calls", "expansion_calls",
          "reused_norm_checks", "scored_vectors", "generation_calls", "candidate_articles", "selected_articles", "selected_sections", "context_chars",
          "prompt_eval_count", "eval_count", "query_variants", "deferred_vectors", "refused_chars",
          "restored_steps", "restored_trailing_steps", "documentary_claims", "rendered_claims",
          "validated_keys", "evidence_keys", "citations", "passages", "candidates", "filtered", "distinct_keys", "vectors_loaded", "vectors_saved",
          "vectors_unresolved", "embedding_requests", "verified_claims", "context", "cache_hits", "cache_misses", "query_calls", "passage_calls")


def revision():
    try:
        return subprocess.check_output(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                                       stderr=subprocess.DEVNULL, text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def write_utf8(path, text):
    """Use same-volume replace so an SSH interruption cannot truncate a result."""
    temp = path.with_name(uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(6):
            try:
                temp.replace(path)
                return
            except PermissionError:  # Brief sharing violation during Windows status reads.
                if attempt == 5:
                    raise
                sleep(.05)
    finally:
        temp.unlink(missing_ok=True)


def save(path, value):
    write_utf8(path, json.dumps(value, ensure_ascii=False))


@contextmanager
def exclusive(directory):
    """The OS releases the one-byte lock even after abnormal worker exit."""
    with (directory / ".running").open("a+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RuntimeError("busy") from None
        yield


def config(args):
    provider = support_cases.Deterministic() if args.deterministic else Ollama()
    terms = {key: getattr(args, key) for key in ("brand", "model", "receiver", "laptop", "meeting")
             if getattr(args, key)}
    private = benchmark.load(args.benchmark, ROOT) if args.benchmark else {}
    if private and not args.workspace:
        raise ValueError()
    reader = {}
    if args.suite == "reader":
        if private:
            benchmark.validate_reader(private)
        if bool(private) != bool(args.workspace):
            raise ValueError("Select a private benchmark and review workspace together")
        default = os.getenv("KNOWLEDGE_READER_VERSION", "edition-2")
        if default not in reader_trial.VERSIONS:
            raise RuntimeError("configuration")
        reader.update(reader_version=args.reader_version or default,
                      reader_from_env=args.reader_version is None,
                      corpus="private" if private else args.corpus or "original")
        names = private or reader_trial.corpus_module(reader["corpus"]).cases()
    else:
        names = private or (article_cases.prompts() if args.suite == "article" else
                           support_cases.questions() if args.suite == "support" else questions())
    if not set(args.case or []) <= set(names):
        raise ValueError()
    return dict(**reader, private_cases=private, view=args.view, timeout=args.timeout, trace=args.trace,
                capture_proposals=args.capture_proposals, continue_on_case_error=args.continue_on_case_error,
                pipeline=args.pipeline or ("article" if args.suite=="article" else "legacy"),
                style=args.style, expand=args.expand, suite=args.suite, deterministic=args.deterministic, terms=terms, commit=revision(), python=sys.version.split()[0], workspace=args.workspace,
                brand=args.brand or "Oriole", cases=args.case or list(names), repeat=args.repeat,
                model=None if args.workspace else provider.model,
                embedding=None if args.workspace else provider.embedding,
                context=None if args.workspace else provider.context,
                port=None if args.workspace else provider.port)


def operation(folder, settings):
    if settings.get("suite") == "reader":
        if settings["workspace"]:
            return reader_trial.workspace(settings["workspace"], settings["timeout"], settings["view"],
                                          reader_version=settings["reader_version"])
        provider = reader_trial.Imprecise() if settings["deterministic"] else Ollama()
        if not settings["deterministic"] and settings["view"] == "assist":
            provider = reader_trial.PinnedWriter(provider, settings["writer_digest"])
        return reader_trial.direct(folder, provider, settings["view"],
                                   corpus=settings["corpus"], reader_version=settings["reader_version"],
                                   capture_proposals=settings.get("capture_proposals", False))

    if settings["workspace"]:
        port = settings["workspace"]
        private = settings.get("private_cases", {})
        published = private and next(iter(private.values()))["scope"] == "published"
        if private:
            page = request(port,600)
            form = Form()
            form.feed(page)
            if published:
                if form.token or "Published documentation" not in page:
                    raise RuntimeError("scope")
            elif not form.token or "Internal review" not in page:
                raise RuntimeError("scope")
            token = form.token or ""
        else:
            token = review_token(port, 600)

        def send(question):
            case = question if isinstance(question, dict) else dict(question=question)
            fields = dict(_token=token, mode="chat", language=case.get("language","en-US"),
                          question=case["question"], history=json.dumps(case.get("history", [])))
            if settings.get("trace") and not published:
                fields["_evaluation"] = os.environ["KBFORGE_EVALUATION_KEY"]
            response = json.loads(request(port, 600, fields))
            if "_evaluation" in fields and "trace" not in response:
                raise RuntimeError("trace_disabled")
            return response
    else:
        simulated = settings.get("deterministic")
        provider = (article_cases.Lossy() if settings.get("suite")=="article" else support_cases.Deterministic()) if simulated else Ollama()
        provider.synthesis = True
        if (provider.model, provider.embedding, provider.port, provider.context) != (
                settings["model"], settings["embedding"], settings["port"], settings["context"]):
            raise ValueError("changed settings")
        if not simulated:
            provider.local(provider.model)
            provider.local(provider.embedding)
        engine = Engine(provider, folder / "synthetic.sqlite3", pipeline=settings.get("pipeline", "legacy"),
                        style=settings.get("style", "structured"), expand=settings.get("expand",False))
        from tools.technical_cases import collection
        docs = (article_cases.manuals() if settings.get("suite")=="article" else support_cases.manuals() if settings.get("suite") == "support" else
                manuals() + [d for d in collection() if d["id"].startswith(("PANEL-", "INDEX-"))])
        ids = [d["id"] for d in docs if d["language"] == "en-US" and d["status"] in ("draft", "published") and d["sections"]]

        def send(question):
            trace = {} if settings.get("trace") else None
            result = engine.ask("review", docs, "en-US", question, diagnostics=True, trace=trace)
            if trace is not None:
                result["trace"] = trace
            data = result["retrieval"]
            if simulated and data.get("generation_completed"):
                data["generation_model"] = "deterministic"
            result["ranked"] = [ids[n] for n in data.get("article_ranks", [])]
            return result
    return send


def assess(name, result, workspace, suite="mixed"):
    data = result["retrieval"]
    if data.get("documentary_fallback"):
        return "ERROR", ["documentary_fallback"]
    if data.get("selection_outcome") == "invalid":
        return "ERROR", ["invalid_selection"]
    if not result["answer"] or data.get("abstention") in ("generation_unavailable", "invalid_response"):
        return "ERROR", ["no_answer"]
    if not result["sources"] and (data.get("path") == "abstain" or "cannot confirm" in result["answer"]):
        return "ABSTAIN", ["insufficient_evidence"]
    if workspace:
        return "REVIEW", ["human_review" if data.get("path") else "diagnostics_disabled"]
    issues = (article_cases.evaluate if suite == "article" else support_cases.evaluate if suite == "support" else evaluate)(name, result)
    if data.get("selection_calls") and not data.get("selection_completed"):
        issues.append("unverified_selection")
    if not (data.get("generation_attempted") and data.get("generation_completed")
            and data.get("generation_model") and data.get("path") == "selection"):
        issues.append("unverified_call")
    return ("FAIL", issues) if issues else ("PASS", [])


def entries(folder):
    return [json.loads(f.read_bytes()) for f in sorted(folder.glob("case-*.json"))]


TERMINAL = {"complete", "failed", "interrupted", "canceled"}
UNFINISHED = {"ERROR", "CANCELED", "SKIPPED"}
RESPONSE_ERRORS = {"malformed_json", "empty_text", "invalid_structure", "malformed_claim",
                   "invalid_reference", "outcome_claim_conflict", "empty_claims"}
INTEGRITY_ERRORS = {"contract", "edition", "authored_metadata", "access", "original", "original_coverage",
                    "non_reader_call", "writer_calls", "wrong_view", "assistance", "authorization",
                    "citation_scope", "safety_scope"}
READER_CODES = {
    **DIAGNOSTIC_CODES,
    "returned_outcome": {"answer", "procedure", "unknown", "conflict", "ambiguous", "invalid"},
    "completion_reason": {"stop", "length", "load", "unload", "other", "unspecified", "simulated"},
    "response_issue": RESPONSE_ERRORS | {"truncated", "incomplete_response", "provider_failure", "model_mismatch"},
    "relevance": {"accepted", "rejected", "not_evaluated"},
    "relevance_reason": {"insufficient_subject_support", "insufficient_attribute_support", "missing_applicability",
                         "incompatible_scope", "incomplete_dependency", "conflicting_evidence", "ambiguous_scope",
                         "ambiguous_dependency", "untrusted_input", "context_limit", "preflight_withheld"},
    "fallback": {"documentary_recovery"}
}


def recoverable(row, settings):
    if not settings.get("continue_on_case_error") or settings["workspace"]:
        return False
    data = row.get("result", {}).get("retrieval", {})
    if not data.get("response_completed"):
        return False
    if settings.get("suite") == "reader":
        return (settings["view"] == "assist" and row["reasons"] == ["invalid_generation"]
                and data.get("generation_calls") == 1 and data.get("response_issue") in RESPONSE_ERRORS)
    return data.get("response_issue") in {"empty_text", "empty_array", "empty_object", "empty_claims",
                                         "malformed_json", "invalid_structure", "invalid_reference"}


def clock(seconds):
    if seconds is None:
        return "unknown"
    h, rest = divmod(max(0, int(seconds)), 3600)
    m, s = divmod(rest, 60)
    return f"{h:02}:{m:02}:{s:02}"


def status(folder):
    state = json.loads((folder / "state.json").read_bytes())
    if state["stage"] not in TERMINAL | {"ready"}:
        try:
            with exclusive(folder):
                # The worker can finish between the first read and the lock.
                state = json.loads((folder / "state.json").read_bytes())
                if state["stage"] not in TERMINAL | {"ready"}:
                    state.update(stage="interrupted", exit_code=2)
        except RuntimeError:
            pass
    now = time()
    state["elapsed_s"] = round(max(0, (state.get("finished") or now) - state["started"]), 1)
    n = state["completed"] - state.get("prior", 0)
    state.update(elapsed=clock(state["elapsed_s"]),
                 idle=clock(now - state.get("progress_at", state["started"])),
                 heartbeat_age=clock(now - state.get("heartbeat_at", state["started"])),
                 remaining=clock(state["elapsed_s"] / n * (state["total"] - state["completed"])
                                 if n and state["stage"] not in TERMINAL else None))
    return state


def compact(value):
    counts = value.get("counts", {})
    label = value.get("suite", "")
    if value.get("suite") == "reader":
        counts = {**dict.fromkeys(("PASS", "FAIL", "ERROR", "SKIPPED", "REVIEW"), 0), **counts}
        if "reader_version" in value:
            label += f" {value['corpus']} {value['reader_version']}"
    return (f"{value['id']} {label} {value['stage']} {value.get('current','')} "
            f"completed={value['completed']}/{value['total']} {counts} "
            f"elapsed={value['elapsed']} idle={value['idle']} heartbeat={value['heartbeat_age']} "
            f"ETA={value['remaining']} exit={value.get('exit_code','-')} {value.get('failure', '')}")


class StopRun(Exception):
    pass


def bounded(call, cancel, heartbeat, timeout):
    """Do not signal PIDs. Discard late returns from this one read-only request.

    All file checkpoints stay on the caller. A blocking HTTP or model call
    may finish after cancellation. The CLI exits without waiting for it.
    """
    done, stop = Future(), Event()

    def invoke():
        cancel_request.set(stop.is_set)
        try:
            done.set_result(call())
        except BaseException as exc:
            done.set_exception(exc)

    if cancel.exists():
        raise StopRun()
    start = last = monotonic()
    Thread(target=invoke, daemon=True).start()
    while not done.done():
        if cancel.exists():
            stop.set()
            raise StopRun()
        if monotonic() - start >= timeout:
            stop.set()
            raise TimeoutError()
        if monotonic() - last >= 5:
            heartbeat()
            last = monotonic()
        wait([done], timeout=.2)
    if cancel.exists():
        raise StopRun()
    return done.result()


def writer_digest(folder):
    """Reconcile the tag marker with every saved attempt, including rejected replies."""
    marker = folder / "writer.json"
    try:
        digest = None
        if marker.is_symlink():
            raise ValueError()
        if marker.exists():
            digest = json.loads(marker.read_bytes())
            if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError()
        # A retry that fails before generation can replace the current case
        # with a row that has no trace. Its original attempt remains binding.
        for pattern in ("case-*.json", "attempt-*/case-*.json"):
            for path in folder.glob(pattern):
                result = json.loads(path.read_bytes()).get("result", {})
                trace = result.get("trace", {})
                if "writer_digest" in trace or result.get("retrieval", {}).get("generation_calls"):
                    if digest is None or trace.get("writer_digest") != digest:
                        raise ValueError()
        return digest
    except (ValueError, OSError, AttributeError, TypeError) as exc:
        raise RuntimeError("configuration") from exc


def load_config(folder):
    raw = (folder / "config.json").read_bytes()
    check = folder / "config.sha256"
    settings = json.loads(raw)
    if ((settings.get("suite") == "reader" or check.exists()) and
            (not check.exists() or sha256(raw).hexdigest() != check.read_text("ascii"))):
        raise RuntimeError("configuration")
    if settings["commit"] != revision() or settings["python"] != sys.version.split()[0]:
        raise RuntimeError("revision")
    if settings.get("suite") == "reader":
        default = os.getenv("KNOWLEDGE_READER_VERSION", "edition-2")
        if (default not in reader_trial.VERSIONS or settings.get("reader_version") not in reader_trial.VERSIONS
                or settings["reader_from_env"] and default != settings["reader_version"]):
            raise RuntimeError("configuration")
    if settings.get("suite") == "reader" and not settings.get("workspace"):
        model = support_cases.Deterministic() if settings["deterministic"] else Ollama()
        if any(getattr(model, key) != settings[key] for key in ("model", "embedding", "context", "port")):
            raise RuntimeError("configuration")
        if not settings["deterministic"] and settings["view"] == "assist":
            settings["writer_digest"] = writer_digest(folder)
    return settings


def run(folder, progress, attempt):
    with exclusive(folder.parent), exclusive(folder):
        settings = load_config(folder)
        cases = settings["cases"] * settings["repeat"]
        suite = settings.get("suite", "mixed")
        private = settings.get("private_cases", {})
        prompts = private or (reader_trial.corpus_module(settings["corpus"]).cases() if suite == "reader" else
                  article_cases.prompts() if suite == "article" else
                  support_cases.questions(**settings["terms"]) if suite == "support" else questions(settings["brand"]))
        old = {row["index"]: row for row in entries(folder)}
        finished = {i: r["status"] for i, r in old.items() if r["status"] not in UNFINISHED}
        statuses = {i: row["status"] for i, row in old.items()}
        state = dict(id=folder.name, suite=suite, started=time(), total=len(cases), completed=len(finished),
                     evaluation_complete=False,
                     prior=len(finished), attempted=len(old), attempt=attempt, acknowledged=True)
        if suite == "reader":
            state.update(reader_version=settings["reader_version"], corpus=settings["corpus"])
        challenge = suite == "reader" and settings["corpus"] == "challenge"
        evaluator = reader_trial.corpus_module("challenge") if challenge else benchmark
        workspace = settings["workspace"]
        archive = folder / f"attempt-{attempt}"
        archive.mkdir()
        cancel = archive / "cancel"

        def checkpoint(stage, **fields):
            counts = Counter(statuses.values())
            if suite == "reader" and len(statuses) < len(cases):
                counts["SKIPPED"] += len(cases) - len(statuses)
            state.update(stage=stage, progress_at=time(), heartbeat_at=time(), counts=counts, **fields)
            save(archive / "state.json", state)
            # Publish terminal status only after all attempt files are durable.
            save(folder / "state.json", state)

        def heartbeat():
            state.update(heartbeat_at=time())
            save(folder / "state.json", state)
            if progress:
                print(compact(status(folder)), flush=True)

        send = None
        temperatures = set()
        snapshots = {}
        if suite == "reader":
            for row in old.values():
                if "trial" in row:
                    result = row["result"]
                    snapshots[result["edition"]["language"]] = result["trace"]["snapshot"]

        def invoke():
            nonlocal send
            if send is None:
                send = operation(folder, settings)
            return send(payload)

        try:
            checkpoint("connecting" if workspace else "preparing")
            for i, name in enumerate(cases):
                if i in finished:
                    continue
                case = prompts[name]
                prompt = case["question"] if isinstance(case, dict) else case
                row = dict(index=i, id=name, question=prompt, attempt=attempt)
                payload = reader_trial.inputs(case) if suite == "reader" else case
                checkpoint("waiting for workspace" if workspace else "running engine",
                           current=name, current_started=time(), attempted=max(len(old), i+1))
                start = monotonic()
                try:
                    result = bounded(invoke, cancel, heartbeat, settings.get("timeout", 600))
                    row["ms"] = round(1000 * (monotonic()-start), 1)
                    if suite == "reader":
                        reader_trial.verify_version(result, settings["reader_version"])
                        lang = case["language"]
                        snapshot = result["trace"]["snapshot"]
                        if snapshots.setdefault(lang, snapshot) != snapshot:
                            raise RuntimeError("changed_snapshot")
                        row["status"], row["reasons"] = evaluator.reader(case, result, settings["view"], bool(private))
                        if INTEGRITY_ERRORS.intersection(row["reasons"]):
                            raise RuntimeError("integrity")
                        if challenge:
                            row["assessment"] = evaluator.assessment(case, result, settings["view"], row["status"], row["reasons"])
                            row["writer_assessment"] = evaluator.writer_assessment(result)
                        digest = result["trace"].get("writer_digest")
                        if digest and not workspace and settings.get("writer_digest") is None:
                            save(folder / "writer.json", digest)
                            settings["writer_digest"] = digest
                        row["trial"] = sha256(json.dumps([payload, result["trace"]["snapshot"]],
                                                            sort_keys=True).encode()).hexdigest()
                        row["temperature"] = "repeat" if lang in temperatures else "first"
                        temperatures.add(lang)
                        row["result"] = {k: result[k] for k in (
                            "version", "edition", "classification", "notice", "claims", "sources",
                            "answer", "retrieval", "warnings", "trace") if k in result}
                    elif private:
                        row["status"], row["reasons"] = benchmark.evaluate(case, result)
                        ranked = result.get("trace", {}).get("candidates", [])
                        target = case.get("accepted", []) + case.get("alternatives", [])
                        if ranked and target:
                            row["ranks"] = [min((ranked.index(k)+1 for k in target if k in ranked), default=0)]
                    else:
                        row["status"], row["reasons"] = assess(name, result, workspace, suite)
                    if suite in ("support","article") and not workspace:
                        target = (article_cases if suite=="article" else support_cases).TARGETS[name].ids
                        ranked = result["ranked"]
                        row["ranks"] = [ranked.index(k)+1 if k in ranked else 0 for k in target]
                    if suite != "reader":
                        row["result"] = {key: result[key] for key in ("answer", "sources", "retrieval", "warnings", "trace") if key in result}
                except StopRun:
                    row.update(status="CANCELED", reasons=["cancel_requested"], ms=round(1000 * (monotonic()-start), 1))
                except (ValueError, OSError, KeyError, TypeError, RuntimeError, HTTPException) as exc:
                    reason = ("timeout" if isinstance(exc, TimeoutError) else
                              str(exc) if re.fullmatch(r"HTTP [0-9]{3}|contract|scope|evaluation_key|secret_echo|changed_snapshot|model_mismatch|edition|stale|reader_version", str(exc))
                              else "request_failed")
                    row.update(status="ERROR", reasons=row.get("reasons") or [reason], ms=round(1000 * (monotonic()-start), 1))
                save(archive / f"case-{i:06}.json", row)
                save(folder / f"case-{i:06}.json", row)
                statuses[i] = row["status"]
                if row["status"] == "CANCELED":
                    checkpoint("canceled", finished=time(), exit_code=2)
                    return 2
                if row["status"] == "ERROR":
                    if not recoverable(row, settings):
                        checkpoint("failed" if suite == "reader" else "interrupted",
                                   failure=row["reasons"][0], finished=time(), exit_code=2)
                        return 2
                else:
                    finished[i] = row["status"]
                checkpoint(state["stage"], completed=len(finished))
                if progress:
                    print(f"{folder.name} {state['attempted']}/{len(cases)} {name} {row['status']} {row['ms']} ms", flush=True)
            code = outcome(entries(folder))
            checkpoint("failed" if code in (1, 2) else "complete", finished=time(), exit_code=code,
                       evaluation_complete=True)
            return code
        except BaseException:
            checkpoint("interrupted", finished=time(), exit_code=2, failure="worker_interrupted")
            raise


def outcome(rows):
    values = {r["status"] for r in rows}
    if values & UNFINISHED or not values:
        return 2
    if "FAIL" in values:
        return 1
    return 0 if values == {"PASS"} else 3


def safe_metrics(data):
    output = {k: data[k] for k in COUNTS + TIMINGS if isinstance(data.get(k), (int, float))}
    if data.get("path") == "reader":
        # Preserve only known reason categories. Never relay arbitrary model strings.
        output.update(path="reader", pipeline="reader")
        for k, allowed in READER_CODES.items():
            if isinstance(data.get(k), str) and data[k] in allowed:
                output[k] = data[k]
        for k in ("generation_attempted", "generation_completed", "response_completed", "context_limited",
                  "budget_adjusted", "application_changed", "selection_withheld",
                  "outcome_claim_conflict"):
            if k in data:
                output[k] = bool(data[k])
        for k, pattern in (("prompt_version", r"edition-\d+"), ("generation_model", r"[\w.-]+(?::[\w.-]+)?")):
            if isinstance(data.get(k), str) and re.fullmatch(pattern, data[k]):
                output[k] = data[k]
        approved = RESPONSE_ERRORS | {"unsupported_rewrite", "unsupported", "malformed", "key"}
        output["rejection_reasons"] = {k: v for k, v in data.get("rejection_reasons", {}).items()
                                        if k in approved and isinstance(v, int)}
        if isinstance(data.get("rejected"), int):
            output["rejected"] = data["rejected"]
        return output
    for key in ("requested_categories", "primary_categories", "uncovered_categories", "complementary_categories"):
        if key in data:
            output[key] = [v for v in data[key] if v in ("hardware", "software", "prerequisite",
                                                        "method", "setting", "path", "network")]
    for key in ("context_limited", "response_completed", "generation_attempted", "generation_completed", "partial_context", "selection_completed", "reading_omitted"):
        if key in data or data.get("path") != "reader":
            output[key] = bool(data.get(key))
    for key in ("prompt_version", "response_issue", "documentary_fallback", "completion_reason", "pipeline", "style", "selection_outcome", "expansion", "intent", "generation_model", "embedding_model", "path", "fallback", "abstention", "semantic_failure", "safety_reason"):
        if re.fullmatch(r"[\w.-]+(?::[\w.-]+)?", str(data.get(key) or "")):
            output[key] = data[key]
    for key in ("rejection_reasons", "invalidation", "invalid_vectors", "batch_failures", "pdf_warnings", "rejected"):
        counts = data.get(key)
        if isinstance(counts, int):
            output[key] = counts
            continue
        output[key] = {reason: n for reason, n in (counts or {}).items()
                       if re.fullmatch("[a-z_]+", reason) and isinstance(n, int)}
    return output


def distribution(values):
    series = sorted(values)
    if not series:
        return {}
    return dict(n=len(series), mean=round(mean(series), 2), median=round(median(series), 2),
                p95=series[(95*len(series)-1)//100], maximum=series[-1])


def reader_latency(results):
    groups = {}
    for row in results:
        if "ms" not in row:
            continue
        status = row["status"]
        metrics = row["metrics"]
        kind = row.get("classification")
        if status in {"FAIL", "ERROR", "CANCELED"}:
            group = (kind if kind in ("invalid_generation", "provider_failure") else
                     "unnecessary_abstention" if "unnecessary_abstention" in row["reasons"] else "failure")
        elif kind in ("source", "safety_stop"):
            group = kind
        elif kind in ("unknown", "ambiguous", "conflict", "incomplete"):
            group = "withheld"
        else:
            group = "generated" if metrics.get("verified_claims") else kind
        labels = [group]
        if status in ("PASS", "REVIEW") and kind in ("procedure", "documentary", "explanation"):
            labels.append("writer" if metrics.get("generation_calls") else "no_writer")
            if metrics.get("citations"):
                labels.append("cited")
            if metrics.get("coverage") in ("partial", "qualified"):
                labels.append(metrics["coverage"])
            if metrics.get("recovered"):
                labels.append("recovered")
        for label in labels:
            key = row.get("temperature", "unknown") + "_" + label
            sample = groups.setdefault(key, {})
            sample.setdefault("elapsed_ms", []).append(row["ms"])
            for k in TIMINGS + ("prompt_eval_count", "eval_count", "request_bytes"):
                if k in metrics and (metrics.get("generation_calls") or k not in ("generation_ms", "request_bytes")):
                    sample.setdefault(k, []).append(metrics[k])
    return {group: {k: distribution(v) for k, v in s.items()} for group, s in groups.items()}


def comparison(path, *, reader=False):
    if path.is_dir():
        rows = entries(path)
    else:
        obj = json.loads(path.read_bytes().decode("utf-8-sig"))
        rows = obj if isinstance(obj, list) else obj["results"]
    previous = {}
    for row in rows:
        if reader:
            # Match the same occurrence, including errors. A saved summary or a
            # historical answer without a request and snapshot digest is not a pair.
            previous.setdefault(row["id"], []).append(row)
            continue
        duration = row.get("ms")
        if duration is None and isinstance(row.get("seconds"), (float, int)):
            duration = row["seconds"] * 1000
        item = previous.setdefault(row["id"], dict(times=[], outcomes=[], answers=[]))
        if isinstance(duration, (float, int)):
            item["times"].append(duration)
        verdict = row.get("status", row.get("acceptance"))
        if verdict in OUTCOMES:
            item["outcomes"].append(verdict)
        answer = (row.get("result") or row).get("answer")
        if answer:
            item["answers"].append(answer)
    return previous


def paired(row, prior):
    if (not prior or not row.get("trial") or prior.get("trial") != row["trial"]
            or prior.get("status") not in OUTCOMES or not prior.get("result")):
        return {"matched": False}
    old, new = prior["result"], row["result"]
    a, b = old["retrieval"], new["retrieval"]
    pair = {"matched": True, "prior": [prior["status"]]}
    if type(a.get("reader_version")) is int:
        pair["prior_reader_version"] = a["reader_version"]
    if a.get("generation_calls") and b.get("generation_calls"):
        comparable = (a.get("generation_model"), a.get("context"), old["trace"].get("writer_digest")) == (
            b.get("generation_model"), b.get("context"), new["trace"].get("writer_digest"))
        if not comparable:
            return {"matched": False, "provider_changed": True}
    if "source" not in (old["classification"], new["classification"]):
        pair["answer_changed"] = old["answer"] != new["answer"]
    if (row.get("temperature") == prior.get("temperature") and prior["status"] in ("PASS", "REVIEW")
            and row["status"] in ("PASS", "REVIEW") and old["classification"] == new["classification"]
            and a.get("generation_calls") == b.get("generation_calls")):
        pair["delta_ms"] = round(row["ms"] - prior["ms"], 1)
    return pair


def safe_display(text):
    """Escape terminal controls and direction overrides, preserving real Unicode."""
    return "".join(json.dumps(c)[1:-1] if unicodedata.category(c) in {"Cc", "Cf", "Cs"} else c
                   for c in text)


def report(folder, args):
    rows = {row["index"]: row for row in entries(folder)}
    settings = json.loads((folder / "config.json").read_bytes())
    reader = settings.get("suite") == "reader"
    previous = comparison(args.compare, reader=reader) if args.compare else {}
    occurrences = Counter()
    results = []
    for i, name in enumerate(settings["cases"] * settings["repeat"]):
        if args.action == "results" and args.case and name not in args.case:
            continue
        occurrence = occurrences[name]
        occurrences[name] += 1
        row = rows.get(i)
        if row is None:
            results.append(dict(id=name, status="SKIPPED"))
            continue
        view = dict(id=name, status=row["status"], ms=row["ms"], reasons=row["reasons"],
                    metrics=safe_metrics(row.get("result", {}).get("retrieval", {})))
        if reader:
            view.update(temperature=row.get("temperature", "unknown"),
                        classification=row.get("result", {}).get("classification", "error"))
            if settings.get("corpus") == "challenge":
                view.update(assessment=row.get("assessment", "technical_error"),
                            writer_assessment=row.get("writer_assessment", "unavailable"))
            if args.compare:
                earlier = previous.get(name, [])
                view.update(paired(row, earlier[occurrence] if occurrence < len(earlier) else None))
        if "ranks" in row:
            view["ranks"] = row["ranks"]
        if not reader and name in previous:
            prior = previous[name]
            if prior["times"]:
                view["delta_ms"] = round(row["ms"] - mean(prior["times"]), 1)
            view["prior"] = sorted(set(prior["outcomes"]))
            if prior["answers"] and row.get("result"):
                view["answer_changed"] = row["result"]["answer"] not in prior["answers"]
        if args.private:
            view.update(question=row["question"], result=row.get("result"))
        results.append(view)
    counts = Counter(r["status"] for r in results)
    attempted = len(results) - counts["SKIPPED"]
    completed = attempted - counts["ERROR"] - counts["CANCELED"]
    timings = sorted(r["ms"] for r in results if r["status"] not in UNFINISHED)
    latency = (dict(mean=round(mean(timings), 1), p95=timings[(95*len(timings)-1)//100],
                    maximum=timings[-1]) if timings else {})
    ranks = [r["ranks"] for r in results if "ranks" in r]
    ranking = {}
    if ranks:
        top = [[n for n in row if 0 < n <= 5] for row in ranks]
        ranking = dict(hit5=sum(bool(row) for row in top), cases=len(top),
                       recall5=round(mean(len(hits)/len(targets) for hits, targets in zip(top, ranks)), 4),
                       mrr5=round(mean(1/min(hits) if hits else 0 for hits in top), 4),
                       all_in_pool=sum(all(row) for row in ranks))
    mode = "review" if settings["workspace"] else "deterministic" if settings.get("deterministic") else "synthetic"
    suite = settings.get("suite", "mixed")
    answered = [r for r in results if r["status"] in ("PASS","REVIEW") and r["metrics"].get("citations")]
    warm = [r for r in answered if r["metrics"].get("passage_calls") == 0]
    stages = {}
    for key in TIMINGS:
        values = sorted(r["metrics"][key] for r in warm if key in r["metrics"])
        if values:
            stages[key] = dict(mean=round(mean(values),2), p95=values[(95*len(values)-1)//100])
    cold = [r for r in answered if r["metrics"].get("passage_calls",0) > 0]
    latency.update(warm_answers=len(warm), cold_answers=len(cold))
    for label, group in (("abstain", [r for r in results if r["status"]=="ABSTAIN"]), ("warm",warm),
                         ("cold",cold)):
        if group:
            latency[label+"_mean"] = round(mean(r["ms"] for r in group),2)
    primary = [r for r in results if "ranks" in r and r["metrics"].get("primary_rank")]
    if primary:
        ranking.update(primary_hits=sum(r["metrics"]["primary_rank"] in r["ranks"] for r in primary),
                       primary_cases=len(primary))
    extra = {}
    if suite == "reader":
        stages = {}
        latency = reader_latency(results)
        state = status(folder)
        extra = dict(view=settings["view"], semantic="REVIEW", stage=state["stage"],
                     reader_version=settings.get("reader_version", "edition-2"),
                     observed_reader_versions=sorted({r["metrics"]["reader_version"] for r in results
                                                      if "reader_version" in r.get("metrics", {})}),
                     corpus=settings.get("corpus", "private" if settings.get("workspace") else "original"),
                     evaluation_complete=state.get("evaluation_complete"), exit_code=state.get("exit_code"))
        if settings.get("corpus") == "challenge":
            extra.update(assessments=Counter(r["assessment"] for r in results if "assessment" in r),
                         writer_assessments=Counter(r["writer_assessment"] for r in results if "writer_assessment" in r))
        if args.compare:
            extra["matched"] = sum(1 for r in results if r.get("matched"))
    details = dict(**extra, id=folder.name, warm_stages_ms=stages, commit=settings["commit"], python=settings["python"],
                   latency_ms=latency, attempted=attempted, completed=completed,
                   mode=mode, suite=suite, retrieval=ranking, outcomes=counts, results=results)
    if args.utf8_report:
        if args.json or args.private:
            name = "private.json" if args.private else "summary.json"
            write_utf8(folder / name, safe_display(json.dumps(details, ensure_ascii=False)) + "\n")
        else:
            name = "summary.txt"
            lines = [compact(status(folder)), f"{settings['commit'][:12]} {mode} {extra.get('view', '')} {dict(counts)}"]
            if suite == "reader":
                lines.append(f"{extra['view']} {extra['corpus']} {extra['reader_version']} observed={extra['observed_reader_versions']}")
                if "matched" in extra:
                    lines.append(f"matched={extra['matched']}/{len(results)}")
                for name_field in ("assessments", "writer_assessments"):
                    if name_field in extra:
                        lines.append(f"{name_field} {dict(extra[name_field])}")
                counters = Counter()
                for r in results:
                    d = r.get("metrics", {})
                    for key in ("generation_calls", "invalid_reference", "outcome_claim_conflict",
                                "unsupported_rewrite", "exact", "verified_claims", "recovered", "reconciliations",
                                "budget_adjusted", "selection_withheld", "citations"):
                        counters[key] += d.get(key, 0)
                lines.append(" ".join(f"{k}={v}" for k, v in counters.items()))
                for field in ("coverage", "preflight", "limitation", "response_issue", "relevance_reason"):
                    values = Counter(r["metrics"][field] for r in results if field in r.get("metrics", {}))
                    if values:
                        lines.append(field + " " + " ".join(f"{k}={v}" for k, v in values.items()))
            write_utf8(folder / name, "\n".join(safe_display(line) for line in lines) + "\n")
        # A private file never echoes private material to the terminal.
        print(json.dumps({"id": folder.name, "saved": name}))
        return outcome(results)
    if args.json or args.private:
        print(json.dumps(details))
    else:
        print(folder.name, settings["commit"][:12], mode, suite, dict(counts), f"attempted={attempted} completed={completed}")
        if ranking:
            print("Retrieval", " ".join(f"{k}={v}" for k,v in ranking.items()))
        if suite == "reader":
            print(settings["view"], extra["corpus"], extra["reader_version"], extra["stage"], "Usefulness awaits review")
            for label, values in latency.items():
                print(label, "ms", values["elapsed_ms"])
        elif latency:
            print("ms", " ".join(f"{k}={v}" for k, v in latency.items()))
        for r in results:
            d = r.get("metrics", {})
            delta = f" delta {r['delta_ms']:+}ms" if "delta_ms" in r else ""
            if r.get("prior"):
                delta += " was " + "/".join(r["prior"])
            if "answer_changed" in r:
                delta += " changed" if r["answer_changed"] else " unchanged"
            if suite == "reader":
                print(r["id"], r["status"], r.get("classification", ""), str(r.get("ms", "-")) + "ms" + delta,
                      " ".join(r.get("reasons", [])))
                continue
            print(r["id"], r["status"], str(r.get("ms", "-"))+"ms", d.get("path", "-"),
                  d.get("generation_model", "-") if d.get("generation_completed") else "no verified call",
                  "miss", str(d.get("cache_misses", "-")) + delta)
    return outcome(results)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["search"]:
        from tools import search_trial
        return search_trial.main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "resume", "status", "results", "index", "cancel"))
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--id")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--workspace", type=int)
    mode.add_argument("--ollama", action="store_true")
    mode.add_argument("--deterministic", action="store_true")
    parser.add_argument("--suite", choices=("mixed", "support", "article", "reader"), default="mixed")
    parser.add_argument("--view", choices=("source", "assist"))
    parser.add_argument("--reader-version", choices=reader_trial.VERSIONS,
                        help="Reader implementation for this trial, defaults to KNOWLEDGE_READER_VERSION or edition-2")
    parser.add_argument("--corpus", choices=("original", "challenge"),
                        help="Fictional reader cases for direct trials, defaults to original")
    parser.add_argument("--timeout", type=int, default=600, help="Per-case deadline in seconds")
    parser.add_argument("--worker", help=argparse.SUPPRESS)
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--case", action="append")
    parser.add_argument("--pipeline", choices=("article","legacy"))
    parser.add_argument("--style", choices=("structured","natural"), default="structured")
    parser.add_argument("--expand", action="store_true")
    parser.add_argument("--continue-on-case-error", action="store_true",
                        help="Continue direct benchmarks after rejected model responses")
    parser.add_argument("--capture-proposals", action="store_true",
                        help="Save parsed proposals in direct fictional reader assist runs only")
    parser.add_argument("--utf8-report", action="store_true",
                        help="Write results in the run folder as summary.txt, summary.json or private.json")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--control", choices=("start","status","inspect","pause","cancel","resume","retry"), default="status")
    parser.add_argument("--language", choices=("en-US","zh-CN"), default="en-US")
    for key in ("brand", "model", "receiver", "laptop", "meeting"):
        parser.add_argument("--" + key)
    parser.add_argument("--watch", action="store_true", help="Repeat status every five seconds until terminal")
    parser.add_argument("--detach", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--private", action="store_true")
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args(argv)
    if (args.reader_version or args.corpus) and (args.action != "start" or args.suite != "reader"):
        parser.error("Select --reader-version and --corpus only on start --suite reader.")
    if args.corpus and (args.workspace or args.benchmark):
        parser.error("--corpus selects direct fictional reader trials only.")
    if args.capture_proposals and (args.action != "start" or args.suite != "reader" or args.view != "assist"
                                   or args.workspace or args.benchmark):
        parser.error("--capture-proposals requires a direct fictional reader assist run.")
    if args.utf8_report and args.action != "results":
        parser.error("Use --utf8-report with saved results only.")
    if args.watch and (args.action != "status" or args.json):
        parser.error("--watch is for text status output only")
    if args.action == "resume" and (args.workspace or args.ollama or args.deterministic
            or args.benchmark or args.case or args.view or args.repeat != 1 or args.timeout != 600
            or args.suite != "mixed" or args.pipeline or args.expand or args.style != "structured"):
        parser.error("Resume uses the saved configuration. Provide only --root, --id, --detach or --json.")
    if args.action == "index":
        try:
            index_client.control(args.control, args.language)
            return 0
        except (OSError, KeyError, ValueError, HTTPException):
            print('{"error":"index_unavailable"}')
            return 2
    if args.continue_on_case_error and (args.action != "start" or args.workspace):
        parser.error("Use --continue-on-case-error when starting a direct benchmark.")
    if args.private and args.action != "results":
        parser.error("Use --private only with results")
    root = args.root.resolve()
    if root.is_relative_to(ROOT) or not 1 <= args.repeat <= 100:
        parser.error("Choose a private directory outside the checkout and valid settings.")
    if args.worker and (args.action != "resume" or args.detach or not re.fullmatch("[a-f0-9]{32}", args.worker)):
        parser.error("Invalid worker ID")
    if args.action == "start":
        if bool(args.view) != (args.suite == "reader") or not 1 <= args.timeout <= 3600:
            parser.error("Choose --view source or assist with --suite reader and a timeout of 1..3600.")
        if args.suite == "reader" and (args.pipeline or args.style != "structured" or args.expand):
            parser.error("Reader trials use a pinned edition.")
        if args.workspace and (args.pipeline or args.style != "structured" or args.expand):
            parser.error("Configure the pipeline, expansion and style on the isolated service.")
        if args.id or not (args.workspace or args.ollama or args.deterministic) or args.workspace and not 0 < args.workspace < 65536:
            parser.error("Choose --ollama or --workspace PORT. Start allocates the run ID.")
        for key in ("brand", "model", "receiver", "laptop", "meeting"):
            word = getattr(args, key)
            if word and (not args.workspace or len(word) > 80 or not word.isprintable()
                         or args.suite != "support" and key != "brand"):
                parser.error("Use custom terminology only with a corresponding workspace suite.")
        if not args.benchmark and args.suite == "mixed" and any(name not in questions() for name in args.case or []):
            parser.error("Choose --suite support for additional questions.")
    elif not re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{8}", args.id or ""):
        parser.error("Supply the run ID.")
    folder = root / (args.id or datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S-") + secrets.token_hex(4))
    if folder.is_symlink():
        parser.error("Use a local run folder.")
    try:
        if args.action in ("status", "cancel"):
            value = status(folder)
            if args.action == "cancel":
                if value["stage"] in TERMINAL | {"ready"}:
                    raise RuntimeError("inactive")
                save(folder / ("attempt-" + value["attempt"]) / "cancel", True)
                value["stage"] = "cancel_requested"
            if args.watch:
                while value["stage"] not in TERMINAL | {"ready"}:
                    print(compact(value), flush=True)
                    sleep(5)
                    value = status(folder)
                print(compact(value), flush=True)
                return value.get("exit_code", 2)
            print(json.dumps(value) if args.json else compact(value))
            return 0
        if args.action == "results":
            return report(folder, args)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with exclusive(root):
            if args.action == "start":
                settings = config(args)
                folder.mkdir(mode=0o700)
                save(folder / "config.json", settings)
                digest = sha256((folder / "config.json").read_bytes()).hexdigest()
                (folder / "config.sha256").write_text(digest, encoding="ascii")
                save(folder / "state.json", dict(id=folder.name, stage="ready", started=time(),
                                                 total=len(settings["cases"])*args.repeat, attempted=0, completed=0))
            else:
                load_config(folder)
        attempt = args.worker or uuid4().hex
        if args.detach:
            options = (dict(creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
                       if os.name == "nt" else dict(start_new_session=True))
            child = subprocess.Popen([sys.executable, "-B", str(Path(__file__).resolve()), "resume", "--root", str(root),
                                      "--worker", attempt, "--id", folder.name],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, close_fds=True, **options)
            deadline = monotonic() + 15
            while monotonic() < deadline:
                state = json.loads((folder / "state.json").read_bytes())
                if state.get("attempt") == attempt and state.get("acknowledged"):
                    print(json.dumps(dict(id=folder.name, acknowledged=True, stage=state["stage"], attempt=attempt))
                          if args.json else f"{folder.name} acknowledged {state['stage']}")
                    return 0 if state["stage"] not in {"failed","interrupted","canceled"} else state["exit_code"]
                if child.poll() is not None:
                    break
                sleep(.1)
            print(json.dumps(dict(id=folder.name, error="worker_unacknowledged")))
            return 2
        if not (args.json or args.private or args.worker):
            print(folder.name, flush=True)
        code = run(folder, not (args.json or args.private or args.worker), attempt)
        if args.worker:
            return code
        reported = report(folder, args)
        return code or reported
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        reason = str(exc) if str(exc) in ("busy", "revision", "inactive", "configuration") else "run_unavailable"
        print(json.dumps({"error":reason}) if args.json or args.private else reason)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
