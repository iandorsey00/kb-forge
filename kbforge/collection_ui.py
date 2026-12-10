"""Local collection manager pages. Collection paths always refer to the host computer."""

from datetime import datetime, timezone
from copy import copy
import hmac
import json
from pathlib import Path
import secrets
import subprocess

from .backup import backup_collections, backup_directory, backup_prefix, backup_schedule, last_backup
from .collection_manager import absolute_path, open_directory, outside_checkout
from .collection_restore import destination_path, preview_restore, restore_collection
from .collection_settings import (ADVANCED_FIELDS, apply_settings, collection_settings,
                                  config_fingerprint, settings_findings)
from .publishing import esc
from .workspace_ui import checkbox, display_date


def text_field(key, label, value="", **attributes):
    options = "".join(f' {name}="{esc(setting)}"' for name, setting in attributes.items())
    return f'<label>{esc(label)}<input name="{key}" value="{esc(value)}"{options}></label>'


def fields_hidden(values):
    return "".join(f'<input type="hidden" name="{esc(key)}" value="{esc(value)}">' for key, value in values.items())


def advanced_fields(config, opened):
    def mapping(key, label):
        value = json.dumps(config.get(key, {}), ensure_ascii=False, indent=2)
        return f'<label>{label}<textarea name="{key}" spellcheck="false">{esc(value)}</textarea></label>'

    policy = config.get("publication_policy", {})
    policy_fields = []
    for key, label in (("missing_review_dates", "Missing review dates"), ("overdue_reviews", "Overdue reviews"),
                       ("outdated_translations", "Outdated translations")):
        choices = "".join(f'<option value="{value}"{" selected" if policy.get(key, "") == value else ""}>{title}</option>'
                          for value, title in (("", "Default warning"), ("warn", "Warn"), ("block", "Block publication")))
        policy_fields.append(f'<label>{label}<select name="{key}">{choices}</select></label>')
    brand = config.get("workspace", {})
    return f"""<details class="collection-advanced"{" open" if opened else ""}><summary>Advanced settings</summary>
{fields_hidden({"advanced": "yes"})}
<h3>Languages and structure</h3>
{text_field("languages", "Language tags, separated by commas", ", ".join(config["languages"]))}
<p>Use JSON objects for document types and custom fields. Keep each type’s key stable when articles already use it.</p>
{mapping("templates", "Document types and required headings")}
{mapping("metadata_fields", "Custom metadata definitions")}
{text_field("default_review_days", "Default review interval in days", config.get("default_review_days", ""), type="number", min="1", max="3650")}
<h3>Publication</h3><div class="grid">{"".join(policy_fields)}</div>
<p>Use a dedicated folder for each destination. Changes take effect on the next publication.</p>
{mapping("publication_destinations", "Named publication destinations")}
<h3>Branding</h3>
<p>Use six-digit hex colors. A blank value uses the collection theme’s default.</p><div class="grid">
{text_field("workspace_name", "Workspace display name", brand.get("name", ""))}
{text_field("workspace_logo", "Logo filename in branding", brand.get("logo", ""))}
{text_field("brand_color", "Publication color", config["branding"].get("color", ""), placeholder="#245450")}
{text_field("accent", "Workspace accent", brand.get("accent", ""), placeholder="#245450")}
{text_field("navigation", "Workspace navigation color", brand.get("navigation", ""), placeholder="#243741")}
{text_field("background", "Workspace background color", brand.get("background", ""), placeholder="#f5f7f6")}</div></details>"""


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
        }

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
            example = f'{ids["prefix"]}{separator}{ids["start"]:0{ids["digits"]}d}'
            basic = ("name", "description", "prefix", "separator", "digits", "start", "directory", "hours")
            fields = (*basic, "advanced", *ADVANCED_FIELDS) if values.get("advanced") == "yes" else basic
            state = fields_hidden({key: values.get(key, "") for key in fields})
            if proposed == config:
                review = '<section class="panel"><h2>Settings preview</h2><p>No settings would change.</p></section>'
            else:
                plan = config_fingerprint(proposed)
                findings = settings_findings(self.repo, proposed)
                rows = "".join(f"<li>{esc(level)} · {esc(path)} · {esc(message)}</li>"
                               for level, path, message in findings[:30])
                issues = f'<p>{len(findings)} new validation findings</p><ul>{rows}</ul>' if findings else ""
                changed = [key for key in sorted(proposed.keys() | config.keys()) if proposed.get(key) != config.get(key)]
                changes = ", ".join(key.replace("_", " ") for key in changed)
                confirm = ('<p role="alert">Resolve the new errors before applying these settings.</p>'
                    if any(level == "Error" for level, _, _ in findings) else f"""<form method="post" action="/collection-settings">{self.form_token()}{state}
{fields_hidden({"config": current, "plan": plan, "preview": self.plan_token(current, plan)})}
{checkbox("confirm", "Apply these collection settings", control_id="settings-confirm")}
<button name="action" value="apply">Save settings</button></form>""")
                review = f"""<section class="panel"><h2>Settings preview</h2>
<dl><dt>Collection name</dt><dd>{esc(name)}</dd><dt>Description</dt><dd>{esc(description or "None")}</dd>
<dt>New ID format</dt><dd><code>{esc(example)}</code></dd>
<dt>Scheduled backups</dt><dd>{esc(backup.get("directory", "Off"))}{f' · Every {esc(backup["interval_hours"])} hours' if backup else ''}</dd></dl>
<p>Existing article IDs, reservations, and published outputs stay in place. Existing reservations still apply to new IDs.</p>
<p>Changed settings · {esc(changes)}</p>{issues}{confirm}</section>"""
        saved = '<p role="status">Collection settings saved.</p>' if values.get("saved") == "1" else ""
        form = f"""<section class="panel"><form method="post" action="/collection-settings">{self.form_token()}
{fields_hidden({"config": current})}
<h2>Identity</h2>{text_field("name", "Collection name", name, required="required", maxlength="120")}
<label>Description <textarea class="collection-description" name="description" maxlength="1000">{esc(description)}</textarea></label>
<h2>New article IDs</h2><p>Changing the format affects newly assigned IDs.</p><div class="grid collection-identifiers">
{text_field("prefix", "Prefix", ids["prefix"], required="required")}
<label>Separator <select name="separator">{options}</select></label>
{text_field("digits", "Digits", ids["digits"], type="number", min="1", max="12")}
{text_field("start", "Starting number", ids["start"], type="number", min="1")}</div>
<h2>Scheduled backups</h2><p>Leave the directory blank to turn off the schedule.</p>
{text_field("directory", "Backup directory", backup.get("directory", ""))}
{text_field("hours", "Interval in hours", backup.get("interval_hours", ""), type="number", min="1")}
{advanced_fields(proposed, action == "preview" and any(proposed.get(key) != config.get(key)
  for key in ("languages", "templates", "metadata_fields", "publication_policy", "publication_destinations", "workspace", "default_review_days")))}
<button name="action" value="preview">Preview settings</button></form></section>"""
        self.page("Collection settings", f"""<h1>Collection settings</h1>{saved}
<div class="{'workspace-grid' if review else 'collection-settings-layout'}">{form}{review}</div>
<p><a href="/collections">Back to collections</a></p>""")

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
<p><a href="/collections">Back to collections</a></p>""")

    def collection_restore(self, values):
        action = values.get("action")
        source_value, destination_value = values.get("archive", ""), values.get("destination", "")
        review = ""
        if action:
            manager = self.server.collection_manager
            source = manager.scoped(absolute_path(source_value))
            destination = manager.scoped(destination_path(absolute_path(destination_value)))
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
            plan = preview_restore(source, destination)
            state = fields_hidden({"archive": source, "destination": destination, "fingerprint": plan.fingerprint,
                                   "preview": self.restore_token(source, destination, plan.fingerprint)})
            review = f"""<section class="panel"><h2>Restore preview</h2>
<p><strong>{esc(plan.name)}</strong> · {plan.files} files · {plan.expanded_size:,} bytes after extraction</p>
<p class="collection-path">{esc(destination)}</p><form method="post" action="/collection-restore">{self.form_token()}{state}
{checkbox("confirm", "Restore this backup to the new collection folder", control_id="restore-collection-confirm")}
<button name="action" value="apply">Restore collection</button></form></section>"""
        self.page("Restore collection", f"""<h1>Restore collection</h1><p>Use a backup ZIP containing one collection. Choose an unused destination on this computer.</p>
<div class="workspace-grid"><section class="panel"><form method="post" action="/collection-restore">{self.form_token()}
{text_field("archive", "Full path to the backup ZIP", source_value, required="required")}
{text_field("destination", "Full path for the new collection folder", destination_value, required="required")}
<button name="action" value="preview">Preview restoration</button></form></section>{review}</div>
<p><a href="/collections">Back to collections</a></p>""")

    def restore_token(self, source, destination, fingerprint):
        return self.plan_token("restore", str(source.resolve()), str(destination), fingerprint)

    def plan_token(self, *values):
        target = "\0".join(values)
        return hmac.digest(self.token.encode(), target.encode(), "sha256").hex()
