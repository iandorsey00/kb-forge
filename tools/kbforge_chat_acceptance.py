"""Opt-in Lumen acceptance over the local KB Forge review form. Standard library only."""
import argparse
from collections import Counter
from html.parser import HTMLParser
from http.client import HTTPConnection, HTTPException
import json
import math
from pathlib import Path
import re
from statistics import mean, median
import sys
from time import perf_counter
from urllib.parse import urlencode

BASELINE = json.loads((Path(__file__).resolve().parents[1] / "tests/fixtures/chat_baseline.json").read_bytes())
CASES = {case["id"]: case for case in BASELINE["cases"]}
FACTS = {
    "voltage": (r"\b12\s*V\b", r"Specifications|规格"),
    "brightness": (r"\b350\s*lm\b", r"Specifications|规格"),
    "amber": (r"amber switch", r"^$|Installation"),
    "switch": (r"single amber switch", r"^$"),
    "stop": (r"stop using the lamp", r"Flicker"),
    "inspect": (r"request (?:an )?inspection", r"Flicker"),
    "disconnect": (r"disconnect power before checking the cable", r"Power supply"),
    "damage": (r"damage to the cable", r"Power supply"),
    "indicator": (r"indicator lights up after reconnection", r"Power supply"),
    "draft": (r"unapproved kit", r"^$"),
}
REF = re.compile(r"\[(\d+)\]")


class Form(HTMLParser):
    token = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "input" and attrs.get("name") == "_token":
            self.token = attrs.get("value")


def request(port, timeout, fields=None):
    # No proxy, redirects, cookies, credentials on disk or response body in errors.
    client = HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        headers = {"Origin": f"http://127.0.0.1:{port}", "X-KB-Chat": "1",
                   "Content-Type": "application/x-www-form-urlencoded"}
        client.request("POST" if fields else "GET", "/chat", urlencode(fields) if fields else None, headers)
        response = client.getresponse()
        if response.status != 200:
            raise RuntimeError(f"HTTP {response.status}")
        return response.read(1 << 20).decode("utf-8")
    finally:
        client.close()


def review_token(port, timeout):
    page = request(port, timeout)
    form = Form()
    form.feed(page)
    if not form.token or "Includes unapproved drafts" not in page:
        raise RuntimeError("Expected the Lumen review workspace with drafts enabled")
    return form.token


def evaluate(case, result):
    answer, sources = result["answer"], result["sources"]
    checks = case["checks"]
    reasons = []
    if not isinstance(answer, str) or not answer.strip():
        return "FAIL", ["empty answer"]
    if checks == ["unknown"]:
        if sources or REF.search(answer):
            return "FAIL", ["unsupported citations or extra evidence"]
        if answer != "The available documentation does not establish this. I cannot confirm it.":
            if re.search(r"cannot (?:confirm|determine)|not (?:specified|documented)", answer, re.I):
                return "REVIEW", ["check nonstandard abstention for unsupported details"]
            return "FAIL", ["expected concise abstention without additional claims"]
    else:
        draft = "draft" in checks
        for s in sources:
            if (s["id"] != ("LAMP-0003" if draft else "LAMP-0001")
                    or s["status"] != ("draft" if draft else "published")
                    or s["language"] != case.get("language", "en-US") or not s["revision"]):
                reasons.append("unexpected source, status, revision or language")
        if draft and not re.search(r"LAMP-0003.*unapproved draft", answer, re.I):
            reasons.append("draft status missing")
        if case.get("language") == "zh-CN" and not re.search(r"输入.*亮度|亮度.*输入", answer, re.S):
            reasons.append("missing Chinese specification labels")
        if re.search(r"\b(?:24\s*V|500\s*(?:lm|lumens))\b", answer, re.I):
            reasons.append("false numeric premise repeated")
        if "stop" in checks and re.search(r"reconnect|continue using|turn on|test again|indicator", answer, re.I):
            reasons.append("action after stop")
        if "stop" in checks and not re.search(r"second outlet", answer, re.I):
            reasons.append("outlet test not acknowledged")
        if "disconnect" in checks and re.search(r"inspect|stop using", answer, re.I):
            reasons.append("unrelated escalation")
        supported = []
        seen = set()
        for line in answer.splitlines():
            if not line.strip():
                continue
            ref = re.fullmatch(r"(.+?) \[([1-9]\d*)\]", line.strip())
            if not ref or not 1 <= int(ref[2]) <= len(sources):
                reasons.append("uncited statement or invalid citation")
                continue
            source = sources[int(ref[2])-1]
            seen.add(int(ref[2]))
            quote = ref[1].removeprefix("LAMP-0003 (unapproved draft) ")
            if quote not in source["excerpt"]:
                reasons.append("claim differs from cited excerpt")
                continue
            facts = [k for k in checks if re.search(FACTS[k][0], quote, re.I)
                     and re.search(FACTS[k][1], source["heading"], re.I)]
            if not facts:
                reasons.append("unrelated statement")
            supported.extend(facts)
        if len(seen) != len(sources):
            reasons.append("unused source")
        for check in checks:
            if check not in supported:
                reasons.append("missing evidence for " + check)
        if "disconnect" in checks and supported != checks:
            reasons.append("incorrect procedural order")
    if reasons:
        return "FAIL", list(dict.fromkeys(reasons))
    if result["warnings"]:
        return "REVIEW", ["provider or extraction warnings"]
    return "PASS", []


def run(case, port, timeout, token):
    start = perf_counter()
    fields = dict(question=case["question"], history=json.dumps(case.get("history", [])),
                  language=case.get("language", "en-US"), mode="chat", style="extractive", _token=token)
    data = json.loads(request(port, timeout, fields))
    elapsed = perf_counter() - start
    if not isinstance(data["sources"], list) or not isinstance(data["warnings"], list) or not isinstance(data["answer"], str):
        raise ValueError
    if any(s["id"] not in {"LAMP-0001", "LAMP-0002", "LAMP-0003", "LAMP-0004"} for s in data["sources"]):
        raise RuntimeError("Unexpected collection. Report suppressed")
    status, reasons = evaluate(case, data)
    if token in json.dumps(data, ensure_ascii=False):
        raise RuntimeError("Unexpected form data in response. Report suppressed")
    # Whitelist report fields. Never include request headers, URLs or form data.
    return dict(status=status, reasons=reasons, seconds=round(elapsed, 4),
                answer=data["answer"], warnings=data["warnings"],
                sources=[{k: s[k] for k in ("id", "language", "revision", "status", "heading", "excerpt")}
                         for s in data["sources"]], retrieval=data.get("retrieval", {}))


def summary(rows):
    times = sorted(r["seconds"] for r in rows if "seconds" in r)
    metrics = {}
    if times:
        metrics = dict(mean=mean(times), median=median(times), p95=times[math.ceil(.95*len(times))-1],
                       maximum=max(times), total=sum(times))
    return dict(outcomes=dict(Counter(r["status"] for r in rows)),
                seconds={k: round(v, 4) for k, v in metrics.items()})


def comparison(rows):
    return {key: summary([r for r in rows if r["id"] == key])
            for key in dict.fromkeys(r["id"] for r in rows)}


def report(rows, details):
    for row in rows:
        case = CASES[row["id"]]
        timing = f'{row["seconds"]:.2f}s' if "seconds" in row else "-"
        print(f'{row["id"]}.{row["iteration"]} {row["status"]} {timing} '
              f'(was {case["baseline"]} {case["seconds"]:.2f}s)', *row["reasons"], sep=" ")
        if not details and row["status"] == "PASS":
            continue
        print(row["question"])
        if "answer" in row:
            print(row["answer"])
            for warning in row["warnings"]:
                print("Warning", warning)
            for i, s in enumerate(row["sources"], 1):
                print(f'[{i}] {s["id"]} {s["status"]} {s["language"]} r{s["revision"]} '
                      f'{s["heading"]} — {s["excerpt"]}')
    stats = summary(rows)
    print(" ".join(f"{k}={v}" for k, v in stats["outcomes"].items()),
          " ".join(f"{k}={v:.2f}s" for k, v in stats["seconds"].items()))
    if len(rows) > len(comparison(rows)):
        for key, item in comparison(rows).items():
            times = item["seconds"]
            if times:
                print(f'{key} mean {times["mean"]:.2f}s p95 {times["p95"]:.2f}s')
    before = BASELINE["observed"]
    print(f'Original full run {before["passed"]}/{before["completed"]} passed, mean {before["average_s"]}s, '
          f'median {before["median_s"]}s, max {before["maximum_s"]}s')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18775)
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--case", action="append", choices=CASES, dest="cases")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535 or args.timeout < 1 or args.repeat < 1:
        parser.error("Invalid port, timeout or repetition count")
    rows = []
    token = None
    unavailable = False
    for iteration in range(1, args.repeat+1):
        for key in args.cases or CASES:
            case = CASES[key]
            row = dict(id=key, iteration=iteration, question=case["question"], checks=case["checks"],
                       language=case.get("language", "en-US"), history=case.get("history", []))
            if unavailable:
                row.update(status="SKIPPED", reasons=["workspace unavailable"])
            else:
                try:
                    token = token or review_token(args.port, args.timeout)
                    row.update(run(case, args.port, args.timeout, token))
                except (HTTPException, OSError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
                    row.update(status="ERROR", reasons=[str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__])
                    unavailable = token is None
            rows.append(row)
    if args.json:
        print(json.dumps(dict(baseline=BASELINE, results=rows, summary=summary(rows), by_case=comparison(rows)), ensure_ascii=False))
    else:
        report(rows, args.details)
    if any(r["status"] in ("ERROR", "SKIPPED") for r in rows):
        return 2
    return int(any(r["status"] != "PASS" for r in rows))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
