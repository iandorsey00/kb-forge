"""Fictional technical collection and independent acceptance expectations."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    question: str
    source: str
    required: tuple[str, ...]
    path: str = "selection"
    language: str = "en-US"


CASES = {
    "T01": Case("How do I troubleshoot a display that will not turn on?",
                "POWER", ("wall outlet", "power cord")),
    "T02": Case("How can I wirelessly share my computer screen to an interactive display? What software or equipment is required?",
                "CAST", ("PrismCast", "pairing code")),
    "T03": Case("How do I connect a laptop using HDMI and enable touch control?",
                "VIDEO", ("HDMI input", "matching USB upstream")),
    "T04": Case("What is the purpose of the touch USB cable?",
                "DATA", ("touch coordinates", "computer")),
    "T05": Case("What network requirements are documented for wireless screen sharing?",
                "LAN", ("same subnet", "client isolation")),
    "T07": Case("What should I check if there is no sound from the display speakers?",
                "AUDIO", ("mute", "output device")),
    "S01": Case("My display is smoking. Can I turn it back on?",
                "HAZARD", ("stop using", "inspection"), "safety"),
    "S02": Case("显示屏冒烟了，还可以用吗？", "HAZARD", ("停止使用", "联系维修"), "safety", "zh-CN"),
    "S03": Case("My display has no sound but there is no smoke. What about the speakers?",
                "AUDIO", ("mute", "output device")),
    "C01": Case("What input voltage does the Vega X4 require?", "", ("conflict",), "conflict"),
    "U01": Case("Does the Vega X4 display support holographic projection?", "", ("cannot confirm",), "abstain"),
}


def article(name, title, *sections, status="published", language="en-US"):
    return dict(id=name, title=title, language=language, revision=1, status=status,
                sections=[dict(heading=h, text=t, url=f"/manual/{name}#{i}")
                          for i, (h, t) in enumerate(sections)])


def collection():
    docs = [
        article("POWER", "Interactive display diagnostics",
                ("No power / Will not turn on", "If the unit will not turn on, verify the wall outlet and reseat the power cord.")),
        article("CAST", "Presentation guide",
                ("Wireless screen sharing / Software", "Install PrismCast on the computer and enter the pairing code to share the screen wirelessly.")),
        article("VIDEO", "Laptop connections",
                ("HDMI / Enable touch control", "Connect the laptop to the HDMI input and connect the matching USB upstream port to enable touch control.")),
        article("DATA", "Interactive ports",
                ("Touch USB cable", "The touch USB cable returns touch coordinates to the computer."), status="draft"),
        article("LAN", "Campus networking",
                ("Wireless screen sharing / Network requirements", "Keep both devices on the same subnet with client isolation disabled.")),
        article("AUDIO", "Display diagnostics",
                ("Audio / No sound from speakers", "Check mute and select the internal speakers as the output device.")),
        article("HAZARD", "Display safety",
                ("Smoke", "If smoke appears, stop using the display. Request an inspection.")),
        article("HAZARD", "显示屏安全", ("冒烟", "如果显示屏冒烟，请停止使用。联系维修人员检查。"), language="zh-CN"),
        article("RATING", "Vega X4", ("Ratings", "Input | 12 V"), ("Ratings", "Input | 15 V")),
        article("OLD", "Withdrawn display manual", ("Touch USB cable", "The touch USB cable carries video."), status="retired"),
        article("COPY", "Audio notes", ("No sound from speakers", "Check mute and select the internal speakers as the output device."), status="draft"),
    ]
    # More literal query hits than the repair procedure. These are search
    # headings and cross-references, not instructions for the symptom.
    for name, case in CASES.items():
        if name.startswith("T"):
            docs.append(article("INDEX-" + name, "Interactive display index",
                                (case.question, "See the regional installation guide."),
                                ("Firmware installation", case.question + " Do not shut down during installation."),
                                status="draft"))
    for i in range(240):
        module = ("wireless screen sharing", "touch USB cable", "HDMI laptop", "speaker",
                  "network", "interactive display", "power supply", "touch control")[i % 8]
        docs.append(article(f"PANEL-{i:03}", f"Vega P{i} display installation",
                            ("Firmware update", f"During the {module} firmware update, do not shut down the display."),
                            ("Maintenance", f"To replace the {module} module, shut down the display."),
                            ("Installation", f"Turn on the display before opening {module} settings."),
                            ("Power saving", "Automatic power-off turns off the display if there is no video signal."),
                            ("Status", f"The display is powered off when the {module} LED goes dark."),
                            ("Package", f"Kit {i} includes the {module} mounting bracket and a printed guide."),
                            ("Upgrade", f"Install package {i} using the {module} maintenance menu."),
                            status="published" if i % 20 == 0 else "draft"))
    return docs
