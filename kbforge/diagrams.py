"""Shared local diagram rendering for the workspace, static sites, and PDFs."""

import base64
from functools import lru_cache
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from threading import BoundedSemaphore

from .svg import VectorImage, read_svg, sanitize_svg

ROOT = Path(__file__).resolve().parent
FONT_FAMILY = '"KB Forge Diagram CJK", Arial, "Noto Sans CJK SC", "Microsoft YaHei", "PingFang SC", sans-serif'
_CJK = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef\U00020000-\U000323af]")
_FONT_FACE = re.compile(r"@font-face\s*\{([^{}]*)\}")
_FONT_FILE = re.compile(r"url\((?:['\"])?\./files/([a-z0-9-]+\.woff2)(?:['\"])?\)")
_FONT_RANGE = re.compile(r"U\+([0-9a-f]+)(?:-([0-9a-f]+))?", re.I)
_WORKERS = BoundedSemaphore(2)


class DiagramUnavailable(ValueError):
    """The original article can still be transferred without a renderer."""


def diagram_prefix():
    return Path(os.environ.get("KBFORGE_DIAGRAM_DEPS") or ROOT.parent).expanduser().resolve()


def chrome_path():
    executable = os.environ.get("KBFORGE_CHROME")
    if executable:
        return shutil.which(executable)
    paths = []
    if sys.platform == "darwin":
        paths.append("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if sys.platform == "win32":
        paths.extend(
            str(Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe")
            for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA") if key in os.environ
        )
    paths.extend(("google-chrome", "chromium", "chromium-browser"))
    return next((found for path in paths if (found := shutil.which(path))), None)


@lru_cache(maxsize=4)
def font_faces(prefix):
    directory = prefix / "node_modules" / "@fontsource" / "noto-sans-sc"
    try:
        css = (directory / "400.css").read_text(encoding="utf-8")
        notice = (directory / "LICENSE").read_text(encoding="utf-8")
    except OSError:
        return (), ""
    faces = []
    for block in _FONT_FACE.findall(css):
        source = _FONT_FILE.search(block)
        ranges = block.partition("unicode-range:")[2].partition(";")[0].strip()
        if not source or not ranges:
            continue
        bounds = [(int(start, 16), int(end or start, 16)) for start, end in _FONT_RANGE.findall(ranges)]
        faces.append((directory / "files" / source[1], ranges, bounds))
    return faces, notice


def diagram_font(text):
    characters = {ord(char) for char in _CJK.findall(text)}
    if not characters:
        return "", ""
    faces, notice = font_faces(diagram_prefix())
    rules = []
    size = 0
    for file, ranges, bounds in faces:
        if any(low <= char <= high for char in characters for low, high in bounds):
            data = file.read_bytes()
            size += len(data)
            if size > 2 * 1024 * 1024:
                raise ValueError("The diagram uses too many Chinese font subsets. Split the illustration.")
            encoded = base64.b64encode(data).decode("ascii")
            rules.append(
                '@font-face{font-family:"KB Forge Diagram CJK";font-weight:400;'
                f'src:url(data:font/woff2;base64,{encoded}) format("woff2");unicode-range:{ranges};' + "}"
            )
    return "".join(rules), notice if rules else ""


def browser_render(kind, **payload):
    node, browser = shutil.which("node"), chrome_path()
    if not node or not browser:
        raise DiagramUnavailable("Rendering diagrams requires Node.js and local Chrome or Chromium. Set KBFORGE_CHROME if needed.")
    modules = diagram_prefix() / "node_modules"
    packages = ("puppeteer-core", "mermaid") if kind == "mermaid" else ("puppeteer-core",)
    if any(not (modules / name / "package.json").is_file() for name in packages):
        raise DiagramUnavailable("Install the locked diagram packages with npm ci and set KBFORGE_DIAGRAM_DEPS.")
    if not _WORKERS.acquire(timeout=15):
        raise ValueError("The diagram renderer is busy. Try rendering again.")
    try:
        process = subprocess.run(
            [node, str(ROOT / "diagram_renderer.cjs")],
            input=json.dumps({"kind": kind, "browser": browser, **payload}),
            encoding="utf-8", capture_output=True, timeout=30,
            env={**os.environ, "KBFORGE_DIAGRAM_DEPS": str(diagram_prefix())},
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError("Diagram rendering did not finish. Simplify the diagram or check the local browser.") from error
    finally:
        _WORKERS.release()
    try:
        response = json.loads(process.stdout)
        if process.returncode:
            raise ValueError(response["error"])
        return response["result"]
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise ValueError("The local diagram renderer could not start. Check Node.js, Chrome, and the locked diagram packages.") from error


def is_mermaid(node):
    return node.get("t") == "CodeBlock" and "mermaid" in node["c"][0][1]


@lru_cache(maxsize=12)
def render_mermaid(source):
    if not source.strip():
        raise ValueError("The Mermaid block is empty. Start with a declaration such as flowchart TD.")
    if len(source) > 32000:
        raise ValueError("The Mermaid block exceeds 32,000 characters. Split it into smaller diagrams.")
    if source.lstrip().startswith("---") or re.search(r"%%\s*\{", source):
        raise ValueError("Remove Mermaid front matter and configuration directives. Use diagram statements for styling.")
    css, notice = diagram_font(source)
    result = browser_render("mermaid", source=source, fontCss=css, fontFamily=FONT_FAMILY)
    vector = sanitize_svg(result.encode("utf-8"), font_css=css, font_family=FONT_FAMILY, font_notice=notice)
    return VectorImage(vector.data, vector.width, vector.height, vector.description or "Mermaid diagram")


def render_svg(path):
    data = read_svg(path)
    # Validate before looking at any XML text or embedding local fonts.
    vector = sanitize_svg(data)
    css, notice = diagram_font(vector.data.decode("utf-8"))
    if not css:
        return vector
    return sanitize_svg(data, font_css=css, font_family=FONT_FAMILY, font_notice=notice)


@lru_cache(maxsize=8)
def diagram_png(vector):
    """Rasterize proportionally at up to 2880 pixels on the longest side."""
    scale = 960 / max(vector.width, vector.height)
    encoded = browser_render(
        "png", svg=base64.b64encode(vector.data).decode("ascii"),
        width=max(1, round(vector.width * scale)), height=max(1, round(vector.height * scale)),
    )
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as error:
        raise ValueError("The local diagram renderer returned an invalid PNG.") from error
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The local diagram renderer returned an invalid PNG.")
    return data
