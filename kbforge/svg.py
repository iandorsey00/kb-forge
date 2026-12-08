"""Keep SVG source portable and build a passive representation for rendering."""

import base64
from dataclasses import dataclass
import math
import re
from xml.etree import ElementTree as ET

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
MAX_IMAGE_BYTES = 8 * 1024 * 1024
ET.register_namespace("", SVG_NS)

ELEMENTS = set("""
svg g defs symbol use switch path rect circle ellipse line polyline polygon
text tspan textPath title desc style image marker clipPath mask pattern
linearGradient radialGradient stop filter feBlend feColorMatrix feComponentTransfer
feComposite feDropShadow feFlood feFuncA feFuncB feFuncG feFuncR feGaussianBlur
feMerge feMergeNode feOffset feTurbulence
""".split())
STYLE_PROPERTIES = set("""
alignment-baseline background-color baseline-shift clip-path clip-rule color
color-interpolation color-interpolation-filters direction display dominant-baseline
fill fill-opacity fill-rule filter flood-color flood-opacity font-family font-size
font-stretch font-style font-variant font-weight image-rendering letter-spacing
marker-end marker-mid marker-start mask opacity overflow paint-order shape-rendering
stop-color stop-opacity stroke stroke-dasharray stroke-dashoffset stroke-linecap
stroke-linejoin stroke-miterlimit stroke-opacity stroke-width text-anchor
text-align text-decoration text-rendering transform transform-origin unicode-bidi vector-effect
visibility white-space word-spacing writing-mode
""".split())
ATTRIBUTES = STYLE_PROPERTIES | set("""
id class viewBox preserveAspectRatio version x y x1 y1 x2 y2 dx dy width height
cx cy r rx ry d points rotate lengthAdjust textLength startOffset pathLength
gradientUnits gradientTransform spreadMethod fx fy fr offset
markerUnits markerWidth markerHeight orient refX refY clipPathUnits
maskUnits maskContentUnits patternUnits patternContentUnits patternTransform
filterUnits primitiveUnits in in2 result mode type values operator k1 k2 k3 k4
stdDeviation edgeMode slope intercept amplitude exponent tableValues
baseFrequency numOctaves seed stitchTiles role aria-label aria-labelledby
aria-describedby
""".split())
FRAGMENT = re.compile(r"#[\w.:-]{1,200}")
URL = re.compile(r"""url\(\s*(['"]?)(#[\w.:-]{1,200})\1\s*\)""", re.I)
CSS_FUNCTION = re.compile(r"[-\w]+\s*(?=\()")
SAFE_FUNCTIONS = set("""
rgb rgba hsl hsla hwb lab lch oklab oklch color calc min max clamp
matrix translate translatex translatey scale scalex scaley rotate skewx skewy
""".split())
CSS_COMMENTS = re.compile(r"/\*.*?\*/", re.S)
CSS_RULE = re.compile(r"([^{};]+)\{([^{}]*)\}")
RASTER_TYPES = {
    "png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "jpg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "gif": lambda data: data.startswith((b"GIF87a", b"GIF89a")),
    "webp": lambda data: data[:4] == b"RIFF" and data[8:12] == b"WEBP",
}
RASTER_DATA = re.compile(r"data:image/(png|jpeg|gif|webp);base64,([a-zA-Z0-9+/]+={0,2})")
SIZE = re.compile(r"([+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[+-]?\d+)?)(px|pt|pc|mm|cm|in|q)?", re.I)
UNITS = {None: 1, "px": 1, "pt": 96 / 72, "pc": 16, "in": 96, "cm": 96 / 2.54,
         "mm": 96 / 25.4, "q": 96 / 101.6}


@dataclass(frozen=True)
class VectorImage:
    data: bytes
    width: float
    height: float
    description: str = ""


def presentation(value):
    # CSS escapes and control characters can disguise resource references.
    if re.search(r"[\\@<>{}\x00-\x08\x0b\x0c\x0e-\x1f]", value):
        return False
    return all(function.strip().lower() in SAFE_FUNCTIONS
               for function in CSS_FUNCTION.findall(URL.sub("", value)))


def declarations(css):
    kept = []
    for declaration in CSS_COMMENTS.sub("", css).split(";"):
        name, separator, value = declaration.partition(":")
        name, value = name.lower().strip(), value.strip()
        if separator and name in STYLE_PROPERTIES and value and presentation(value):
            kept.append(f"{name}:{value}")
    return ";".join(kept)


def stylesheet(css):
    rules = []
    for selector, block in CSS_RULE.findall(CSS_COMMENTS.sub("", css)):
        selector = selector.strip()
        clean = declarations(block)
        if clean and selector and not re.search(r"[@\\<\x00-\x1f]", selector.replace("\n", " ")):
            rules.append(f"{selector}{{{clean}}}")
    return "".join(rules)


def dimension(value):
    match = SIZE.fullmatch(value.strip())
    if match is None:
        return None
    number = float(match[1]) * UNITS[match[2].lower() if match[2] else None]
    if not math.isfinite(number) or number <= 0:
        raise ValueError("SVG width and height must be finite and positive.")
    return number


def svg_dimensions(root):
    width = dimension(root.get("width", ""))
    height = dimension(root.get("height", ""))
    view = root.get("viewBox")
    if view:
        try:
            x, y, box_width, box_height = map(float, re.split(r"[\s,]+", view.strip()))
            if not all(map(math.isfinite, (x, y, box_width, box_height))) or min(box_width, box_height) <= 0:
                raise ValueError
        except ValueError:
            raise ValueError("SVG viewBox must have four finite numbers and a positive size.") from None
        if width is None:
            width = height * box_width / box_height if height else box_width
        if height is None:
            height = width * box_height / box_width
    if not width or not height:
        raise ValueError("Give the SVG a viewBox or explicit width and height.")
    if max(width, height) > 1_000_000 or max(width, height) / min(width, height) > 200:
        raise ValueError("SVG dimensions are too large or narrow. Crop or split the illustration.")
    return width, height


def embedded_raster(value):
    match = RASTER_DATA.fullmatch(value)
    if match is None:
        return False
    mime, encoded = match.groups()
    try:
        # Inspect only the signature. Untrusted image data never becomes another SVG.
        signature = base64.b64decode(encoded[:16], validate=True)
    except ValueError:
        return False
    return RASTER_TYPES["jpg" if mime == "jpeg" else mime](signature)


def sanitize_svg(data, *, font_css="", font_family="", font_notice=""):
    """Strip active content and resource loads, leaving the original bytes untouched."""
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("SVG exceeds 8 MiB.")
    try:
        text = data.decode("utf-8-sig")
        if "\0" in text or re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", text, re.I):
            raise ValueError("SVG must use UTF-8 without document type or entity declarations.")
        original = ET.fromstring(text)
    except (UnicodeError, ET.ParseError):
        raise ValueError("Invalid SVG XML. Export a well-formed UTF-8 SVG.") from None

    def tag(element):
        return element.tag.removeprefix(f"{{{SVG_NS}}}")

    if tag(original) != "svg":
        raise ValueError("Expected an SVG document with an svg root.")
    width, height = svg_dimensions(original)
    if not original.get("viewBox"):
        original.set("viewBox", f"0 0 {width:g} {height:g}")
    root = ET.Element(f"{{{SVG_NS}}}svg")
    todo = [(original, root, 0)]
    count = 0
    while todo:
        source, target, depth = todo.pop()
        count += 1
        if count > 30_000 or depth > 80:
            raise ValueError("SVG is too complex. Simplify the illustration.")
        kind = tag(source)
        if kind == "style":
            target.text = stylesheet(source.text or "")
            continue
        target.text = source.text
        for key, value in source.attrib.items():
            if key == "style":
                if clean := declarations(value):
                    target.set("style", clean)
            elif key in ("href", XLINK_HREF):
                if kind == "image" and embedded_raster(value):
                    target.set("href", value)
                elif kind in ("use", "textPath", "pattern", "linearGradient", "radialGradient") and FRAGMENT.fullmatch(value):
                    target.set("href", value)
            elif key in ATTRIBUTES and (key not in STYLE_PROPERTIES or presentation(value)):
                target.set(key, value)
        for child in source:
            name = tag(child)
            # Retain link geometry and SVG labels while dropping navigation.
            name = "g" if name == "a" else name
            if name in ELEMENTS:
                rendered = ET.SubElement(target, f"{{{SVG_NS}}}{name}")
                rendered.tail = child.tail
                todo.append((child, rendered, depth + 1))
    root.set("width", f"{width:g}")
    root.set("height", f"{height:g}")
    if font_css:
        style = ET.Element(f"{{{SVG_NS}}}style")
        style.text = font_css
        root.insert(0, style)
        if font_family and root.get("font-family") is None:
            root.set("font-family", font_family)
        if font_notice:
            ET.SubElement(root, f"{{{SVG_NS}}}metadata").text = font_notice
    title = root.findtext(f"{{{SVG_NS}}}title", "").strip()
    return VectorImage(ET.tostring(root, encoding="utf-8"), width, height, title)


def read_svg(path):
    with path.open("rb") as stream:
        return stream.read(MAX_IMAGE_BYTES + 1)
