"""Read, write, and validate a portable Markdown collection."""

import json
import os
import re
import subprocess
import tempfile
from datetime import date
from hashlib import sha256
from pathlib import Path

from .catalog import catalog_settings
from .diagrams import DiagramUnavailable, is_mermaid, render_mermaid
from .presentation import PDF_ASSET, original_pdf, valid_source_date, validate_presentation
from .svg import MAX_IMAGE_BYTES, RASTER_TYPES, read_svg, sanitize_svg

TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}")
LANGUAGE = re.compile(r"[A-Za-z]{2,8}(?:-[A-Za-z0-9]{1,8})*")
ASSET = re.compile(r"[a-z0-9][a-z0-9-]*\.(?:png|jpg|gif|webp|svg)")
ARTICLE_ASSET = re.compile(rf"(?:{ASSET.pattern}|{PDF_ASSET.pattern})")
IMAGE_TYPES = {**RASTER_TYPES, "svg": sanitize_svg}
STATUSES = ("draft", "published", "retired")
LIST_FIELDS = ("products", "categories", "regions", "countries", "tags")
INITIAL_BODY = "_kbforge_initial_body_sha256"
MIGRATION_FIELDS = {"cover_note", "original_pdf", "source_id", "source_revision_date", "legacy_title"}
BUILTIN_FIELDS = {
    "id",
    "language",
    "title",
    "owner",
    "author",
    "type",
    "status",
    "revision",
    "updated_on",
    "review_on",
    "_kbforge_last_review",
    "description",
    "related",
    "translation_of",
    "source_revision",
    "previous_ids",
    "cover_pdf",
    *MIGRATION_FIELDS,
    "release_note",
    *LIST_FIELDS,
    INITIAL_BODY,
}
CUSTOM_TYPES = {"boolean": bool, "integer": int, "string": str}


def custom_value_matches(kind, value):
    if kind == "string":
        return (
            isinstance(value, str)
            and bool(value.strip())
            and "\r" not in value
            and "\n" not in value
        )
    return type(value) is CUSTOM_TYPES[kind]


def custom_field_definitions(config):
    fields = config.get("metadata_fields", {})
    if not isinstance(fields, dict):
        raise ValueError("metadata_fields must be an object.")
    for name, definition in fields.items():
        if not TOKEN.fullmatch(name) or (name in BUILTIN_FIELDS and name not in MIGRATION_FIELDS):
            raise ValueError(f"Invalid or reserved custom metadata field name: {name}.")
        if not isinstance(definition, dict) or definition.keys() - {
            "type", "label", "default"
        }:
            raise ValueError(f"{name}: specify type and optionally label and default.")
        kind = definition.get("type")
        if not isinstance(kind, str) or kind not in CUSTOM_TYPES:
            raise ValueError(f"{name}: choose type boolean, integer, or string.")
        if name in MIGRATION_FIELDS and kind != "string":
            raise ValueError(f"{name}: the migration field uses text. Rename the former custom field first.")
        label = definition.get("label", name)
        if not isinstance(label, str) or not label.strip():
            raise ValueError(f"{name}: use a nonempty label.")
        if "default" in definition and not custom_value_matches(
            kind, definition["default"]
        ):
            raise ValueError(f"{name}: the default must match type {kind}.")
    # Existing collections may already have declared these fields as custom text.
    return {name: definition for name, definition in fields.items() if name not in MIGRATION_FIELDS}


def atomic_text(path, content):
    """Replace a file after its complete contents are staged on the same filesystem."""
    fd, temporary = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def write_json(path, data):
    atomic_text(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n")


def read_mapping(text):
    """Read the JSON-compatible subset of YAML used by the collection standard."""

    def unique_keys(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"Repeated key: {key}")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(f"Invalid JSON constant: {value}")

    data = json.loads(
        text, object_pairs_hook=unique_keys, parse_constant=invalid_constant
    )
    if not isinstance(data, dict):
        raise ValueError("Expected a mapping.")
    return data


def article_author(metadata):
    """Return printable byline text for an optional article author."""
    value = metadata.get("author")
    return " ".join(value.split()) if isinstance(value, str) else ""


def load_article(path):
    return parse_article(path.read_text(encoding="utf-8"))


def parse_article(text):
    first, metadata, body = re.split(
        r"(?m)^---[ \t]*\n", text.replace("\r\n", "\n").replace("\r", "\n"), maxsplit=2
    )
    if first:
        raise ValueError("Expected YAML front matter at the start of the file.")
    return read_mapping(metadata), body


def article_source(metadata, body, *, raw_body=False):
    front_matter = json.dumps(metadata, ensure_ascii=False, indent=2)
    if not raw_body:
        body = "\n" + body
        if not body.endswith("\n"):
            body += "\n"
    return f"---\n{front_matter}\n---\n{body}"


def save_article(path, metadata, body, *, raw_body=False):
    atomic_text(path, article_source(metadata, body, raw_body=raw_body))


def validate_review_deadline(value, *, previous=None, today=None):
    if value and value != previous:
        today = today or date.today()
        try:
            parsed = date.fromisoformat(value)
            if parsed.isoformat() != value:
                raise ValueError
        except (TypeError, ValueError):
            raise ValueError("Use YYYY-MM-DD for the next review date.") from None
        if parsed < today:
            raise ValueError("Choose a next review date on or after today.")


def template_body_hash(body):
    return sha256(body.strip("\n").encode("utf-8")).hexdigest()


def initial_draft(metadata, body):
    return (
        INITIAL_BODY in metadata
        and metadata.get("status") == "draft"
        and metadata.get("revision") == 1
        and metadata[INITIAL_BODY] == template_body_hash(body)
    )


def record_article_edit(metadata, body):
    if not initial_draft(metadata, body):
        metadata["revision"] += 1
    metadata.pop(INITIAL_BODY, None)
    metadata["updated_on"] = date.today().isoformat()


def pandoc(markdown, output, *, source_positions=False):
    reader = "gfm+attributes-yaml_metadata_block-raw_html"
    if source_positions:
        reader += "+sourcepos"
    try:
        result = subprocess.run(
            [
                "pandoc",
                "--sandbox",
                f"--from={reader}",
                f"--to={output}",
            ],
            input=markdown,
            encoding="utf-8",
            capture_output=True,
            check=True,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.SubprocessError) as error:
        raise ValueError(
            "Pandoc could not process the article. Check installation and article syntax."
        ) from error
    return result.stdout


def image_width(attributes):
    """Read an image width as a normalized CSS percentage or pixel value."""
    width = dict(attributes[2]).get("width")
    if width is None:
        return None
    if re.fullmatch(r"(?:[1-9][0-9]?|100)%", width):
        return width
    if re.fullmatch(r"(?:[1-9][0-9]{0,3}|10000)(?:px)?", width):
        return width.removesuffix("px") + "px"
    raise ValueError(
        f"Invalid image width {width!r}. Use 1% to 100% or 1px to 10000px, for example 200px."
    )


def validate_identifiers(ids):
    if (
        not TOKEN.fullmatch(ids["prefix"])
        or ids["separator"] not in ("-", "_")
        or type(ids["digits"]) is not int
        or not 1 <= ids["digits"] <= 12
        or type(ids["start"]) is not int
        or not 1 <= ids["start"] < 10 ** ids["digits"]
        or len(ids["prefix"]) + 1 + ids["digits"] > 80
    ):
        raise ValueError("Invalid identifier configuration.")


def initialize_collection(root, name, prefix, digits, language):
    """Create a minimal collection without sample articles or reserved IDs."""
    if (
        not TOKEN.fullmatch(prefix)
        or not 1 <= digits <= 12
        or len(prefix) + digits + 1 > 80
    ):
        raise ValueError("Invalid ID prefix or digit count.")
    if not LANGUAGE.fullmatch(language) or not name.strip():
        raise ValueError("Use a nonempty collection name and a valid language tag.")
    root.mkdir()
    try:
        (root / "articles").mkdir()
        (root / "registry").mkdir()
        write_json(root / "registry" / "ids.yaml", {})
        write_json(
            root / "kbforge.yaml",
            {
                "identifiers": {
                    "prefix": prefix,
                    "separator": "-",
                    "digits": digits,
                    "start": 1,
                },
                "languages": [language],
                "branding": {"name": name.strip()},
                "templates": {"article": {"label": "Article", "sections": []}},
            },
        )
    except OSError:
        # The root was freshly created by this operation.
        import shutil

        shutil.rmtree(root)
        raise


class Repository:
    def __init__(self, root):
        self.root = Path(root).resolve()
        config_path = self.root / "kbforge.yaml"
        try:
            text = self.path("kbforge.yaml").read_text(encoding="utf-8")
            self.config = read_mapping(text)
            self.validate_config()
        except json.JSONDecodeError as error:
            before_closing_bracket = (
                text[error.pos:error.pos + 1] in ("}", "]")
                and text[:error.pos].rstrip().endswith(",")
            )
            hint = (
                " Remove the trailing comma before the closing bracket."
                if before_closing_bracket or "trailing comma" in error.msg.lower()
                else ""
            )
            raise ValueError(
                f"{config_path}:{error.lineno}:{error.colno}: {error.msg}.{hint}"
            ) from error
        except KeyError as error:
            raise ValueError(f"{config_path}: Missing required setting {error}.") from error
        except (OSError, ValueError, TypeError, AttributeError) as error:
            raise ValueError(f"{config_path}: {error}") from error

    def validate_config(self):
        self.custom_fields = custom_field_definitions(self.config)
        self.default_group, self.category_aliases = catalog_settings(self.config)
        validate_identifiers(self.config["identifiers"])
        if not self.config["languages"] or any(
            not LANGUAGE.fullmatch(language) for language in self.config["languages"]
        ):
            raise ValueError("Configure at least one valid language tag.")
        self.templates = self.config["templates"]
        for name, template in self.templates.items():
            if not TOKEN.fullmatch(name):
                raise ValueError("Invalid template name.")
            if not isinstance(template["sections"], list) or not all(
                isinstance(section, str) for section in template["sections"]
            ):
                raise ValueError("Template sections must be an array of strings.")
            validate_presentation(template)

    def path(self, *parts):
        candidate = self.root.joinpath(*parts)
        if not candidate.resolve().is_relative_to(self.root):
            raise ValueError("Path is outside the collection.")
        return candidate

    def article_path(self, article_id, language):
        if not TOKEN.fullmatch(article_id) or not LANGUAGE.fullmatch(language):
            raise ValueError("Invalid article ID or language.")
        return self.path("articles", article_id, language + ".md")

    def scan(self):
        """Yield editions and their parse errors so one bad file cannot hide its peers."""
        for path in sorted(self.path("articles").glob("*/*.md")):
            try:
                path = self.path("articles", path.parent.name, path.name)
                metadata, body = load_article(path)
                yield path, metadata, body, ""
            except (OSError, ValueError) as error:
                yield path, {}, "", str(error)

    def reservations(self):
        manifest = self.path("registry", "ids.yaml")
        return read_mapping(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}

    def occupied_ids(self, entries):
        used = {item.casefold() for item in entries}
        used.update(path.name.casefold() for path in self.path("articles").glob("*"))
        used.update(metadata["id"].casefold() for _, metadata, _, _ in self.scan()
                    if isinstance(metadata.get("id"), str))
        return used

    def next_id(self, entries=None):
        """Propose an ID without reserving it. Writers must hold the ID lock."""
        config = self.config["identifiers"]
        used = self.occupied_ids(self.reservations() if entries is None else entries)
        head = config["prefix"] + config["separator"]
        digits = config["digits"]
        for number in range(config["start"], 10 ** digits):
            article_id = f"{head}{number:0{digits}d}"
            if article_id.casefold() not in used:
                return article_id
        raise ValueError("The configured ID range is exhausted.")

    def reserve_id(self):
        from .renumber import id_operation
        with id_operation(self):
            return self._reserve_id()

    def _reserve_id(self):
        entries = self.reservations()
        article_id = self.next_id(entries)
        entries[article_id] = date.today().isoformat()
        write_json(self.path("registry", "ids.yaml"), entries)
        return article_id

    def create(self, metadata, translation_of=""):
        from .renumber import id_operation
        with id_operation(self):
            return self._create(metadata, translation_of)

    def _create(self, metadata, translation_of=""):
        if metadata.get("language") not in self.config["languages"]:
            raise ValueError("Select a configured language.")
        if metadata.get("type") not in self.templates:
            raise ValueError("Select a configured document type.")
        for field in ("title", "owner"):
            if not metadata.get(field, "").strip():
                raise ValueError(f"{field.capitalize()} is required.")
        if metadata.get("review_on"):
            date.fromisoformat(metadata["review_on"])
        metadata = {
            **metadata,
            "status": "draft",
            "revision": 1,
            "updated_on": date.today().isoformat(),
        }
        for name, definition in self.custom_fields.items():
            value = metadata.get(name, definition.get("default"))
            if value is None:
                metadata.pop(name, None)
            else:
                kind = definition["type"]
                if not custom_value_matches(kind, value):
                    raise ValueError(f"{name}: the value must match type {kind}.")
                metadata[name] = value
        if translation_of:
            source_id, _, source_language = translation_of.partition("/")
            source, source_body = load_article(self.article_path(source_id, source_language))
            if (
                source.get("translation_of")
                or source.get("id") != source_id
                or source.get("language") != source_language
            ):
                raise ValueError("Select a valid source edition.")
            if initial_draft(source, source_body):
                raise ValueError("Save the first source revision before creating a translation.")
            if type(source.get("revision")) is not int or source["revision"] < 1:
                raise ValueError("The source edition needs a valid revision.")
            metadata["translation_of"] = source_language
            metadata["source_revision"] = source["revision"]
            article_id = source_id
        else:
            article_id = self._reserve_id()
        metadata["id"] = article_id
        path = self.article_path(article_id, metadata["language"])
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path("articles", article_id, "assets").mkdir(exist_ok=True)
        sections = self.templates[metadata["type"]]["sections"]
        body = "\n" + "\n\n".join(f"## {section}" for section in sections) + "\n"
        metadata[INITIAL_BODY] = template_body_hash(body)
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            front_matter = json.dumps(metadata, ensure_ascii=False, indent=2)
            stream.write(f"---\n{front_matter}\n---\n{body}")
        return path

    def store_image(self, article_id, filename, data):
        stem, extension = os.path.splitext(filename)
        extension = extension.lower().lstrip(".")
        extension = "jpg" if extension == "jpeg" else extension
        if (
            not 0 < len(data) <= MAX_IMAGE_BYTES
            or extension not in IMAGE_TYPES
            or not IMAGE_TYPES[extension](data)
        ):
            raise ValueError("Use a PNG, JPEG, GIF, WebP, or SVG image up to 8 MiB.")
        stem = (
            re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:64].rstrip("-")
            or "image"
        )
        folder = self.path("articles", article_id, "assets")
        folder.mkdir(exist_ok=True)
        for number in range(1, 10001):
            suffix = f"-{number}" if number > 1 else ""
            name = f"{stem}{suffix}.{extension}"
            candidate = self.path("articles", article_id, "assets", name)
            try:
                with candidate.open("xb") as stream:
                    try:
                        stream.write(data)
                    except OSError:
                        candidate.unlink(missing_ok=True)
                        raise
                return f"assets/{name}"
            except FileExistsError:
                continue
        raise ValueError("Too many images with that name.")

    def validate(self, *, only_id=None, reservations_override=None, staged=None, publication=False,
                 render_diagrams=True, replacements=None, only_paths=None, staged_articles=None):
        from collections import Counter
        from urllib.parse import unquote, urlsplit

        articles = [(path, *replacements[path], "") if replacements and path in replacements
                    else (path, metadata, body, error) for path, metadata, body, error in self.scan()]
        staged_articles = dict(staged_articles or {})
        if staged is not None:
            staged_articles[only_id] = staged
        if staged_articles:
            articles = [entry for entry in articles if entry[0].parent.name not in staged_articles]
        for article_id, incoming in staged_articles.items():
            article_folder = self.path("articles", article_id)
            for edition in sorted(incoming.glob("*.md")):
                metadata, body = load_article(edition)
                articles.append((article_folder / edition.name, metadata, body, ""))
        editions = Counter()
        by_location = {}
        sources = Counter()
        registry = self.path("registry", "ids.yaml")
        used_images = set()
        findings = []

        def report(severity, path, message):
            if ((only_id is None or path.is_relative_to(self.path("articles", only_id)))
                    and (only_paths is None or path in only_paths)):
                findings.append(
                    (severity, path.relative_to(self.root).as_posix(), message)
                )

        try:
            reservations = (
                read_mapping(registry.read_text(encoding="utf-8"))
                if reservations_override is None
                else reservations_override
            )
        except (OSError, ValueError) as error:
            report(
                "Error",
                registry,
                f"Restore or repair the reserved ID registry: {error}",
            )
            reservations = {}
        for path, metadata, _, error in articles:
            # Index all editions before checking references and translation relationships.
            if error:
                report("Error", path, f"Fix the front matter: {error}")
                continue
            by_location[(path.parent.name, path.stem)] = metadata
            if "translation_of" not in metadata:
                sources[path.parent.name] += 1
            article_id, language = metadata.get("id"), metadata.get("language")
            if isinstance(article_id, str) and isinstance(language, str):
                editions[(article_id, language)] += 1

        active_ids = {
            article_id for (article_id, _), metadata in by_location.items()
            if metadata.get("status") != "retired"
        }
        for path, metadata, body, error in articles:
            if (error or (only_id is not None and path.parent.name != only_id)
                    or (only_paths is not None and path not in only_paths)
                    or (publication and metadata.get("status") != "published")):
                continue
            article_id, language = metadata.get("id"), metadata.get("language")
            if (
                not isinstance(article_id, str)
                or not TOKEN.fullmatch(article_id)
                or article_id != path.parent.name
            ):
                report(
                    "Error",
                    path,
                    "Set id to the valid permanent ID in the parent directory name.",
                )
            elif article_id not in reservations:
                report(
                    "Error",
                    path,
                    "Record the article ID in registry/ids.yaml before publishing.",
                )
            if language not in self.config["languages"] or language != path.stem:
                report(
                    "Error",
                    path,
                    "Set language to a configured tag matching the filename.",
                )
            if (
                isinstance(article_id, str)
                and isinstance(language, str)
                and editions[(article_id, language)] > 1
            ):
                report(
                    "Error",
                    path,
                    "This ID and language occur more than once. Keep one edition per language.",
                )
            if "translation_of" not in metadata and sources[path.parent.name] > 1:
                report(
                    "Error",
                    path,
                    "Choose one source edition and link each translation to it.",
                )
            for field in ("title", "owner"):
                if (
                    not isinstance(metadata.get(field), str)
                    or not metadata[field].strip()
                ):
                    report("Error", path, f"Set a nonempty {field}.")
            for field in LIST_FIELDS:
                values = metadata.get(field, [])
                if not isinstance(values, list) or not all(
                    isinstance(value, str) and value.strip() for value in values
                ):
                    report(
                        "Error", path, f"Set {field} to an array of nonempty strings."
                    )
            for name, definition in self.custom_fields.items():
                kind = definition["type"]
                if name in metadata and not custom_value_matches(kind, metadata[name]):
                    report("Error", path, f"Set {name} to type {kind} or remove it.")
            if metadata.get("status") not in STATUSES:
                report("Error", path, "Set status to draft, published, or retired.")
            if type(metadata.get("revision")) is not int or metadata["revision"] < 1:
                report("Error", path, "Set revision to a positive integer.")
            if "source_revision_date" in metadata and not valid_source_date(metadata["source_revision_date"]):
                report("Error", path, "Use YYYY, YYYY-MM, or YYYY-MM-DD for the source revision date.")
            if "source_id" in metadata and (
                not isinstance(metadata["source_id"], str) or not TOKEN.fullmatch(metadata["source_id"])
            ):
                report("Error", path, "Use a valid source article ID.")
            for field in ("legacy_title", "cover_note"):
                if field in metadata and (not isinstance(metadata[field], str) or len(metadata[field]) > 2000):
                    report("Error", path, f"Use text of up to 2000 characters for {field}.")
            for field in ("updated_on", "review_on"):
                value = metadata.get(field)
                if field == "review_on" and (value is None or value == ""):
                    report("Warning", path, "Set a review date.")
                    continue
                try:
                    parsed = date.fromisoformat(value)
                    if parsed.isoformat() != value:
                        raise ValueError
                    if (
                        field == "review_on"
                        and parsed < date.today()
                        and metadata.get("status") != "retired"
                    ):
                        report(
                            "Warning",
                            path,
                            "Review is overdue. Review the article and set the next review date.",
                        )
                except (TypeError, ValueError):
                    report("Error", path, f"Use YYYY-MM-DD for {field}.")
            if "_kbforge_last_review" in metadata:
                review = metadata["_kbforge_last_review"]
                try:
                    if (not isinstance(review, dict) or set(review) - {"at", "outcome", "by"}
                            or review.get("outcome") not in ("unchanged", "updated", "follow-up")
                            or date.fromisoformat(review["at"]).isoformat() != review["at"]
                            or date.fromisoformat(review["at"]) > date.today()
                            or ("by" in review and (not isinstance(review["by"], str) or not review["by"].strip()))):
                        raise ValueError
                except (KeyError, ValueError, TypeError):
                    report("Error", path, "Correct the review record or remove it and record a fresh review.")
            translation = metadata.get("translation_of")
            if "translation_of" in metadata:
                source = (
                    by_location.get((path.parent.name, translation))
                    if isinstance(translation, str)
                    else None
                )
                revision = metadata.get("source_revision")
                if (
                    not source
                    or "translation_of" in source
                    or type(source.get("revision")) is not int
                ):
                    report(
                        "Error",
                        path,
                        "Point translation_of to a source edition of this article.",
                    )
                elif (
                    type(revision) is not int or not 1 <= revision <= source["revision"]
                ):
                    report(
                        "Error",
                        path,
                        "Set source_revision to the source revision used for this translation.",
                    )
                elif revision < source["revision"]:
                    report(
                        "Warning",
                        path,
                        "Translation is outdated. Review the source changes and update source_revision.",
                    )
            related = metadata.get("related", [])
            if not isinstance(related, list):
                report("Error", path, "Set related to an array of article IDs.")
            else:
                for target in related:
                    if (
                        not isinstance(target, str)
                        or target == path.parent.name
                        or not any(folder == target for folder, _ in by_location)
                    ):
                        report(
                            "Error",
                            path,
                            f"Replace invalid related article ID: {target}",
                        )
                    elif target not in active_ids and metadata.get("status") != "retired":
                        report("Warning", path, f"Review the related article {target}. All of its editions are retired.")
            article_type = metadata.get("type")
            template = (
                self.templates.get(article_type)
                if isinstance(article_type, str)
                else None
            )
            if template is None:
                report("Error", path, "Set type to a configured document type.")
            try:
                attached = original_pdf(self, path, metadata, staged=staged_articles.get(path.parent.name))
                if attached is not None:
                    used_images.add(path.parent / "assets" / attached.name)
            except (ValueError, OSError) as failure:
                report("Error", path, str(failure))

            try:
                ast = json.loads(pandoc(body, "json"))
            except ValueError as failure:
                report("Error", path, str(failure))
                continue
            if template is not None:
                headings = {
                    inline_text(block["c"][2])
                    for block in ast["blocks"]
                    if block["t"] == "Header" and block["c"][0] == 2
                }
                for heading in template["sections"]:
                    if heading not in headings:
                        report("Error", path, f"Add the required section: {heading}")
            for node in markdown_nodes(ast):
                kind, content = node["t"], node["c"]
                if is_mermaid(node):
                    if not render_diagrams:
                        continue
                    try:
                        render_mermaid(content[1])
                    except DiagramUnavailable as failure:
                        report("Warning", path, f"Mermaid diagram: {failure}")
                    except ValueError as failure:
                        report("Error", path, f"Mermaid diagram: {failure}")
                    continue
                url = content[-1][0]
                try:
                    if kind == "Image":
                        image_width(content[0])
                    parts = urlsplit(url)
                    if parts.scheme or parts.netloc:
                        if kind == "Image":
                            report(
                                "Error",
                                path,
                                "Store images in the article's assets directory.",
                            )
                        elif parts.scheme not in ("http", "https", "mailto"):
                            report(
                                "Error",
                                path,
                                f"Use an HTTP, HTTPS, mailto, or relative link: {url}",
                            )
                        continue
                    target = unquote(parts.path)
                    if not target and kind == "Link":
                        continue
                    candidate = (path.parent / target).resolve()
                    physical = candidate
                    relative = candidate.relative_to(self.root) if candidate.is_relative_to(self.root) else None
                    if relative is not None and len(relative.parts) >= 3 and relative.parts[0] == "articles":
                        incoming = staged_articles.get(relative.parts[1])
                        if incoming is not None:
                            physical = incoming.joinpath(*relative.parts[2:])
                    if (kind == "Link" and template and template.get("presentation") == "original-pdf"
                            and candidate.parent == (path.parent / "assets").resolve()
                            and candidate.name == metadata.get("original_pdf") and physical.is_file()
                            and not Path(target).is_absolute()):
                        continue  # The declared attachment is validated above and served by the article PDF route.
                    if (
                        not candidate.is_relative_to(self.root)
                        or not physical.is_file()
                        or ((path.parent.name in staged_articles or replacements and path in replacements) and (
                            parts.netloc or Path(target).is_absolute()
                            or candidate.parent.parent != self.path("articles")
                                and candidate.parent != path.parent / "assets"
                            or kind == "Link" and candidate.suffix != ".md"
                        ))
                    ):
                        report(
                            "Error",
                            path,
                            f"Fix the missing or invalid relative reference: {url}",
                        )
                        continue
                    if kind == "Image":
                        used_images.add(candidate)
                        if candidate.parent != (
                            path.parent / "assets"
                        ).resolve() or not ASSET.fullmatch(candidate.name):
                            report(
                                "Error",
                                path,
                                f"Move or rename image to match the asset convention: {url}",
                            )
                        elif candidate.suffix == ".svg":
                            sanitize_svg(read_svg(physical))
                        if not content[1]:
                            report("Warning", path, f"Add alternative text for {url}.")
                    elif publication and (
                        candidate.parent.parent != self.path("articles").resolve()
                        or candidate.suffix != ".md"
                        or by_location.get((candidate.parent.name, candidate.stem), {}).get("status") != "published"
                    ):
                        report("Error", path, f"Link to a published edition or remove this reference: {url}")
                    elif (
                        metadata.get("status") != "retired"
                        and candidate.parent.parent == self.path("articles").resolve()
                        and candidate.suffix == ".md"
                        and by_location.get((candidate.parent.name, candidate.stem), {}).get("status") == "retired"
                    ):
                        report("Warning", path, f"Review the link to a retired edition: {url}")
                except (ValueError, OSError) as failure:
                    report("Error", path, f"Invalid reference {url}: {failure}")

        if publication or only_paths is not None:
            return findings
        assets = (self.path("articles").glob("*/assets/*") if staged is None
                  else (article_folder / "assets" / path.name for path in staged.glob("assets/*")))
        for asset in assets:
            if (staged is not None or asset.is_file()) and asset.resolve() not in used_images:
                report("Info", asset, "Asset is not referenced by a scanned article.")
        return findings


def markdown_nodes(value):
    if isinstance(value, dict):
        if value.get("t") in ("Link", "Image") or is_mermaid(value):
            yield value
        for child in value.values():
            yield from markdown_nodes(child)
    elif isinstance(value, list):
        for child in value:
            yield from markdown_nodes(child)


def inline_text(nodes):
    parts = []
    for node in nodes:
        kind = node["t"]
        if kind == "Str":
            parts.append(node["c"])
        elif kind in ("Space", "SoftBreak", "LineBreak"):
            parts.append(" ")
        elif kind in ("Emph", "Strong", "Strikeout"):
            parts.append(inline_text(node["c"]))
        elif kind == "Code":
            parts.append(node["c"][1])
    return "".join(parts)
