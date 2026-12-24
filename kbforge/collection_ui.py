"""Local collection manager pages. Collection paths always refer to the host computer."""

from datetime import datetime, timezone
from copy import copy
import hmac
import json
from pathlib import Path
import secrets
import subprocess

from .backup import backup_collections, backup_directory, backup_prefix, backup_schedule, is_real_directory, last_backup
from .collection_manager import absolute_path, open_directory, outside_checkout
from .collection_restore import checked_backup, destination_path, restore_collection, restore_folder_name
from .collection_settings import (ADVANCED_FIELDS, apply_settings, collection_settings,
                                  config_fingerprint, settings_findings)
from .palette import HEX
from .pdf import DEFAULT_PAPER, IMAGE_SUFFIXES, PAPER_SIZES
from .publishing import esc
from .workspace_ui import checkbox, display_date


def text_field(key, label, value="", **attributes):
    options = "".join(f' {name}="{esc(setting)}"' for name, setting in attributes.items())
    return f'<label>{esc(label)}<input name="{key}" value="{esc(value)}"{options}></label>'


def fields_hidden(values):
    return "".join(f'<input type="hidden" name="{esc(key)}" value="{esc(value)}">' for key, value in values.items())


def data_field(key, label, value="", *, readonly=False):
    return (f'<label>{label}<input data-setting-field="{key}" value="{esc(value)}"'
            f'{" readonly" if readonly else ""}></label>')


def setting_rows(kind, data, label):
    def row(key="", value=None):
        values = value if isinstance(value, dict) else {}
        control = data_field("key", "Existing key" if key and kind != "publication_destinations" else "Name or key",
                             key, readonly=bool(key))
        if kind == "publication_destinations":
            control += data_field("path", "Destination folder on the host", value or "")
        else:
            control += data_field("label", "Display label", values.get("label", ""))
        if kind == "templates":
            headings = "\n".join(values.get("sections", []))
            control += f'<label>Required headings, one per line<textarea data-setting-field="sections">{esc(headings)}</textarea></label>'
            for field, title, choices in (
                ("presentation", "Presentation", (("", "Article"), ("compact", "Compact reference"),
                                                    ("original-pdf", "Original PDF"))),
                ("pdf_cover", "Generated PDF cover", (("", "Template default"), ("true", "On"), ("false", "Off"))),
                ("pdf_toc", "Generated PDF contents", (("", "Template default"), ("true", "On"), ("false", "Off"))),
                ("html_toc", "Automatic HTML contents", (("", "Template default"), ("true", "On"), ("false", "Off"))),
                ("replace_static_contents", "Replace an authored link-only contents list",
                 (("", "Template default"), ("true", "Replace in HTML"), ("false", "Keep existing contents"))),
            ):
                current = values.get(field, "")
                current = str(current).lower() if isinstance(current, bool) else current
                if field == "presentation" and current == "article":
                    current = ""
                options = "".join(f'<option value="{tag}"{" selected" if current == tag else ""}>{label}</option>'
                                  for tag, label in choices)
                control += f'<label>{title}<select data-setting-field="{field}">{options}</select></label>'
        elif kind == "metadata_fields":
            options = "".join(f'<option value="{tag}"{" selected" if values.get("type") == tag else ""}>{title}</option>'
                              for tag, title in (("string", "Text"), ("integer", "Whole number"), ("boolean", "Yes or no")))
            default = values.get("default", "")
            if isinstance(default, bool):
                default = str(default).lower()
            control += f'<label>Field type<select data-setting-field="type">{options}</select></label>'
            control += data_field("default", "Default for new articles (optional)", default)
        return (f'<fieldset data-setting-row data-original-key="{esc(key)}"><legend>{esc(key or label)}</legend>'
                f'{control}<button type="button" class="secondary" data-setting-remove hidden>Remove</button></fieldset>')

    return (f'<div data-setting-rows="{kind}">'
            f'<div data-setting-list>{"".join(row(key, value) for key, value in data.items())}</div>'
            f'<template>{row()}</template><button type="button" class="secondary" data-setting-add hidden>Add {label}</button></div>')


def color_field(key, label, value, fallback):
    value = value if isinstance(value, str) else ""
    return (f'<div class="setting-color">{text_field(key, label, value, placeholder="Use theme default", pattern="#[0-9a-fA-F]{6}")}'
            f'<input type="color" value="{esc(value if HEX.fullmatch(value) else fallback)}" '
            f'data-color-for="{key}" aria-label="Pick {esc(label.lower())}" hidden></div>')


def appearance_choice(key, label, current, choices):
    options = "".join(
        f'<option value="{value}"{" selected" if value == current else ""}>{title}</option>'
        for value, title in choices
    )
    return f'<label>{label}<select name="{key}">{options}</select></label>'


def advanced_fields(repo, config, opened):
    policy = config.get("publication_policy", {})
    policy_fields = []
    for key, label in (("missing_review_dates", "Missing review dates"), ("overdue_reviews", "Overdue reviews"),
                       ("outdated_translations", "Outdated translations")):
        choices = "".join(f'<option value="{value}"{" selected" if policy.get(key, "") == value else ""}>{title}</option>'
                          for value, title in (("", "Default warning"), ("warn", "Warn"), ("block", "Block publication")))
        policy_fields.append(f'<label>{label}<select name="{key}">{choices}</select></label>')
    brand = config.get("workspace", {})
    publishing = config.get("publishing", {})
    visibility = (("show", "Show name"), ("hide", "Show logo only"))
    logo = brand.get("logo", "")
    images = {path.name for path in repo.path("branding").glob("*")
              if path.is_file() and not path.is_symlink() and path.suffix.lower() in IMAGE_SUFFIXES}
    logo_options = "".join(f'<option value="{esc(value)}"{" selected" if value == logo else ""}>{esc(value or "Theme default")}</option>'
                           for value in ("", *sorted((images | {logo}) - {""})))
    return f"""<details class="collection-advanced"{" open" if opened else ""}><summary>Advanced settings</summary>
{fields_hidden({"advanced": "yes"})}
<details><summary>Supported languages and article structure</summary>
{text_field("languages", "Language tags, separated by commas", ", ".join(config["languages"]))}
<h3>Document types</h3><p>Required headings are checked when articles are validated. Existing articles refer to the type’s key.</p>
{setting_rows("templates", config.get("templates", {}), "document type")}
<label>Owner for reviewed source drafts<select name="source_author_as_owner">
<option value="no"{"" if brand.get("source_author_as_owner") else " selected"}>Enter an owner</option>
<option value="yes"{" selected" if brand.get("source_author_as_owner") else ""}>Use the credited author when owner is blank</option>
</select></label>
<h3>Custom fields</h3><p>Choose the extra information authors can record on an article.</p>
{setting_rows("metadata_fields", config.get("metadata_fields", {}), "custom field")}</details>
<details><summary>Publication checks and destinations</summary><div class="grid">{"".join(policy_fields)}</div>
<p>Choose which review issues block a release. Use a dedicated folder for each destination. Destination changes take effect at the next publication.</p>
{setting_rows("publication_destinations", config.get("publication_destinations", {}), "destination")}</details>
<details><summary>Workspace and publication appearance</summary>
<p>Leave a color blank to inherit the theme default.</p><div class="grid">
{text_field("workspace_name", "Workspace display name", brand.get("name", ""))}
<label>Workspace logo<select name="workspace_logo">{logo_options}</select></label>
{appearance_choice("workspace_show_name", "Workspace name with logo", "show" if brand.get("show_name", True) else "hide", visibility)}
{appearance_choice("article_show_name", "Collection name with article logo", "show" if config["branding"].get("show_name", True) else "hide", visibility)}
{appearance_choice("pdf_paper", "PDF paper size", publishing.get("paper", DEFAULT_PAPER), ((size, size) for size in PAPER_SIZES))}
{appearance_choice("pdf_layout", "PDF layout", publishing.get("pdf_layout", "standard"), (("standard", "Standard"), ("centered-tiles", "Centered artwork")))}
{color_field("brand_color", "Publication color", config["branding"].get("color", ""), "#245450")}
{color_field("accent", "Workspace accent", brand.get("accent", ""), "#245450")}
{color_field("navigation", "Workspace navigation color", brand.get("navigation", ""), "#243741")}
{color_field("background", "Workspace background color", brand.get("background", ""), "#f5f7f6")}</div></details></details>"""


SETTINGS_LABELS = {
    "branding": "Collection branding", "workspace": "Workspace appearance", "description": "Collection description",
    "identifiers": "New article IDs", "scheduled_backup": "Scheduled backups", "directory": "Backup folder",
    "interval_hours": "Interval in hours", "default_review_days": "Suggested review interval in days",
    "languages": "Supported languages", "templates": "Document types", "metadata_fields": "Custom fields",
    "publication_policy": "Publication checks", "publication_destinations": "Publication destinations",
    "publishing": "PDF publishing", "paper": "Paper size", "pdf_layout": "Page layout", "show_name": "Show name with logo",
}
SETTINGS_IMPACT = {
    "branding": "Collection identity updates in the workspace. Published copies reflect branding changes after the next release.",
    "identifiers": "The new format applies when assigning new IDs. Existing article IDs and reservations stay in place.",
    "scheduled_backup": "The next scheduled backup uses these settings. Existing archives stay in their original locations.",
    "default_review_days": "New drafts and newly recorded reviews use this suggestion. Existing review dates stay in place.",
    "languages": "The language list changes which editions authors can create.",
    "templates": "Authors use the revised document types. Required headings are checked during validation.",
    "metadata_fields": "The editor uses the revised fields and defaults. Existing article metadata stays in the source.",
    "publication_policy": "These rules take effect the next time you check whether a release can be published.",
    "publication_destinations": "Future publications use the selected folders. Existing releases remain at their previous locations.",
    "workspace": "These changes affect the workspace and future published sites.",
    "publishing": "New PDF exports use these settings.",
}


def settings_review(before, after):
    def display(value, section):
        if value is None:
            return "Default" if section in ("publication_policy", "workspace") else "Unset"
        if isinstance(value, list):
            return ", ".join(map(str, value)) or "None"
        return str(value)

    def changes(old, new, path=()):
        if old == new:
            return
        if isinstance(old, dict) or isinstance(new, dict):
            old = old if isinstance(old, dict) else {}
            new = new if isinstance(new, dict) else {}
            for key in sorted(old.keys() | new.keys()):
                yield from changes(old.get(key), new.get(key), (*path, key))
        else:
            yield path, old, new

    items = list(changes(before, after))
    rows = []
    for keys, old, new in items:
        label = " › ".join(SETTINGS_LABELS.get(key, key.replace("_", " ").capitalize()) for key in keys)
        rows.append(f'<tr><th scope="row">{esc(label)}</th><td>{esc(display(old, keys[0]))}</td>'
                    f'<td>{esc(display(new, keys[0]))}</td></tr>')
    impact = dict.fromkeys(keys[0] for keys, _, _ in items)
    consequences = "".join(f'<li>{SETTINGS_IMPACT[key]}</li>' for key in impact if key in SETTINGS_IMPACT)
    return (f'<div class="table-scroll" tabindex="0" role="region" aria-label="Before and after settings">'
            f'<table><thead><tr><th scope="col">Setting</th><th scope="col">Before</th><th scope="col">After</th></tr></thead>'
            f'<tbody>{"".join(rows)}</tbody></table></div>'
            + (f'<h3>What will happen</h3><ul>{consequences}</ul>' if consequences else ""))


class CollectionPages:
    def collection_routes(self):
        if not getattr(self.server, "collection_manager", None):
            return {}
        return {
            ("GET", "/collections"): self.collections,
            ("POST", "/collections"): self.change_collection,
            ("GET", "/collection-settings"): lambda values: self.collection_settings_page({"saved": values.get("saved")}),
            ("POST", "/collection-settings"): self.collection_settings_page,
            ("GET", "/collection-backups"): lambda _: self.collection_backups({}),
            ("POST", "/collection-backups"): self.collection_backups,
            ("GET", "/collection-restore"): lambda _: self.collection_restore({}),
            ("POST", "/collection-restore"): self.collection_restore,
            ("POST", "/restore-chooser"): self.restore_chooser,
        }

    def settings_home(self, _):
        manager = getattr(self.server, "collection_manager", None)
        local = ""
        if manager:
            local = f"""<section class="panel"><h2>Collection</h2>
<p><a href="/collection-settings">Edit collection settings</a></p>
<p><a href="/collections">Open or create another collection</a></p>
<details><summary>Collection folder on the host</summary>
<p class="collection-path"><code>{esc(self.repo.root)}</code></p></details></section>
<section class="panel"><h2>Backups and recovery</h2>
<p><a href="/collection-backups">Create or review backups</a></p>
<p><a href="/collection-restore">Restore a collection from a backup</a></p></section>"""
        label = self.update_label()
        available = ' class="update-available"' if label == "Update app…" else ""
        self.page("Settings", f"""<h1>Settings</h1>
<div class="workspace-grid">{local}{self.source_profiles_settings_panel()}<section class="panel"><h2>Application</h2>
<p><a href="/updates" id="updates-link" aria-live="polite"{available}>{esc(label)}</a></p></section></div>""")

    def restore_start(self):
        manager = self.server.collection_manager
        return manager.scope or (self.repo.root.parent if self.repo else Path.home())

    def restore_chooser(self, values):
        manager = self.server.collection_manager
        folder = manager.scoped(absolute_path(values["folder"])) if values.get("folder") else self.restore_start()
        mode = values.get("mode")
        if mode not in ("archive", "parent") or not folder.is_dir():
            raise ValueError("Choose a folder on the computer running KB Forge.")
        entries = []
        for entry in sorted(folder.iterdir(), key=lambda path: path.name.casefold()):
            if entry.is_symlink() or (entry.is_dir() and not is_real_directory(entry)):
                continue
            if entry.is_dir():
                entries.append({"name": entry.name, "path": str(entry), "directory": True})
            elif mode == "archive" and entry.suffix.lower() == ".zip" and entry.is_file():
                entries.append({"name": entry.name, "path": str(entry), "directory": False})
            if len(entries) > 500:
                break
        parent = folder.parent if folder.parent != folder and folder != manager.scope else None
        self.send_content(json.dumps({
            "folder": str(folder), "parent": str(parent) if parent else None, "entries": entries[:500],
            "truncated": len(entries) > 500,
        }), content_type="application/json")

    def collections(self, _):
        active = ""
        manager = self.server.collection_manager
        if self.repo:
            name = self.repo.config["branding"]["name"]
            description = self.repo.config.get("description", "")
            active = f"""<section class="panel">
<h2>Active collection</h2><p><strong>{esc(name)}</strong></p><p class="collection-path">{esc(self.repo.root)}</p>
{f'<p>{esc(description)}</p>' if description else ''}
<div class="toolbar"><a class="button" href="/">Open dashboard</a>
<a class="button secondary" href="/collection-settings">Settings</a>
<a class="button secondary" href="/collection-backups">Backups</a>
<form method="post" action="/collections">{self.form_token()}<button class="secondary" name="action" value="folder">Open folder on host</button></form>
</div></section>"""
        recent = []
        for entry in manager.recent():
            if self.repo and Path(entry["path"]) == self.repo.root:
                continue
            recent.append(f"""<li><form method="post" action="/collections">{self.form_token()}
{fields_hidden({"path": entry["path"]})}
<button class="secondary" name="action" value="open">{esc(entry["name"])}</button>
<span class="muted collection-path">{esc(entry["path"])}</span></form></li>""")
        recent_list = ('<ul class="collection-recents">' + "".join(recent) + '</ul>') if recent else '<p class="muted">No other recent collections.</p>'
        self.page("Collections", f"""<h1>Collections</h1>
<p>Save outstanding edits before opening another collection. Other tabs keep their original collection and can finish their own work.</p>
{active}<div class="workspace-grid">
<section class="panel"><h2>Open a collection</h2>
<form method="post" action="/collections">{self.form_token()}
{text_field("path", "Full path to an existing collection", required="required")}
<button name="action" value="open">Open collection</button></form>
<h3>Recent collections</h3>{recent_list}</section>
<section class="panel"><h2>Create a collection</h2>
<form method="post" action="/collections">{self.form_token()}
{text_field("path", "Full path for a new folder", required="required")}
{text_field("name", "Collection name", required="required", maxlength="120")}
<details><summary>Language and article IDs</summary><div class="grid">
{text_field("language", "Language tag", "en-US")}
{text_field("prefix", "Article ID prefix", "KB")}
{text_field("digits", "Number of digits", "5", type="number", min="1", max="12")}
</div></details>
<button name="action" value="create">Create collection</button></form></section></div>
<p><a href="/collection-restore">Restore a collection from a backup</a></p>""")

    def change_collection(self, values):
        manager = self.server.collection_manager
        action = values.get("action")
        path = values.get("path", "")
        if action == "folder" and self.repo:
            try:
                open_directory(self.repo.root)
            except (OSError, subprocess.SubprocessError) as error:
                raise ValueError("This host could not open the folder. Copy the collection path and open it in your file manager.") from error
            self.redirect("/collections")
            return
        if action == "open":
            self.open_workspace(manager.open(path))
        elif action == "create":
            try:
                digits = int(values.get("digits", "5"))
            except ValueError:
                raise ValueError("Enter the number of digits for new article IDs.") from None
            self.open_workspace(manager.create(path, values.get("name", ""), values.get("prefix", "KB"),
                                               digits, values.get("language", "en-US")))
        else:
            raise ValueError("Choose a collection action.")

    def open_workspace(self, url):
        # Keep the form response on its own origin. The link opens the other loopback workspace.
        self.page("Opening collection", f'<h1>Opening collection</h1><p><a href="{esc(url)}" '
                  'data-open-collection>Continue to the selected collection</a></p>')

    def collection_settings_page(self, values):
        if not self.repo:
            raise ValueError("Open a collection first.")
        config = self.repo.config
        current = config_fingerprint(config)
        action = values.get("action")
        if action and values.get("config") != current:
            raise ValueError("Collection settings changed after preview. No changes were applied. Reopen the settings.")
        if action == "apply":
            if values.get("confirm") != "yes":
                raise ValueError("Confirm the settings shown in the preview.")
            plan = values.get("plan", "")
            if not secrets.compare_digest(self.plan_token(current, plan), values.get("preview", "")):
                raise ValueError("Preview these settings before applying them.")
            apply_settings(self.repo, values, current, plan)
            self.redirect("/collection-settings?saved=1")
            return
        proposed = collection_settings(self.repo, values) if action == "preview" else config
        if action == "preview":
            candidate = copy(self.repo)
            candidate.config = proposed
            self.server.collection_manager.check_output_paths(candidate)
        ids = proposed["identifiers"]
        backup = proposed.get("scheduled_backup", {})
        name = proposed["branding"]["name"]
        description = proposed.get("description", "")
        separator = ids["separator"]
        options = "".join(f'<option value="{mark}"{" selected" if mark == separator else ""}>{label}</option>'
                          for mark, label in (("-", "Hyphen"), ("_", "Underscore")))
        review = ""
        if action == "preview":
            basic = ("name", "description", "prefix", "separator", "digits", "start", "directory", "hours")
            fields = (*basic, "advanced", *ADVANCED_FIELDS) if values.get("advanced") == "yes" else basic
            state = fields_hidden({key: values.get(key, "") for key in fields})
            if proposed == config:
                review = '<section class="panel" id="settings-preview"><h2>Settings preview</h2><p>No settings would change.</p></section>'
            else:
                plan = config_fingerprint(proposed)
                findings = settings_findings(self.repo, proposed)
                rows = "".join(f"<li>{esc(level)} · {esc(path)} · {esc(message)}</li>"
                               for level, path, message in findings[:30])
                issues = f'<p>{len(findings)} new validation findings</p><ul>{rows}</ul>' if findings else ""
                confirm = ('<p role="alert">Resolve the new errors before applying these settings.</p>'
                    if any(level == "Error" for level, _, _ in findings) else f"""<form method="post" action="/collection-settings">{self.form_token()}{state}
{fields_hidden({"config": current, "plan": plan, "preview": self.plan_token(current, plan)})}
{checkbox("confirm", "Apply these collection settings", control_id="settings-confirm")}
<button name="action" value="apply">Save settings</button></form>""")
                review = f"""<section class="panel" id="settings-preview"><h2>Settings preview</h2>
{settings_review(config, proposed)}{issues}{confirm}</section>"""
        saved = '<p role="status">Collection settings saved.</p>' if values.get("saved") == "1" else ""
        form = f"""<section class="panel"><form method="post" action="/collection-settings#settings-preview" data-settings-form>{self.form_token()}
{fields_hidden({"config": current, "settings_rows": ""})}
<h2>Identify this collection</h2>{text_field("name", "Collection name", name, required="required", maxlength="120")}
<label>Description <textarea class="collection-description" name="description" maxlength="1000">{esc(description)}</textarea></label>
<h2>Plan article reviews</h2><p>Suggest a review date for new drafts and when an article is reviewed.</p>
{text_field("default_review_days", "Suggested interval in days", proposed.get("default_review_days", ""), type="number", min="1", max="3650")}
<details><summary>Set the format for new article IDs</summary><p>Changing the format affects newly assigned IDs.</p><div class="grid collection-identifiers">
{text_field("prefix", "Prefix", ids["prefix"], required="required")}
<label>Separator <select name="separator">{options}</select></label>
{text_field("digits", "Digits", ids["digits"], type="number", min="1", max="12")}
{text_field("start", "Starting number", ids["start"], type="number", min="1")}</div></details>
<details><summary>Schedule collection backups</summary><p>Leave the folder blank to turn off the schedule.</p>
{text_field("directory", "Backup directory", backup.get("directory", ""))}
{text_field("hours", "Interval in hours", backup.get("interval_hours", ""), type="number", min="1")}</details>
{advanced_fields(self.repo, proposed, action == "preview" and any(proposed.get(key) != config.get(key)
  for key in ("languages", "templates", "metadata_fields", "publication_policy", "publication_destinations",
              "workspace", "branding", "publishing", "default_review_days")))}
<button name="action" value="preview">Preview settings</button></form></section>"""
        self.page("Collection settings", f"""<h1>Collection settings</h1>{saved}
<div class="{'workspace-grid' if review else 'collection-settings-layout'}">{form}{review}</div>
<p><a href="/settings">Back to settings</a></p>""")

    def collection_backups(self, values):
        if not self.repo:
            raise ValueError("Open a collection first.")
        schedule = backup_schedule(self.repo)
        message = ""
        if values.get("action") == "backup":
            target = self.server.collection_manager.scoped(outside_checkout(absolute_path(values.get("directory", ""))))
            target = backup_directory(target)
            if not target.is_dir():
                raise ValueError("Choose an existing backup directory.")
            timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            output = target / f"{backup_prefix(self.repo.root)}manual-{timestamp}-{secrets.token_hex(4)}.zip"
            backup_collections(self.repo.root, output)
            message = f'<p role="status">Backup created and verified. <span class="collection-path">{esc(output)}</span></p>'
        recent = []
        if schedule and schedule[0].is_dir():
            prefix = backup_prefix(self.repo.root)
            recent = [path.name for path in sorted(schedule[0].glob(prefix + "*.zip"), reverse=True)
                      if path.is_file() and not path.is_symlink()][:20]
        history = '<ul>' + "".join(f"<li>{esc(name)}</li>" for name in recent) + '</ul>' if recent else '<p>No archives found in the configured directory.</p>'
        directory = values.get("directory", "") or (str(schedule[0]) if schedule else "")
        last = last_backup(self.repo)
        self.page("Collection backups", f"""<h1>Collection backups</h1>{message}
<p class="muted collection-path">{esc(self.repo.root)}</p><div class="workspace-grid">
<section class="panel"><h2>Back up now</h2><dl>
<dt>Last successful backup</dt><dd>{esc(display_date(last, time=True) if last else "No successful backup recorded")}</dd>
<dt>Scheduled backup directory</dt><dd class="collection-path">{esc(schedule[0] if schedule else "Not configured")}</dd></dl>
<form method="post" action="/collection-backups">{self.form_token()}
{text_field("directory", "Existing destination directory on this computer", directory, required="required")}
<button name="action" value="backup">Create and verify backup</button></form></section>
<section class="panel"><h2>Recent archives</h2>{history}
<p><a href="/collection-restore">Restore a backup to a new folder</a></p></section></div>
<p>Collection backups contain article sources and assets, settings, reserved IDs, revision history, and Trash. Manage the active published release from Publication manager.</p>
<p><a href="/settings">Back to settings</a></p>""")

    def collection_restore(self, values):
        action = values.get("action")
        source_value = values.get("archive", "")
        parent_value = values.get("parent", str(self.restore_start()))
        folder_value = values.get("folder_name", "")
        back = ('<a href="/collection-backups">Back to backups</a>' if self.repo
                else '<a href="/collections">Back to collections</a>')
        review = ""
        if action:
            manager = self.server.collection_manager
            requested = absolute_path(source_value)
            if requested.is_symlink():
                raise ValueError("Choose a backup ZIP file on the host.")
            source = manager.scoped(requested)
            if action == "preview":
                with checked_backup(source) as (plan, _):
                    default_folder = plan.folder.encode("utf-8")[:230].decode("utf-8", errors="ignore")
                folder_value = folder_value.strip() or default_folder + "-restored"
            elif action != "apply":
                raise ValueError("Choose preview or confirm restoration.")
            parent = manager.scoped(absolute_path(parent_value))
            folder_value = restore_folder_name(folder_value.strip())
            destination = manager.scoped(destination_path(parent / folder_value))
            if any(root and destination.is_relative_to(root) for root in manager.servers):
                raise ValueError("Restore to a location outside the open collections.")
            if action == "apply":
                fingerprint = values.get("fingerprint", "")
                expected = self.restore_token(source, destination, fingerprint)
                if values.get("confirm") != "yes" or not secrets.compare_digest(expected, values.get("preview", "")):
                    raise ValueError("Preview and confirm the backup before restoring it.")
                root = restore_collection(source, destination, fingerprint)
                self.page("Collection restored", f"""<h1>Collection restored</h1>
<p class="collection-path">{esc(root)}</p>
<p>Review the restored collection’s backup schedule and publication destinations before using them.</p>
<form method="post" action="/collections">{self.form_token()}{fields_hidden({"path": root})}
<button name="action" value="open">Open restored collection</button></form>
<p><a href="/collections">Back to collections</a></p>""")
                return
            state = fields_hidden({"archive": source, "parent": parent, "folder_name": folder_value, "fingerprint": plan.fingerprint,
                                   "preview": self.restore_token(source, destination, plan.fingerprint)})
            review = f"""<section class="panel"><h2>Restore preview</h2>
<p><strong>{esc(plan.name)}</strong> · {plan.files} files · {plan.expanded_size:,} bytes after extraction</p>
<dl><dt>Backup ZIP</dt><dd class="collection-path">{esc(source)}</dd>
<dt>New collection folder</dt><dd class="collection-path">{esc(destination)}</dd></dl>
<p>KB Forge will create <strong>{esc(folder_value)}</strong> inside the selected parent folder. Existing folders are protected.</p>
<form method="post" action="/collection-restore">{self.form_token()}{state}
{checkbox("confirm", "Restore this backup to the new collection folder", control_id="restore-collection-confirm")}
<button name="action" value="apply">Restore collection</button></form></section>"""
        self.page("Restore collection", f"""<h1>Restore collection</h1>
<p>Choose a ZIP containing one collection. KB Forge creates a new collection folder inside the parent folder you select.</p>
<p class="muted">The chooser shows files and folders on the computer running KB Forge. If your browser is on another computer, copy the ZIP to the host first.</p>
<div class="workspace-grid"><section class="panel"><form method="post" action="/collection-restore" data-restore-form>{self.form_token()}
{text_field("archive", "Backup ZIP on the host", source_value, required="required")}
<button type="button" class="secondary" data-restore-choose="archive" hidden>Browse backup files</button>
{text_field("parent", "Destination parent folder on the host", parent_value, required="required")}
<button type="button" class="secondary" data-restore-choose="parent" hidden>Browse destination folders</button>
{text_field("folder_name", "New collection folder name", folder_value, placeholder="Use the backup folder name with -restored", maxlength="240")}
<button name="action" value="preview">Preview restoration</button></form></section>{review}</div>
<dialog data-restore-dialog aria-labelledby="restore-chooser-title">
<h2 id="restore-chooser-title"></h2>
<p class="collection-path" data-restore-location role="status" tabindex="-1"></p>
<div class="toolbar"><button type="button" class="secondary" data-restore-up>Parent folder</button>
<button type="button" data-restore-select>Use this parent folder</button>
<form method="dialog"><button class="secondary">Cancel</button></form></div>
<ul class="restore-entries" data-restore-entries></ul></dialog>
<p>{back}</p>""")

    def restore_token(self, source, destination, fingerprint):
        return self.plan_token("restore", str(source.resolve()), str(destination), fingerprint)

    def plan_token(self, *values):
        target = "\0".join(values)
        return hmac.digest(self.token.encode(), target.encode(), "sha256").hex()
