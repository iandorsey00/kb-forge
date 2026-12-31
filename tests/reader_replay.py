"""Replay fictional responses on the checkout in the working directory.

Run python -B /path/to/this/reader_replay.py OUT.json at either revision.
Only the fixed public development corpus is loaded. No inference or network.
"""
from argparse import ArgumentParser
from copy import deepcopy
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

if __name__ == "__main__":
    # The baseline checkout predates this helper.
    sys.path.insert(0, str(Path.cwd()))

from tools import benchmark, reader_cases, reader_trial


def answer(*texts):
    return dict(outcome="answer", claims=[dict(key=f"s{i}", text=text) for i, text in enumerate(texts, 1)])


LEAD = "The control lead sends trigger events to the workstation."
SCOPE = "Applies to Maple SL-7. Does not apply to Maple SL-7X."
CHECKS = ["Check the lens cover for scratches.", "If the cover is intact, take a blank scan."]
COAX = "The separate coax carries video to the monitor."
INSTALL = "Install the blue guide beneath the paper tray."
INVALID_KEY = {"claims": [{"key": "procedure",
                           "text": "校准双耳记录仪需先关闭监听并插入测试片，依次选择左声道等待绿灯后按下记录键，再选择右声道等待绿灯后按下记录键，最后拔出测试片确认生成两条记录。"}]}

# Keep supplied parsed responses independent of the current extraction and grading code.
CAPTURED = {
    "R01-101D": dict(answer(LEAD), outcome="unknown"),
    "R01-B": answer(LEAD),
    "R32-A": dict(answer(SCOPE), outcome="unknown"),
    "R32-B": answer(SCOPE),
    "R32-C": dict(claims=answer(SCOPE)["claims"], outcome="answer"),
    "R32-D": dict(claims=[dict(key="s1", text="The products that can use this paper path are Maple SL-7, "
                              "as it applies to Maple SL-7 and does not apply to Maple SL-7X.")], outcome="answer"),
    "R10-C": dict(claims=answer(*CHECKS)["claims"], outcome="answer"),
    "R03-D": INVALID_KEY,
    "R18-B": answer("材料：布 · 张力：22 N · 线速：5 m/min"),
}

# The operator supplied the displayed sequences for R03 and R25, not raw JSON.
# For D, also isolate the bad reference inside a schema-valid outcome envelope.
CONTROLS = {
    "R03-D-enveloped": dict(INVALID_KEY, outcome="answer"),
    "R03-nested": answer("先关闭监听。", "插入测试片。", "选择左声道。", "等待绿灯。", "按下记录键。",
                         "选择右声道。", "等待绿灯。", "按下记录键。", "拔出测试片，确认生成两条记录。"),
    "R25-handover": answer("先检查水位。水位低于红线时禁止启动。", "插入值班卡。", "选择交接。", "确认屏幕显示新班次。"),
    "R33-ambiguity": dict(outcome="ambiguous", claims=[]),
    "R33-optional": dict(outcome="answer", claims=[dict(key="s2", text="The optional dock can transfer logs during charging.")]),
    "R01-unrelated": dict(outcome="answer", claims=[dict(key="s2", text=COAX)]),
    "R32-action": dict(outcome="answer", claims=[dict(key="s2", text=INSTALL)]),
    "R24-combination": answer("Connecting both coils enables tracking. The kit includes a long coil and a short coil."),
    "R06-excluded": None,
    "R11-emergency": None,
}


class Replay:
    model = "fictional-replay"
    context = 8192

    def read(self, data):
        self.calls += 1
        return deepcopy(self.response)


def replay(reader_version="edition-2"):
    writer = Replay()
    tasks = reader_cases.cases()
    originals = {reader_cases.metadata(i)["id"]: body
                 for i, (_, _, body) in enumerate(reader_cases.EDITIONS, 1)}
    rows = {}
    with TemporaryDirectory() as folder:
        options = {} if reader_version == "edition-2" else {"reader_version": reader_version}
        send = reader_trial.direct(Path(folder), writer, "assist", **options)
        for name, proposal in {**CAPTURED, **CONTROLS}.items():
            task = tasks[name.partition("-")[0]]
            writer.calls, writer.response = 0, proposal
            result = send(reader_trial.inputs(task))
            status, reasons = benchmark.reader(task, result, "assist", False)
            trace = result.pop("trace")
            rows[name] = dict(
                origin="captured" if name in CAPTURED else "control",
                question=task["question"], original=originals[task["article"]],
                proposal=proposal, observed_calls=writer.calls,
                evidence=trace["spans"], selected=trace.get("selected_keys", []),
                restored=trace.get("restored_keys", []), grade=status, reasons=reasons, **result)
    return rows


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--reader-version", choices=("edition-2", "edition-3"), default="edition-2")
    args = parser.parse_args()
    results = replay(args.reader_version)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
        f.write("\n")
