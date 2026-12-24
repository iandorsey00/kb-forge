"""Preview and save frequently used settings in the canonical collection file."""

from copy import copy, deepcopy
from hashlib import sha256
import json
from pathlib import Path
from datetime import date, timedelta

from .backup import backup_directory
from .presentation import validate_presentation
from .repository import read_mapping, validate_identifiers, write_json
from .renumber import id_operation

ADVANCED_FIELDS = ("languages", "templates", "metadata_fields", "publication_destinations",
                   "default_review_days", "missing_review_dates", "overdue_reviews", "outdated_translations",
                   "workspace_name", "accent", "navigation", "background", "brand_color", "workspace_logo",
                   "settings_rows", "source_author_as_owner", "workspace_show_name", "article_show_name",
                   "pdf_paper", "pdf_layout")


def suggested_review_date(repo):
    days = repo.config.get("default_review_days")
    return (date.today() + timedelta(days=days)).isoformat() if type(days) is int and 1 <= days <= 3650 else ""


def review_interval(raw):
    if not raw:
        return None
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 4 or not 1 <= int(raw) <= 3650:
        raise ValueError("Use a review interval from 1 to 3,650 days.")
    return int(raw)


def settings_mapping(key, original, rows):
    if not isinstance(rows, list):
        raise ValueError("Reopen the collection settings and try again.")
    mapping = {}
    for row in rows:
        name = row["key"].strip()
        if not name or name in mapping:
            raise ValueError("Give each document type, custom field, and destination a unique name or key.")
        previous = original.get(row.get("original"), {})
        if key == "publication_destinations":
            mapping[name] = row["path"].strip()
            continue
        entry = dict(previous)
        label = row["label"]
        if label.strip():
            entry["label"] = label
        else:
            entry.pop("label", None)
        if key == "templates":
            entry["sections"] = [heading for heading in row["sections"].splitlines() if heading.strip()]
            if "presentation" in row:
                if row["presentation"]:
                    entry["presentation"] = row["presentation"]
                else:
                    entry.pop("presentation", None)
            for field in ("pdf_cover", "pdf_toc", "html_toc", "replace_static_contents"):
                if field in row:
                    if row[field] in ("true", "false"):
                        entry[field] = row[field] == "true"
                    elif row[field] == "":
                        entry.pop(field, None)
                    else:
                        raise ValueError(f"Choose a valid {field} setting.")
            validate_presentation(entry)
        else:
            entry["type"] = kind = row["type"]
            value = row["default"]
            if not value.strip():
                entry.pop("default", None)
            elif kind == "integer":
                try:
                    entry["default"] = int(value)
                except ValueError:
                    raise ValueError(f"Enter a whole-number default for {name}.") from None
            elif kind == "boolean":
                if value not in ("true", "false"):
                    raise ValueError(f"Choose Yes or No as the default for {name}.")
                entry["default"] = value == "true"
            else:
                entry["default"] = value
        mapping[name] = entry
    return mapping


def advanced_settings(repo, config, values):
    from .palette import HEX
    from .pdf import DEFAULT_PAPER, IMAGE_SUFFIXES, PAPER_SIZES, PDF_LAYOUTS, theme_asset
    from .publication import POLICY, publication_policy
    from .site_release import destination_for

    config["languages"] = [value.strip() for value in values["languages"].split(",") if value.strip()]
    if len(set(lang.casefold() for lang in config["languages"])) != len(config["languages"]):
        raise ValueError("Use each language tag once.")
    structured = read_mapping(values.get("settings_rows") or "{}")
    for key, label in (("templates", "Document types"), ("metadata_fields", "Custom metadata"),
                       ("publication_destinations", "Publication destinations")):
        try:
            mapping = (settings_mapping(key, config.get(key, {}), structured[key]) if key in structured
                       else read_mapping(values[key]) if values.get(key) else config.get(key, {}))
        except ValueError as error:
            raise ValueError(f"{label}: enter a valid JSON object. {error}") from error
        if key == "templates" and mapping != config.get(key) and (not mapping or any(
            not isinstance(template, dict) or "label" in template and
            (not isinstance(template["label"], str) or not template["label"].strip())
            or not isinstance(template.get("sections"), list)
            or any(not isinstance(heading, str) or not heading.strip() for heading in template["sections"])
            for template in mapping.values()
        )):
            raise ValueError("Configure at least one document type with a label and a list of required headings.")
        if mapping or key in config:
            config[key] = mapping
        if key == "templates":
            for template in mapping.values():
                validate_presentation(template)
    if interval := review_interval(values["default_review_days"].strip()):
        config["default_review_days"] = interval
    else:
        config.pop("default_review_days", None)
    policy = {key: values[key] for key in POLICY if values[key]}
    if policy or "publication_policy" in config:
        config["publication_policy"] = policy
    publication_policy(config)
    sections = {"workspace": {"name": "workspace_name", "accent": "accent", "navigation": "navigation",
                              "background": "background", "logo": "workspace_logo"},
                "branding": {"color": "brand_color"}}
    for section, fields in sections.items():
        current = dict(config.get(section, {}))
        if section == "workspace" and values.get("source_author_as_owner") in ("yes", "no"):
            current["source_author_as_owner"] = values["source_author_as_owner"] == "yes"
        visibility = values.get("workspace_show_name" if section == "workspace" else "article_show_name", "")
        if visibility not in ("", "show", "hide"):
            raise ValueError("Choose a valid name display setting.")
        if visibility == "hide":
            current["show_name"] = False
        elif visibility == "show":
            current.pop("show_name", None)
        for key, field in fields.items():
            value = values[field].strip()
            if value and value != current.get(key) and key in ("accent", "navigation", "background", "color") and not HEX.fullmatch(value):
                raise ValueError(f"Use a six-digit hex color for {field.replace('_', ' ')}.")
            if value and value != current.get(key) and key == "logo":
                theme_asset(repo, value, IMAGE_SUFFIXES)
            if len(value) > 120:
                raise ValueError("Use up to 120 characters for workspace branding values.")
            if value:
                current[key] = value
            else:
                current.pop(key, None)
        if current or section in config:
            config[section] = current
    publishing = dict(config.get("publishing", {}))
    for key, allowed, default in (("paper", PAPER_SIZES, DEFAULT_PAPER), ("pdf_layout", PDF_LAYOUTS, "standard")):
        value = values.get("pdf_paper" if key == "paper" else key, "")
        if value and value not in allowed:
            raise ValueError(f"Choose a valid publishing {key.replace('_', ' ')}.")
        if value and value != publishing.get(key, default):
            publishing[key] = value
    if publishing or "publishing" in config:
        config["publishing"] = publishing
    candidate = copy(repo)
    candidate.config = config
    candidate.validate_config()
    paths = set()
    if config.get("publication_destinations") == repo.config.get("publication_destinations"):
        return
    for name in config.get("publication_destinations", {}):
        path = destination_for(candidate, name)
        if any(path.is_relative_to(other) or other.is_relative_to(path) for other in paths):
            raise ValueError("Use separate folders for publication destinations.")
        paths.add(path)


def settings_findings(repo, config):
    if all(repo.config.get(key) == config.get(key) for key in ("languages", "templates", "metadata_fields")):
        return []
    candidate = copy(repo)
    candidate.config = config
    candidate.validate_config()
    prior = set(repo.validate(render_diagrams=False))
    return [row for row in candidate.validate(render_diagrams=False) if row not in prior]


def config_fingerprint(config):
    return sha256(json.dumps(config, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def collection_settings(repo, values):
    config = deepcopy(repo.config)
    name, description = values.get("name", "").strip(), values.get("description", "").strip()
    if not name or len(name) > 120 or len(description) > 1000:
        raise ValueError("Use a collection name up to 120 characters and a description up to 1,000 characters.")
    config["branding"]["name"] = name
    if description:
        config["description"] = description
    else:
        config.pop("description", None)
    try:
        identifiers = {**config["identifiers"], "prefix": values.get("prefix", "").strip(),
                       "separator": values.get("separator", ""),
                       "digits": int(values.get("digits", "")), "start": int(values.get("start", ""))}
        validate_identifiers(identifiers)
    except (TypeError, ValueError):
        raise ValueError("Set a valid prefix, separator, digit count, and starting number.") from None
    config["identifiers"] = identifiers
    directory, hours = values.get("directory", "").strip(), values.get("hours", "").strip()
    if directory:
        if not hours.isascii() or not hours.isdecimal() or len(hours) > 7 or int(hours) < 1:
            raise ValueError("Set a positive backup interval in hours.")
        backup_directory(repo.root / Path(directory).expanduser())
        config["scheduled_backup"] = {**config.get("scheduled_backup", {}), "directory": directory, "interval_hours": int(hours)}
    else:
        config.pop("scheduled_backup", None)
    if values.get("advanced") == "yes":
        advanced_settings(repo, config, values)
    return config


def apply_settings(repo, values, expected_config, expected_plan):
    from .repository import Repository

    with id_operation(repo):
        latest = Repository(repo.root)
        if config_fingerprint(latest.config) != expected_config:
            raise ValueError("Collection settings changed after preview. No changes were applied. Reopen the settings.")
        config = collection_settings(latest, values)
        if config_fingerprint(config) != expected_plan:
            raise ValueError("Preview these settings before applying them.")
        if any(level == "Error" for level, _, _ in settings_findings(latest, config)):
            raise ValueError("These settings would introduce article validation errors. Preview settings again.")
        if config != latest.config:
            write_json(latest.path("kbforge.yaml"), config)
        return config
