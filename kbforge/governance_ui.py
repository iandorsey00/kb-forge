"""Workspace maintenance and governance screens."""

import json
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlencode

from . import bulk, publication
from .governance import OUTCOMES, REVIEWS, assess, record_review
from .repository import Repository, STATUSES, parse_article
from .renumber import id_operation
from .site_release import destination_for, release_history, rollback_site
from .history import compare, history_entries, restore, restore_signature
from .lifecycle import list_trash
from .management import brief_value, hidden, section, table
from .publishing import article_url, esc
from .workspace_ui import alert, checkbox


def date_display(value):
    return datetime.fromisoformat(value).astimezone().strftime('%Y-%m-%d %H:%M %Z')


class Governance:
    def revision_history(self, values):
        path = self.path_from(values)
        article_id, language = path.parent.name, path.stem
        identity = urlencode({"id": article_id, "language": language})
        back = f'<a href="{esc(article_url(path))}">Back to article</a>'
        if ref := values.get("snapshot"):
            record, fields, markdown, assets, metadata = compare(self.repo, article_id, language, ref)
            info = (f'<p>{esc(record.get("summary", ""))} · {esc(record.get("at", ""))}</p>'
                    f'<p>Saved revision {esc(metadata.get("revision", ""))} · {esc(record.get("attribution") or "Attribution unavailable")}</p>')
            differences = (table(("Field", "Snapshot", "Current"),
                                 [(key, brief_value(old), brief_value(new)) for key, old, new in fields])
                           if fields else '<p>Metadata is identical.</p>')
            text = f'<pre>{esc(markdown)}</pre>' if markdown else '<p>No changes in the displayed Markdown.</p>'
            asset_list = table(("Asset", "Change since snapshot"), assets) if assets else '<p>Assets are identical.</p>'
            form = ""
            if path.is_file():
                form = f"""<form class="panel" method="post" action="/history">{self.form_token()}
{hidden("id",article_id)}{hidden("language",language)}{hidden("snapshot",ref)}
{hidden("signature",restore_signature(self.repo,article_id,language,ref))}
<p>Restore this edition’s Markdown, metadata and referenced assets as a new revision.
Other language editions and the current lifecycle status stay in place.</p>
{checkbox("confirm","Restore this version as a new revision",control_id="restore-edition")}
<button>Restore edition</button></form>"""
            self.page("Compare revisions", f'<h1>Compare revisions</h1><p><a href="/history?{esc(identity)}">All revisions</a></p>'
                      f'{info}{section("Metadata",differences,expanded=True)}{section("Markdown",text)}'
                      f'{section("Assets",asset_list)}{form}')
            return
        rows = []
        for ref, folder, record in history_entries(self.repo, article_id):
            if (folder / path.name).is_file():
                query = identity + "&" + urlencode({"snapshot": ref})
                rows.append(f'<li class="panel"><a href="/history?{esc(query)}"><strong>{esc(record.get("summary", ""))}</strong></a>'
                            f'<p class="muted">{esc(record.get("at", ""))}'
                            f'{" · " + esc(record["attribution"]) if record.get("attribution") else ""}</p></li>')
        entries = ('<ul class="trash-items">' + ''.join(rows) + '</ul>' if rows
                   else '<p class="empty-state">No previous revisions have been recorded for this edition.</p>')
        self.page("Revision history", f'<h1>Revision history</h1><p>{back} · {esc(article_id)} · {esc(language)}</p>{entries}')

    def confirm_restore(self, values):
        if values.get("confirm") != "yes":
            raise ValueError("Review the comparison and explicitly confirm restoration.")
        path = self.path_from(values)
        with self.server.write_lock:
            restore(self.repo, path.parent.name, path.stem, values.get("snapshot", ""), values.get("signature", ""))
        self.redirect(article_url(path))

    def health_dashboard(self):
        today = date.today()
        rows = list(self.repo.scan())
        valid = [(path, meta) for path, meta, _, error in rows if not error]
        flags = assess(rows, today=today)
        findings = self.repo.validate()

        def catalog(**filters):
            params = dict(q="", status="", language="", owner="", review="", group="none", sort="title", view="table")
            return "/catalog?" + urlencode({**params, **filters})

        def metric(value, label, href):
            return f'<a class="card metric" href="{esc(href)}"><strong>{value}</strong>{esc(label)}</a>'

        lifecycle = [
            metric(len({path.parent.name for path, meta in valid if meta.get("status") == status}),
                   status.title(), catalog(status=status)) for status in STATUSES
        ]
        lifecycle.append(metric(sum(1 for _ in list_trash(self.repo)), "In Trash", "/trash"))
        coverage = [
            metric(sum(path.stem == language for path, _ in valid), language, catalog(language=language))
            for language in self.repo.config["languages"]
        ]
        maintenance = [
            metric(sum(level == severity for level, _, _ in findings), f"Validation {severity.lower()}s",
                   "/validate?" + urlencode({"severity": severity}))
            for severity in ("Error", "Warning")
        ] + [metric(sum(key in item for item in flags.values()), label, catalog(review=key))
             for key, label in REVIEWS.items()]
        owner_ids = {}
        for path, meta in valid:
            if isinstance(owner := meta.get("owner"), str) and owner.strip():
                owner_ids.setdefault(owner, set()).add(path.parent.name)
        owners = "".join(metric(len(owner_ids[name]), name, catalog(owner=name))
                         for name in sorted(owner_ids, key=str.casefold))
        backup = "No successful backup recorded"
        try:
            backup = date_display(json.loads(self.repo.path("registry", "backup-status.json").read_text())["at"])
        except (OSError, KeyError, ValueError, TypeError):
            pass
        last_release = self.last_publication()
        return (
            f'<section><h2>Maintenance</h2><div class="grid health-metrics">{"".join(maintenance)}</div></section>'
            f'<section><h2>Collection</h2><div class="grid health-metrics">{"".join(lifecycle + coverage)}</div>'
            '<p class="muted">Language and maintenance counts are per edition. Review windows include today.</p></section>'
            + section("Articles by owner", f'<div class="grid health-metrics">{owners}</div>' if owners else "<p>No owners recorded.</p>")
            + f'<section><h2>Recovery and publication</h2><dl><dt>Last successful backup</dt><dd>{esc(backup)}</dd>'
              f'<dt><a href="/publications">Last successful publication</a></dt><dd>{esc(last_release)}</dd></dl></section>'
        )

    def last_publication(self):
        dates = []
        names = self.repo.config.get("publication_destinations", {})
        for name in names if isinstance(names, dict) else ():
            try:
                _, releases = release_history(destination_for(self.repo, name))
                for release in releases:
                    if isinstance(release.get("published_at"), str):
                        dates.append(datetime.fromisoformat(release["published_at"]).astimezone())
            except (OSError, ValueError, TypeError):
                continue
        return date_display(max(dates).isoformat()) if dates else "No successful publication recorded"

    def review_form(self, values):
        path = self.path_from(values)
        saved = path.read_bytes()
        meta, _ = parse_article(saved.decode("utf-8"))
        if meta.get("status") == "retired":
            raise ValueError("Only active editions can be marked as reviewed.")
        previous = meta.get("_kbforge_last_review")
        summary = ""
        if isinstance(previous, dict) and isinstance(outcome := previous.get("outcome"), str) and outcome in OUTCOMES:
            summary = f'<p>Last review {esc(previous.get("at", ""))} · {esc(OUTCOMES[outcome])}</p>'
        options = "".join(f'<option value="{key}">{esc(label)}</option>' for key, label in OUTCOMES.items())
        today = date.today().isoformat()
        suggested = meta.get("review_on", "")
        if not isinstance(suggested, str) or suggested < today:
            suggested = ""
        back = article_url(path)
        self.page("Record review", f"""<h1>Record review</h1><p><a href="{esc(back)}">{esc(meta.get('title', path.parent.name))}</a> · {esc(path.stem)}</p>
{summary}<form class="panel" method="post" action="/review">{self.form_token()}
{hidden("id",path.parent.name)}{hidden("language",path.stem)}{hidden("signature",sha256(saved).hexdigest())}
<p>Save any content changes in the editor first. A review record leaves the content revision unchanged.</p>
<div class="grid"><label>Outcome<select name="outcome" required><option value="">Select an outcome</option>{options}</select></label>
<label>Next review date<input type="date" name="review_on" min="{today}" value="{esc(suggested)}" required></label>
<label>Reviewed by (optional)<input name="attribution" maxlength="160"></label></div>
<div class="actions"><button>Record review</button><a class="button secondary" href="{esc(back)}">Cancel</a></div></form>""")

    def complete_review(self, values):
        path = self.path_from(values)
        with self.server.write_lock:
            record_review(self.repo, path, signature=values.get("signature", ""), next_date=values.get("review_on", ""),
                          outcome=values.get("outcome", ""), attribution=values.get("attribution", "").strip()[:160])
        self.redirect(article_url(path))

    def bulk_editor(self, values):
        raw = values.get("edition", "")
        repo = Repository(self.repo.root)
        paths = bulk.selection(repo, raw)
        chosen = values.get("field", "")
        operation = values.get("operation", "replace")
        text = values.get("value", "")
        action = values.get("action")

        def options(labels, current):
            return "".join(f'<option value="{esc(key)}"{" selected" if key == current else ""}>{esc(label)}</option>'
                           for key, label in labels.items())

        plan = ""
        if action in ("preview", "apply"):
            signature, rows, changes, _ = bulk.build_plan(repo, raw, chosen, operation, text)
            if action == "apply":
                if values.get("confirm") != "yes":
                    raise ValueError("Confirm the preview before applying the metadata change.")
                with self.server.write_lock:
                    count = bulk.apply_bulk(Repository(repo.root), raw, chosen, operation, text, values.get("signature", ""))
                self.page("Bulk edit complete", f'<h1>Bulk edit complete</h1><p>{count} language editions updated.</p>'
                          '<p><a class="button secondary" href="/catalog">Return to catalog</a></p>')
                return
            comparisons = table(("Edition", "Current value", "Proposed value", "Change"),
                                [(f"{title} · {path.parent.name} ({path.stem})",
                                  brief_value(old), brief_value(new), "Update" if changed else "Unchanged")
                                 for path, title, old, new, changed in rows])
            confirmation = ""
            if changes:
                confirmation = f"""<form method="post" action="/bulk" class="panel">{self.form_token()}
{hidden("edition",raw)}{hidden("field",chosen)}{hidden("operation",operation)}{hidden("value",text)}
{hidden("signature",signature)}{checkbox("confirm", f"Apply this change to {len(changes)} language editions", control_id="bulk-confirm")}
<div class="actions"><button name="action" value="apply">Apply metadata change</button>
<a class="button secondary" href="/catalog">Cancel</a></div></form>"""
            plan = f'<section><h2>Preview</h2><p>{len(changes)} of {len(rows)} editions will change.</p>{comparisons}{confirmation}</section>'
        editions = ", ".join(f"{path.parent.name} ({path.stem})" for path in paths)
        self.page("Bulk edit metadata", f"""<h1>Bulk edit metadata</h1>
<p>{len(paths)} selected language editions · {esc(editions)}</p>
<form class="panel" method="post" action="/bulk">{self.form_token()}{hidden("edition",raw)}
<div class="grid"><label>Metadata field<select name="field" required><option value="">Select a field</option>{options(bulk.fields(repo),chosen)}</select></label>
<label>Operation<select name="operation">{options(bulk.MODES,operation)}</select></label></div>
<label>Value<textarea class="bulk-value" name="value" rows="3">{esc(text)}</textarea></label>
<p class="muted">Separate list values with commas or new lines. Use Replace for single values and dates (YYYY-MM-DD). Leave the value empty to clear an optional field.</p>
<div class="actions"><button name="action" value="preview">Preview metadata change</button>
<a class="button secondary" href="/catalog">Cancel</a></div></form>{plan}""")

    def publication_manager(self, values):
        repo = Repository(self.repo.root)
        destinations = repo.config.get("publication_destinations", {})
        policy = publication.publication_policy(repo.config)
        if not isinstance(destinations, dict):
            raise ValueError("Configure named paths under publication_destinations in kbforge.yaml.")
        if not destinations:
            self.page("Publication manager", '<h1>Publication manager</h1><p>No destinations are configured. '
                      'Add named paths under <code>publication_destinations</code> in <code>kbforge.yaml</code>. '
                      'Choose a directory outside the collection.</p>')
            return
        name = values.get("destination") or next(iter(destinations))
        target = destination_for(repo, name)
        current, releases = release_history(target)
        action = values.get("action")
        active = next((row for row in releases if row["release_id"] == current), {})
        pdf = values.get("pdf") == "yes" or (not action and any("pdf" in row for row in active.get("editions", [])))
        api = values.get("api") == "yes" or (not action and "api_version" in active)
        page_url = "/publications?" + urlencode({"destination": name})
        summary = ""
        outcome = ""
        if action == "preview":
            plan = publication.inspect(repo, name, pdf=pdf, api=api)
            summary = self.publication_preview(name, plan, pdf, api, page_url)
        elif action == "publish":
            if values.get("confirm") != "yes":
                raise ValueError("Confirm publishing after reviewing the preflight findings.")
            with self.server.write_lock, id_operation(repo):
                _, release_id, _ = publication.apply(repo, name, pdf=pdf, api=api, expected=values.get("signature", ""))
            outcome = alert(f"Published {release_id}. The new release is active.", "success", role="status")
        elif action in ("preview-rollback", "rollback"):
            chosen = values.get("release", "")
            if action == "preview-rollback":
                _, was_active, _ = rollback_site(repo, name, release_id=chosen)
                if chosen == was_active:
                    raise ValueError("Choose a previous release.")
                confirmation = checkbox("confirm", f"Make release {chosen} active", control_id="rollback-confirm")
                summary = f"""<form class="panel" method="post" action="/publications" data-publication-operation>{self.form_token()}
{hidden("destination",name)}{hidden("release",chosen)}{hidden("current",was_active)}{hidden("target",str(target))}
<h2>Confirm publication rollback</h2><p>Switch from <code>{esc(was_active)}</code> to <code>{esc(chosen)}</code>.
Source articles and revision history stay in place.</p>{confirmation}
<div class="actions"><button name="action" value="rollback">Roll back publication</button>
<a class="button secondary" href="{esc(page_url)}">Cancel</a></div></form>"""
            else:
                if values.get("confirm") != "yes" or not values.get("current") or values.get("target") != str(target):
                    raise ValueError("Review and confirm the rollback for the current destination.")
                with self.server.write_lock:
                    rollback_site(repo, name, release_id=chosen, apply=True, expected_current=values["current"])
                outcome = alert(f"Release {chosen} is active again.", "success", role="status")

        if outcome:
            current, releases = release_history(target)
        destination_options = "".join(
            f'<option value="{esc(key)}"{" selected" if key == name else ""}>{esc(key)}</option>'
            for key in destinations
        )
        outputs = "".join(
            f'<label class="optional-check"><input type="checkbox" name="{key}" value="yes"{" checked" if checked else ""}> {label}</label>'
            for key, label, checked in (("pdf", "Branded PDFs", pdf), ("api", "Published JSON API", api))
        )
        release_rows = []
        for release in releases:
            release_id = release["release_id"]
            try:
                published = date_display(release["published_at"])
            except (ValueError, TypeError, KeyError):
                published = "Unavailable"
            release_rows.append((release_id, "Active" if release_id == current else "Previous",
                                 published, len(release.get("editions", []))))
        previous_options = "".join(f'<option>{esc(row[0])}</option>' for row in release_rows if row[0] != current)
        history = table(("Release", "Status", "Published", "Editions"), release_rows) if release_rows else "<p>No releases yet.</p>"
        rollback = (f"""<form class="toolbar" method="post" action="/publications">{self.form_token()}{hidden("destination",name)}
<label>Previous release<select name="release">{previous_options}</select></label>
<button class="secondary" name="action" value="preview-rollback">Preview rollback</button></form>"""
                    if current and previous_options else "")
        settings = table(("Check", "Policy"), [(label, policy.get(key, "warn").title()) for key, label in (
            ("missing_review_dates", "Missing review dates"), ("overdue_reviews", "Overdue reviews"),
            ("outdated_translations", "Outdated translations"))])
        configuration = ('<div id="publication-governance">' + section("Publication governance",
                         f'{settings}<p>Change <code>publication_policy</code> in <code>{esc(repo.path("kbforge.yaml"))}</code>.</p>') + '</div>')
        self.page("Publication manager", f"""<h1>Publication manager</h1>{outcome}
<form class="toolbar" method="get" action="/publications">
<label>Destination<select name="destination">{destination_options}</select></label><button class="secondary">Open destination</button></form>
<p class="muted collection-location">{esc(target)}</p><p>Active release <strong>{esc(current or "None")}</strong></p>
<form class="panel" method="post" action="/publications" data-publication-operation>{self.form_token()}{hidden("destination",name)}
<h2>Publication outputs</h2><p>HTML and search are included in every release.</p>
<div class="actions">{outputs}</div><div class="actions"><button name="action" value="preview">Run publication preflight</button></div><p role="status" hidden>Building and checking the selected outputs…</p></form>
{summary}{configuration}<section><h2>Release history</h2>{history}{rollback}</section>""")

    def publication_preview(self, name, plan, pdf, api, page_url):
        rows = [(kind.title(), edition["id"], edition["language"], edition["title"],
                 "Translation" if translation else "") for kind, edition, translation in plan.changes]
        changes = table(("Change", "Article ID", "Language", "Title", "Edition"), rows) if rows else "<p>No article changes.</p>"
        items = []
        for level, relative, message in plan.findings:
            path = self.repo.root / relative
            link = ('<a href="#publication-governance">Publication configuration</a>'
                    if relative == "kbforge.yaml" else f'<code>{esc(relative)}</code>')
            if len(Path(relative).parts) == 3 and Path(relative).parts[0] == "articles" and path.is_file():
                link = f'<a href="{esc(article_url(path, "edit"))}">{esc(relative)}</a>'
            items.append(f'<li><strong>{esc(level)}</strong> · {link} · {esc(message)}</li>')
        findings = "<ul>" + "".join(items) + "</ul>" if items else "<p>No blocking findings or advisories.</p>"
        notice = (alert("Publication is blocked. Correct the errors and run preflight again.", "error")
                  if plan.blocked else alert("Preflight passed. Review the proposed release before activating it.", "success"))
        confirmation = "" if plan.blocked else f"""<form class="panel" method="post" action="/publications" data-publication-operation>{self.form_token()}
{hidden("destination",name)}{hidden("signature",plan.signature)}
{hidden("pdf","yes" if pdf else "")}{hidden("api","yes" if api else "")}
{checkbox("confirm", "Activate this release after the verified build succeeds", control_id="publish-confirm")}
<div class="actions"><button name="action" value="publish">Publish release</button>
<a class="button secondary" href="{esc(page_url)}">Cancel</a></div><p role="status" hidden>Verifying and activating the release…</p></form>"""
        return (f'<section><h2>Publication preflight</h2>{notice}'
                + section("Validation findings", findings, expanded=True)
                + section("Article and translation changes", changes, expanded=True)
                + confirmation + "</section>")
