"""Durable, opt-in Chat acceptance. Only --private prints source material."""
import argparse
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from http.client import HTTPException
from pathlib import Path
import re
import secrets
from statistics import mean
import subprocess
import sys
from time import sleep, time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from local_knowledge import Engine
from local_knowledge.__main__ import Ollama
from tools.kbforge_chat_acceptance import Form, request, review_token
from tools import support_cases, article_cases, benchmark, index_client
from tools.manual_cases import evaluate, manuals, questions

OUTCOMES = {"PASS", "FAIL", "ABSTAIN", "REVIEW", "ERROR", "SKIPPED"}
DEFAULT_ROOT = Path(os.getenv("LOCALAPPDATA", Path.home())) / "KBForgeChatPilot" / "runs"
TIMINGS = ("coverage_ms", "recovery_ms", "expansion_ms", "selection_ms", "total_ms", "retrieval_ms", "semantic_ms", "extraction_ms", "revalidation_ms", "generation_ms", "preparation_ms")
COUNTS = ("original_selection_count", "complementary_considered", "complementary_accepted",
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


def save(path, value):
    """Use same-volume replace so an SSH interruption cannot truncate a result."""
    temp = path.with_name(uuid4().hex + ".tmp")
    try:
        with temp.open("x", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False)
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
    names = private or (article_cases.prompts() if args.suite == "article" else
                       support_cases.questions() if args.suite == "support" else questions())
    if not set(args.case or []) <= set(names):
        raise ValueError()
    return dict(private_cases=private, trace=args.trace, continue_on_case_error=args.continue_on_case_error,
                pipeline=args.pipeline or ("article" if args.suite=="article" else "legacy"),
                style=args.style, expand=args.expand, suite=args.suite, deterministic=args.deterministic, terms=terms, commit=revision(), python=sys.version.split()[0], workspace=args.workspace,
                brand=args.brand or "Oriole", cases=args.case or list(names), repeat=args.repeat,
                model=None if args.workspace else provider.model,
                embedding=None if args.workspace else provider.embedding,
                context=None if args.workspace else provider.context,
                port=None if args.workspace else provider.port)


def operation(folder, settings):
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


def status(folder):
    state = json.loads((folder / "state.json").read_bytes())
    state["elapsed_s"] = round(max(0, (state.get("finished") or time()) - state["started"]), 1)
    if state["stage"] not in ("complete", "interrupted", "ready"):
        try:
            with exclusive(folder.parent):
                state["stage"] = "interrupted"
        except RuntimeError:
            pass
    return state


def run(folder, progress):
    with exclusive(folder.parent):
        settings = json.loads((folder / "config.json").read_bytes())
        if settings["commit"] != revision():
            raise RuntimeError("revision")
        cases = settings["cases"] * settings["repeat"]
        suite = settings.get("suite", "mixed")
        private = settings.get("private_cases", {})
        prompts = article_cases.prompts() if suite == "article" else support_cases.questions(**settings["terms"]) if suite == "support" else questions(settings["brand"])
        old = {row["index"]: row for row in entries(folder)}
        completed = sum(r["status"] not in ("ERROR", "SKIPPED") for r in old.values())
        state = dict(id=folder.name, started=time(), total=len(cases), completed=completed, attempted=len(old))
        workspace = settings["workspace"]

        def checkpoint(stage, **fields):
            state.update(stage=stage, **fields)
            save(folder / "state.json", state)

        send = None
        try:
            checkpoint("connecting" if workspace else "loading models")
            for i, name in enumerate(cases):
                if i in old and old[i]["status"] not in ("ERROR", "SKIPPED"):
                    continue
                prompt = private[name]["question"] if private else prompts[name]
                row = dict(index=i, id=name, question=prompt)
                start = time()
                try:
                    if send is None:
                        send = operation(folder, settings)
                    checkpoint("waiting for workspace" if workspace else "running engine",
                               current=name, current_started=time(), attempted=max(len(old), i+1))
                    start = time()
                    result = send(private[name] if private else prompt)
                    row["ms"] = round(1000 * (time()-start), 1)
                    if private:
                        row["status"], row["reasons"] = benchmark.evaluate(private[name], result)
                        ranked = result.get("trace", {}).get("candidates", [])
                        target = private[name].get("accepted", []) + private[name].get("alternatives", [])
                        if ranked and target:
                            row["ranks"] = [min((ranked.index(k)+1 for k in target if k in ranked), default=0)]
                    else:
                        row["status"], row["reasons"] = assess(name, result, workspace, suite)
                    if suite in ("support","article") and not workspace:
                        target = (article_cases if suite=="article" else support_cases).TARGETS[name].ids
                        ranked = result["ranked"]
                        row["ranks"] = [ranked.index(k)+1 if k in ranked else 0 for k in target]
                    row["result"] = {key: result[key] for key in ("answer", "sources", "retrieval", "warnings", "trace") if key in result}
                except (ValueError, OSError, KeyError, TypeError, RuntimeError, HTTPException):
                    row.update(status="ERROR", reasons=["request_failed"], ms=round(1000 * (time()-start), 1))
                save(folder / f"case-{i:06}.json", row)
                if row["status"] == "ERROR":
                    metrics = row.get("result", {}).get("retrieval", {})
                    # Only a completed model response rejected by the parser
                    # is case-local. Never continue on service or auth errors.
                    if not (settings.get("continue_on_case_error") and not workspace
                            and metrics.get("response_completed") and metrics.get("response_issue") in
                            {"empty_text", "empty_array", "empty_object", "empty_claims",
                             "malformed_json", "invalid_structure", "invalid_reference"}):
                        checkpoint("interrupted", finished=time())
                        return 2
                else:
                    completed += 1
                checkpoint(state["stage"], completed=completed)
                if progress:
                    print(f"{folder.name} {state['attempted']}/{len(cases)} {name} {row['status']} {row['ms']} ms", flush=True)
            checkpoint("complete", finished=time())
        except BaseException:
            checkpoint("interrupted", finished=time())
            raise
    return outcome(entries(folder))


def outcome(rows):
    values = {r["status"] for r in rows}
    if "ERROR" in values or "SKIPPED" in values:
        return 2
    if "FAIL" in values:
        return 1
    return 0 if values == {"PASS"} else 3


def safe_metrics(data):
    output = {k: data[k] for k in COUNTS + TIMINGS if isinstance(data.get(k), (int, float))}
    for key in ("requested_categories", "primary_categories", "uncovered_categories", "complementary_categories"):
        if key in data:
            output[key] = [v for v in data[key] if v in ("hardware", "software", "prerequisite",
                                                        "method", "setting", "path", "network")]
    for key in ("response_completed", "generation_attempted", "generation_completed", "partial_context", "selection_completed", "reading_omitted"):
        output[key] = bool(data.get(key))
    for key in ("response_issue", "documentary_fallback", "completion_reason", "pipeline", "style", "selection_outcome", "expansion", "intent", "generation_model", "embedding_model", "path", "fallback", "abstention", "semantic_failure", "safety_reason"):
        if re.fullmatch(r"[\w.-]+(?::[\w.-]+)?", str(data.get(key) or "")):
            output[key] = data[key]
    for key in ("invalidation", "invalid_vectors", "batch_failures", "pdf_warnings", "rejected"):
        output[key] = {reason: n for reason, n in data.get(key, {}).items()
                       if re.fullmatch("[a-z_]+", reason) and isinstance(n, int)}
    return output


def comparison(path):
    if path.is_dir():
        rows = entries(path)
    else:
        obj = json.loads(path.read_bytes().decode("utf-8-sig"))
        rows = obj if isinstance(obj, list) else obj["results"]
    previous = {}
    for row in rows:
        duration = row.get("ms")
        if duration is None and isinstance(row.get("seconds"), (float, int)):
            duration = row["seconds"] * 1000
        item = previous.setdefault(row["id"], dict(times=[], outcomes=[], answers=[]))
        if isinstance(duration, (float, int)):
            item["times"].append(duration)
        verdict = row.get("status", row.get("acceptance"))
        if verdict in OUTCOMES:
            item["outcomes"].append(verdict)
        answer = row.get("result", row).get("answer")
        if answer:
            item["answers"].append(answer)
    return previous


def report(folder, args):
    rows = {row["index"]: row for row in entries(folder)}
    settings = json.loads((folder / "config.json").read_bytes())
    previous = comparison(args.compare) if args.compare else {}
    results = []
    for i, name in enumerate(settings["cases"] * settings["repeat"]):
        if args.action == "results" and args.case and name not in args.case:
            continue
        row = rows.get(i)
        if row is None:
            results.append(dict(id=name, status="SKIPPED"))
            continue
        view = dict(id=name, status=row["status"], ms=row["ms"], reasons=row["reasons"],
                    metrics=safe_metrics(row.get("result", {}).get("retrieval", {})))
        if "ranks" in row:
            view["ranks"] = row["ranks"]
        if name in previous:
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
    completed = attempted - counts["ERROR"]
    timings = sorted(r["ms"] for r in results if r["status"] not in ("SKIPPED", "ERROR"))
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
    if args.json or args.private:
        print(json.dumps(dict(id=folder.name, warm_stages_ms=stages, commit=settings["commit"], python=settings["python"],
                              latency_ms=latency, attempted=attempted, completed=completed,
                              mode=mode, suite=suite, retrieval=ranking,
                              outcomes=counts, results=results)))
    else:
        print(folder.name, settings["commit"][:12], mode, suite, dict(counts), f"attempted={attempted} completed={completed}")
        if ranking:
            print("Retrieval", " ".join(f"{k}={v}" for k,v in ranking.items()))
        if latency:
            print("ms", " ".join(f"{k}={v}" for k, v in latency.items()))
        for r in results:
            d = r.get("metrics", {})
            delta = f" delta {r['delta_ms']:+}ms" if "delta_ms" in r else ""
            if r.get("prior"):
                delta += " was " + "/".join(r["prior"])
            if "answer_changed" in r:
                delta += " changed" if r["answer_changed"] else " unchanged"
            print(r["id"], r["status"], str(r.get("ms", "-"))+"ms", d.get("path", "-"),
                  d.get("generation_model", "-") if d.get("generation_completed") else "no verified call",
                  "miss", str(d.get("cache_misses", "-")) + delta)
    return outcome(results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("start", "resume", "status", "results", "index"))
    parser.add_argument("--root", type=Path, default=DEFAULT_ROOT)
    parser.add_argument("--id")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--workspace", type=int)
    mode.add_argument("--ollama", action="store_true")
    mode.add_argument("--deterministic", action="store_true")
    parser.add_argument("--suite", choices=("mixed", "support", "article"), default="mixed")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--case", action="append")
    parser.add_argument("--pipeline", choices=("article","legacy"))
    parser.add_argument("--style", choices=("structured","natural"), default="structured")
    parser.add_argument("--expand", action="store_true")
    parser.add_argument("--continue-on-case-error", action="store_true",
                        help="Continue direct benchmarks after rejected model responses")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--control", choices=("start","status","inspect","pause","cancel","resume","retry"), default="status")
    parser.add_argument("--language", choices=("en-US","zh-CN"), default="en-US")
    for key in ("brand", "model", "receiver", "laptop", "meeting"):
        parser.add_argument("--" + key)
    parser.add_argument("--detach", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--private", action="store_true")
    parser.add_argument("--compare", type=Path)
    args = parser.parse_args(argv)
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
    if args.action == "start":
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
        if args.action == "status":
            value = status(folder)
            print(json.dumps(value) if args.json else
                  f"{folder.name} {value['stage']} {value.get('current','')} attempted={value.get('attempted',0)} completed={value['completed']}/{value['total']} {value['elapsed_s']}s")
            return 0
        if args.action == "results":
            return report(folder, args)
        root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with exclusive(root):
            if args.action == "start":
                folder.mkdir(mode=0o700)
                settings = config(args)
                save(folder / "config.json", settings)
                save(folder / "state.json", dict(id=folder.name, stage="ready", started=time(),
                                                 total=len(settings["cases"])*args.repeat, attempted=0, completed=0))
            elif not folder.is_dir():
                raise ValueError()
        if args.detach:
            options = (dict(creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
                       if os.name == "nt" else dict(start_new_session=True))
            subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "resume", "--root", str(root),
                              "--id", folder.name], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, close_fds=True, **options)
            print(json.dumps({"id":folder.name}) if args.json else folder.name)
            return 0
        if not (args.json or args.private):
            print(folder.name, flush=True)
        run(folder, not (args.json or args.private))
        return report(folder, args)
    except (RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:
        reason = str(exc) if str(exc) in ("busy", "revision") else "run_unavailable"
        print(json.dumps({"error":reason}) if args.json or args.private else reason)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
