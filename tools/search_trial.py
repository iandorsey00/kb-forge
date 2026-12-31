"""Step 104 isolated, resumable search evaluation. Default reporting omits source material."""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep, time
from types import SimpleNamespace
from urllib.parse import parse_qs
from uuid import uuid4

from kbforge.app import Handler
from kbforge.chat_feed import pdf_digest
from kbforge.repository import Repository, initialize_collection
from kbforge import workspace_search
from local_knowledge import Engine
from local_knowledge.__main__ import Ollama
from local_knowledge.diagnostics import metrics
from local_knowledge.search import SearchRequest, search, tokens
from tools import search_cases


class Deterministic:
    """Fixed token hashing for plumbing and timing, with no learned semantics."""
    def embedding_identity(self):
        return "test-token-hash-v1"

    def embed(self, texts):
        vectors = []
        for text in texts:
            buckets = [0.] * 256
            for token in set(tokens(text)):
                buckets[sha256(token.encode()).digest()[0]] += 1
            if not any(buckets):
                buckets[0] = 1
            vectors.append(buckets)
        return vectors


def load_cases(file, checkout):
    if file is None:
        return search_cases.definitions()[1]
    file = file.resolve()
    if file.is_relative_to(checkout) or file.stat().st_size > 2 << 20:
        raise ValueError("Choose a small benchmark outside the checkout.")
    raw = file.read_text(encoding="utf-8-sig")
    values = ([json.loads(line) for line in raw.splitlines() if line.strip()]
              if file.suffix.lower() == ".jsonl" else json.loads(raw))
    if not isinstance(values, list) or not 1 <= len(values) <= 500:
        raise ValueError("Invalid benchmark")
    rows = []
    for i, value in enumerate(values, 1):
        question = value["question"]
        language = value.get("language", "")
        SearchRequest(question, language)
        rows.append(dict(value, name=f"case-{i:03d}"))
    return rows


def catalog(repo, request):
    html = []
    mock = SimpleNamespace(repo=repo, page=lambda _title, markup: html.append(markup), form_token=lambda: "")
    Handler.catalog(mock, dict(q=request.query, language=request.language, group="none", status="published"))
    return [dict(id=parse_qs(query.replace("&amp;", "&"))["id"][0],
                 language=parse_qs(query.replace("&amp;", "&"))["language"][0], passages=[])
            for query in re.findall(r'href="/article\?([^"]+)"', html[0])]


def project(result):
    rows = []
    for group in result["results"]:
        edition = group["edition"]
        rows.append({k: edition[k] for k in ("id", "language", "revision", "status", "products")} |
                    {"applicability": group["applicability"], "passages": group["passages"]})
    return rows


def assess(case, rows, authorized, *, locations):
    leaks = sum((r["id"], r["language"]) not in authorized or
                ("status" in r and r["status"] != authorized.get((r["id"], r["language"])))
                for r in rows)
    target = case.get("article")
    accepted = {target} if target else set(case.get("accepted", []))
    matched = next(((n, r) for n, r in enumerate(rows, 1) if r["id"] in accepted and
                    (not case.get("language") or r["language"] == case["language"])), (None, None))
    rank, edition = matched
    expected = {k: case[k] for k in ("heading", "excerpt", "position", "page") if k in case}
    location = bool(rank and rank <= 5 and any(
        all(((-p.get("position", 0) if k == "page" else p.get(k)) == v) for k, v in expected.items())
        for p in edition["passages"][:5])) if locations and expected else None
    identity = all(edition and edition.get(k) == case[k] for k in ("revision", "status", "applicability") if k in case)
    checks = dict(rank=rank, judged_source=bool(accepted), section=location,
                  unauthorized=leaks, empty=(not rows) if case.get("empty") else None,
                  identity=identity if locations else None)
    if (leaks or checks["empty"] is False or accepted and (rank is None or rank > 5)
            or locations and (not identity or location is False)):
        outcome = "FAIL"
    else:
        outcome = "PASS" if case.get("empty") or expected and locations else "REVIEW"
    return dict(checks, outcome=outcome)


def summarize(rows, distribution):
    result = {}
    for arm in sorted({row["arm"] for row in rows}):
        group = [r for r in rows if r["arm"] == arm]
        judged = [r["rank"] for r in group if r["judged_source"]]
        sections = [r["section"] for r in group if r["section"] is not None]
        empties = [r["empty"] for r in group if r["empty"] is not None]
        result[arm] = dict(
            cases=len(group), outcomes=Counter(r["outcome"] for r in group), required=len(judged),
            recall={rank: round(sum(r is not None and r <= rank for r in judged) / len(judged), 4)
                    for rank in (1, 3, 5)} if judged else None,
            mrr=round(sum(1 / rank for rank in judged if rank) / len(judged), 4) if judged else None,
            sections=[sum(sections), len(sections)] if sections else None,
            empty=[sum(empties), len(empties)], unauthorized=sum(r["unauthorized"] for r in group),
            timed={phase: distribution([r["ms"] for r in group if r["temperature"] == phase])
                   for phase in ("cold", "warm")},
            calls={k: sum(r["timings"].get(k, 0) for r in group) for k in
                   ("query_calls", "passage_calls", "generation_calls", "selection_calls", "expansion_calls", "summary_calls")},
        )
    return result


def comparison(arm, request, repo, editions, engine, legacy_cache, cancel):
    if arm == "catalog":
        return catalog(repo, request), {}
    if arm == "existing":
        language = request.language or repo.config["languages"][0]
        diagnostics = metrics()
        docs = [d for d in editions if d["language"] == language]
        result = engine.ask("review", docs, language, request.query, search=True, diagnostics=diagnostics,
                            cancelled=cancel)
        return [dict(r, passages=[]) for r in result["sources"]], result["retrieval"]
    if arm == "unavailable":
        # Deterministic offline provider failure, through the hybrid fallback path.
        class Unavailable:
            def embedding_identity(self):
                raise OSError()

        engine = Engine(Unavailable(), pipeline="legacy")
    found = search(request, editions, engine if arm in ("hybrid", "unavailable") else None,
                   legacy_cache=legacy_cache, collection=str(repo.root), cancelled=cancel)
    return project(found), dict(found["timings"], mode=found["mode"])


def run(folder, settings, state, save, pilot):
    cancel_file = folder / ("cancel-" + state["attempt"])
    checks = folder / "checks"
    checks.mkdir(exist_ok=True, mode=0o700)
    cases = settings["cases"]
    arms = settings["arms"]
    state["total"] = len(cases) * len(arms) * settings["repeat"]
    state["completed"] = len(list(checks.glob("*.json")))
    state["stage"] = "preparing"

    def update(stage=None):
        if stage:
            state.update(stage=stage, progress_at=time())
        state["heartbeat_at"] = time()
        save(folder / "state.json", state)

    def bounded(func):
        return pilot.bounded(func, cancel_file, update, settings["timeout"])

    update("preparing")
    with TemporaryDirectory(dir=folder) as work:
        if settings["collection"]:
            repo = Repository(settings["collection"])
        else:
            root = Path(work) / "fictional"
            initialize_collection(root, "Fictional search evaluation", "LAB", 4, "en-US")
            config = Repository(root).config
            config["languages"] = ["en-US", "zh-CN"]
            from kbforge.repository import write_json
            write_json(root / "kbforge.yaml", config)
            repo = Repository(root)
            search_cases.fixture(repo, settings["distractors"])
        provider = Ollama() if settings["provider"] == "ollama" else Deterministic()
        provider_id = "lexical"
        if settings["provider"] == "ollama" and "hybrid" in arms:
            provider_id = bounded(provider.embedding_identity)
        index = workspace_search.WorkspaceIndex()
        engine = Engine(provider, pipeline="legacy", expand=False)
        baseline = Engine(provider, pipeline="legacy", expand=False)
        drafts = settings["drafts"]
        if settings["ocr"]:
            os.environ["KBFORGE_CHAT_OCR"] = settings["ocr"]

        def snapshot():
            current = Repository(repo.root)
            entries = []
            for path, meta, body, error in current.scan():
                if error or not workspace_search.eligible(path, meta, path.stem, drafts):
                    continue
                try:
                    original = workspace_search.projection.attachment(current, path, meta)
                    attachment = pdf_digest(original).hex() if original else None
                except (OSError, ValueError):
                    attachment = None
                entries.append((workspace_search.source(path, meta, body), attachment))
            return workspace_search.digest([current.config, entries, provider_id, settings["ocr"]])

        proof = bounded(snapshot)
        marker = folder / "snapshot.json"
        if marker.exists() and json.loads(marker.read_bytes()) != proof:
            raise ValueError("Collection or model changed")
        save(marker, proof)

        def prepare():
            while True:
                docs, coverage = index.snapshot(repo, drafts, cancelled=cancel_file.exists)
                state["coverage"] = coverage
                if not coverage["markdown_pending"] and not coverage["pdf_pending"]:
                    return docs, coverage
                sleep(.10)

        started = perf_counter()
        first_docs, first_coverage = index.snapshot(repo, drafts)
        first = search(SearchRequest(cases[0]["question"], cases[0].get("language", ""), mode="lexical"), first_docs)
        timing = dict(first_ms=round((perf_counter() - started) * 1000, 2), first_coverage=first_coverage,
                      first_results=len(first["results"]))
        if not settings["collection"]:
            probe = search(SearchRequest("LAB-0031", mode="lexical"), first_docs)
            timing["first_metadata_results"] = len(probe["results"])
        editions, coverage = bounded(prepare)
        timing.update(prepared_ms=round((perf_counter() - started) * 1000, 2), coverage=coverage)
        save(folder / "index.json", timing)
        authorized = {(d["id"], d["language"]): d["status"] for d in editions}
        for repeat in range(settings["repeat"]):
            if repeat and settings["cold"]:
                index.preparation.close()
                index = workspace_search.WorkspaceIndex()
                engine = Engine(provider, pipeline="legacy", expand=False)
                baseline = Engine(provider, pipeline="legacy", expand=False)
                update("preparing")
                editions, coverage = bounded(prepare)
            for n, case in enumerate(cases):
                for arm in arms:
                    if arm == "catalog" and drafts:
                        raise ValueError("Catalog comparison uses matched published scope")
                    record = checks / f"{repeat:03d}-{n:03d}-{arm}.json"
                    if record.exists():
                        continue
                    state["current"] = f"{case['name']} {arm} {repeat + 1}/{settings['repeat']}"
                    update("searching")
                    request = SearchRequest(case["question"], case.get("language", ""))
                    started = perf_counter()
                    rows, timings = bounded(lambda: comparison(arm, request, repo, editions,
                                                               baseline if arm == "existing" else engine,
                                                               settings["legacy_cache"], cancel_file.exists))
                    ms = round((perf_counter() - started) * 1000, 2)
                    # Private snapshots are read-only copies. Stop on concurrent edits
                    # before persisting any results. Recording time excludes this check.
                    verify_start = perf_counter()
                    if settings["collection"] and bounded(snapshot) != proof:
                        raise ValueError("Collection changed")
                    timings["revalidation_ms"] = round((perf_counter() - verify_start) * 1000, 2)
                    outcome = assess(case, rows[:10], authorized, locations=arm not in ("catalog", "existing"))
                    if settings["collection"] and outcome["outcome"] == "PASS":
                        outcome["outcome"] = "REVIEW"
                    save(record, dict(outcome, arm=arm, case=case["name"], ms=ms, timings=timings,
                                      temperature="cold" if n == 0 and (repeat == 0 or settings["cold"]) else "warm",
                                      results=rows))
                    state["completed"] += 1
                    update("searching")
        index.preparation.close()
    state.pop("current", None)
    update("complete")


def main(argv):
    from tools import kbforge_pilot as pilot

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["start", "resume", "status", "cancel", "results"])
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--id")
    parser.add_argument("--collection", type=Path)
    parser.add_argument("--benchmark", type=Path)
    parser.add_argument("--legacy-cache", type=Path)
    parser.add_argument("--mode", choices=["compare", "lexical", "semantic"], default="lexical")
    parser.add_argument("--ollama", action="store_true")
    parser.add_argument("--ocr", default="")
    parser.add_argument("--drafts", action="store_true")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--distractors", type=int, default=0)
    parser.add_argument("--cold", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--detach", action="store_true")
    parser.add_argument("--watch", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    checkout = Path(__file__).resolve().parents[1]
    collection = args.collection.resolve() if args.collection else None
    if (root.is_relative_to(checkout) or collection and (root.is_relative_to(collection) or collection.is_relative_to(root))
            or not 1 <= args.repeat <= 50 or not 0 <= args.distractors <= 500 or not 1 <= args.timeout <= 3600):
        parser.error("Use a separate private run directory and valid run settings.")
    if args.action == "start":
        if args.id or bool(args.benchmark) != bool(collection) or collection and (
                collection.is_relative_to(checkout) or args.mode == "compare" or args.distractors):
            parser.error("Use a private snapshot and benchmark together. Compare uses the fictional collection.")
        args.id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S-") + uuid4().hex[:8]
    elif not re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{8}", args.id or ""):
        parser.error("Supply a run ID.")
    folder = root / args.id
    if folder.is_symlink():
        parser.error("Use a private local run directory.")
    read = lambda p: json.loads(p.read_bytes())
    save = pilot.save
    terminal = {"complete", "failed", "canceled", "interrupted"}
    try:
        if args.action == "start":
            settings = dict(schema=1, revision=pilot.revision(), cases=load_cases(args.benchmark, checkout),
                provider="ollama" if args.ollama else "deterministic",
                collection=str(collection) if collection else "", repeat=args.repeat, drafts=args.drafts, ocr=args.ocr,
                legacy_cache=str(args.legacy_cache.resolve()) if args.legacy_cache else None,
                timeout=args.timeout, cold=args.cold, distractors=args.distractors,
                arms={"compare":["catalog", "existing", "hybrid", "unavailable"],
                      "lexical":["lexical"], "semantic":["hybrid"]}[args.mode])
            if args.mode == "compare" and (args.drafts or args.ollama):
                parser.error("Compare uses a deterministic provider and published-only access.")
            folder.mkdir(parents=True, mode=0o700)
            save(folder / "config.json", settings)
            save(folder / "config.sha256", sha256((folder / "config.json").read_bytes()).hexdigest())
            save(folder / "state.json", dict(id=args.id, stage="ready", completed=0,
                 total=len(settings["cases"]) * len(settings["arms"]) * args.repeat, started=time(), progress_at=time()))
        if args.action in ("status", "cancel", "results"):
            while True:
                state = read(folder / "state.json")
                if args.action == "results":
                    value = summarize([read(p) for p in (folder / "checks").glob("*.json")], pilot.distribution)
                    print(json.dumps(dict(id=args.id, stage=state["stage"], arms=value), indent=2))
                    return 0
                if args.action == "cancel" and state["stage"] not in terminal | {"ready"}:
                    save(folder / ("cancel-" + state["attempt"]), True)
                    state["stage"] = "cancel_requested"
                if state["stage"] not in terminal | {"ready", "cancel_requested"}:
                    try:
                        with pilot.exclusive(folder):
                            state["stage"] = "interrupted"
                    except (OSError, RuntimeError):
                        pass
                now = state.get("finished", time())
                state.update(elapsed=pilot.clock(now - state["started"]), idle=pilot.clock(now - state["progress_at"]))
                print(json.dumps(state) if args.json else
                      f"{args.id} {state['stage']} {state['completed']}/{state['total']} "
                      f"{state.get('current', '')} elapsed {state['elapsed']} idle {state['idle']}", flush=True)
                if not args.watch or state["stage"] in terminal | {"ready", "cancel_requested"}:
                    return 0
                sleep(5)
        if args.detach:
            stamp = time()
            options = (dict(creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
                       if os.name == "nt" else dict(start_new_session=True))
            child = subprocess.Popen([sys.executable, "-B", str(checkout / "tools/kbforge_pilot.py"), "search",
                "resume", "--root", str(root), "--id", args.id, "--worker"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                close_fds=True, **options)
            while time() - stamp < 15:
                state = read(folder / "state.json")
                if state.get("started", 0) >= stamp and state.get("attempt"):
                    print(json.dumps(dict(id=args.id, acknowledged=True, stage=state["stage"])))
                    return 0
                if child.poll() is not None:
                    break
                sleep(.10)
            print(json.dumps(dict(id=args.id, acknowledged=False)))
            return 2
        with pilot.exclusive(folder):
            state = read(folder / "state.json")
            if state["stage"] == "complete":
                print(json.dumps(dict(id=args.id, stage="complete")))
                return 0
            config = folder / "config.json"
            settings = read(config)
            if (sha256(config.read_bytes()).hexdigest() != read(folder / "config.sha256")
                    or settings["revision"] != pilot.revision()):
                raise ValueError("Run configuration changed")
            state.update(attempt=uuid4().hex, started=time(), progress_at=time(), stage="preparing")
            state.pop("finished", None)
            state.pop("reason", None)
            save(folder / "state.json", state)
            try:
                run(folder, settings, state, save, pilot)
            except (pilot.StopRun, KeyboardInterrupt):
                state["stage"] = "canceled"
            except Exception as exc:
                state.update(stage="failed", reason=type(exc).__name__)
            state.update(finished=time(), exit_code=0 if state["stage"] == "complete" else 2)
            save(folder / "state.json", state)
            print(json.dumps(dict(id=args.id, stage=state["stage"], completed=state["completed"])))
            return state["exit_code"]
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        print(json.dumps(dict(id=args.id, error="run_unavailable")))
        return 2
