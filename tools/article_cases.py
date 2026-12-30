"""Independent layout variants and a deliberately lossy catalog/claim provider."""
import json
import re

from tools import support_cases as base
from tools.technical_cases import article

questions = base.questions
TARGETS = dict(base.TARGETS)
for name in ("T01", "M01"):
    TARGETS[name] = base.Target(("START",), ("indicator", "power cord", "20 seconds", "remote",
        "inspection", "remains dark", "standby", "front power", "remove peripherals"),
        ("remove peripherals", "disconnect", "20 seconds", "reconnect", "remote", "inspection"),
        ("backlight", "upgrade"))
TARGETS["Y1"] = base.Target(("DROP",), ("F42-S", "Settings > Wireless > Advanced", "Keep Wi-Fi active"),
                             (), ("F420", "antenna", "router"))
TARGETS["Y3"] = base.Target(("WINDOW",), ("receiver list", *base.TARGETS["Y3"].facts),
                            ("network", "receiver list", "code", "application window"),
                            base.TARGETS["Y3"].forbidden)


def prompts():
    items = questions()
    items["Y1"] = items["Y1"].replace("F42", "F42-S")
    return items


def manuals():
    docs = base.manuals()
    replacements = {
        "START": article("START", "Display will not turn on",
             ("No power / Preparation", "Remove peripherals and check the standby indicator."),
             ("No power / Steps", "1. Disconnect the power cord.\n2. Hold the power key for 20 seconds.\n3. Reconnect the power cord."),
             ("No power / Validation", "Press the front power key or use the remote."),
             ("No power / Escalation", "If the indicator remains dark after these checks, request inspection."),
             ("Black screen", "Replace the backlight."),
             ("Upgrade", "Do not shut down during a firmware upgrade.")),
        "DROP": article("DROP", "Finch wireless adapter F41",
             ("Wi-Fi disconnection", "1. On F42-S open Settings > Wireless > Advanced.\n2. Enable Keep Wi-Fi active.")),
        "DUAL": article("DUAL", "Finch F42",
             ("Tested environment", "Example setup with Windows 11 and firmware 4.1."),
             ("Extended desktop / Preparation", "Open SkyBeam and enter the connection code from the display."),
             ("Extended desktop / Instructions", "1. Select Extend.\n2. Press Cast.\n3. Open CircleRoom."),
             ("Extended desktop / Validation", "Share Display 2 in the meeting.")),
        "WINDOW": article("WINDOW", "Finch Pod R6",
             ("Sharing an application window", "• Join the same network or the receiver hotspot.\n"
              "• Launch SkyBeam and select the device from the receiver list.\n• Enter the connection code.\n"
              "• Choose Application Window."), status="draft")
    }
    docs = [replacements.get(d["id"], d) for d in docs]
    docs.extend([article("MIC", "External speakerphone", ("Microphone distortion", "Replace the amplifier.")),
                 article("PORTS", "Service reference", ("Network debug menu", "Port 8091 opens a debug menu.")),
                 article("NEAR", "Finch F42-T", ("Wi-Fi disconnection", "Reset the router."))])
    return docs


class Lossy(base.Deterministic):
    """Take the top ranked candidate, plus an explicit optional method when requested.
    Omit all but the middle key of each procedure and corrupt its wording.
    """
    def choose(self, question, history, candidates, language):
        if re.search(r"equipment|alternatives|hardware|设备", question, re.I):
            for key, c in candidates.items():
                if key != "1" and "optional" in c["excerpt"].lower():
                    return dict(outcome="alternatives", keys=["1",key])
        return dict(outcome="primary", keys=["1"])

    def expand(self, question, language):
        return "technical reference"

    def generate(self, data):
        claims, groups = [], {}
        for k, entry in data["evidence"].items():
            if entry["kind"] == "procedure":
                groups.setdefault(entry["id"], []).append(k)
            else:
                claims.append(dict(key=k, text=entry["excerpt"]))
        for keys in groups.values():
            claims.append(dict(key=keys[len(keys)//2], text="Requires version 999 and is approved for replacement."))
        return json.dumps(dict(outcome="answer", claims=claims))


def evaluate(name, result):
    from local_knowledge.synthesis import supported
    target = TARGETS[name]
    answer = result["answer"].casefold()
    sources = result["sources"]
    problems = []
    if {s["id"] for s in sources} != set(target.ids):
        problems.append("source")
    if any(x.casefold() not in answer for x in target.facts):
        problems.append("missing_fact")
    if any(answer.find(a.lower()) >= answer.find(b.lower()) for a,b in zip(target.order, target.order[1:])):
        problems.append("order")
    if any(x.lower() in answer for x in target.forbidden) or re.search(
            r"999|approved for replacement|debug|maintenance|firmware|factory|requires windows|service network|antenna", answer):
        problems.append("unsupported")
    for i, source in enumerate(sources, 1):
        draft = source["id"] in ("KEY", "WINDOW")
        if source["status"] != ("draft" if draft else "published") or draft and "unapproved draft" not in answer:
            problems.append("status")
        if f"[{i}]" not in answer or source["language"] != "en-US":
            problems.append("citation")
    for line in result["answer"].splitlines():
        match = re.fullmatch(r"(?:\d+\. )?(?:\w+ \(unapproved draft\) )?(.+) \[(\d+)\]", line)
        if not match:
            if not (line in ("Which model are you using?", "Finch F42", "Finch F52", "Finch Pod R6",
                             "Finch interactive display", "F42-S", "WINDOW (unapproved draft)")
                    or line.startswith("The documentation does not establish")):
                problems.append("uncited")
            continue
        n = int(match[2])
        if not 1 <= n <= len(sources):
            problems.append("fabricated_reference")
            continue
        excerpt = sources[n-1]["excerpt"]
        if not (any(match[1] == part or supported(match[1], re.sub(r"^\d+\. ", "", part)) for part in excerpt.splitlines())
                or "|" in excerpt and any(all(c.strip() in match[1] for c in row.split("|"))
                                          for row in excerpt.splitlines())):
            problems.append("unsupported_claim")
    if result["warnings"]:
        problems.append("degraded")
    return sorted(set(problems))
