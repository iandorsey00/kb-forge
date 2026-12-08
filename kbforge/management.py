"""Collection management pages for the workspace handler."""

import base64
from dataclasses import dataclass, field
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.parse import urlencode

from .authoring_spec import authoring_spec
from .diagrams import diagram_status
from .importing import (
    MAX_SOURCE, Source, inspect_import, install_import, load_sources, mapped_editions, portable_markdown,
)
from .lifecycle import apply_lifecycle, lifecycle_preview, list_trash
from .publishing import article_url, branded_article, esc, render_body
from .repository import read_mapping


@dataclass
class ImportSession:
    sources: dict
    until: float
    key: str = ""
    options: dict = field(default_factory=dict)
    signature: str = ""
    redirect: str = ""


def hidden(name, value):
    return f'<input type="hidden" name="{esc(name)}" value="{esc(value)}">'


def options(values, current):
    return "".join(f'<option value="{esc(value)}"'
                   f'{" selected" if value == current else ""}>{esc(label)}</option>'
                   for value, label in values)


def table(headers, entries):
    head = "".join(f"<th scope=\"col\">{esc(label)}</th>" for label in headers)
    rows = "".join("<tr>" + "".join(f"<td>{esc(item)}</td>" for item in row) + "</tr>"
                   for row in entries)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table>"


class Management:
    def import_start(self, _):
        self.page("Import article", f"""<h1>Import article</h1>
<p>Select a Markdown file or ZIP up to 16 MiB. To import an article directory, ZIP it or use the command line.</p>
<form class="create-card" data-import-upload action="/import" method="post">
{self.form_token()}{hidden("file_data", "")}{hidden("filename", "")}
<label for="import-file">Source file</label>
<input id="import-file" type="file" accept=".md,.zip" required>
<p role="status" data-import-status></p>
<button type="submit">Inspect source</button><a class="button secondary" href="/catalog">Cancel</a>
<noscript><p>Enable JavaScript to upload here or use the command line.</p></noscript></form>""")

    def import_sessions(self):
        stages = self.server.__dict__.setdefault("import_sessions", {})
        for token in list(stages):
            if stages[token].until < monotonic():
                del stages[token]
        return stages

    def import_progress(self, values):
        with self.server.write_lock:
            stages = self.import_sessions()
            token = values.get("stage", "")
            if values.get("file_data"):
                raw = values["file_data"]
                if len(raw) > (MAX_SOURCE * 4 // 3 + 4):
                    raise ValueError("Choose a file up to 16 MiB.")
                data = base64.b64decode(raw, altchars=b"-_", validate=True)
                token = token_urlsafe(24)
                sources = load_sources(filename=values.get("filename", ""), data=data)
                while len(stages) >= 3:
                    del stages[next(iter(stages))]
                stages[token] = ImportSession(sources, monotonic() + 1800)
            if token not in stages:
                raise ValueError("This import has expired. Open Import article and upload the source again.")
            session = stages[token]
            if values.get("action") == "cancel":
                del stages[token]
                self.redirect("/catalog")
                return
            if session.redirect:
                self.redirect(session.redirect)
                return
            if values.get("action") == "confirm":
                if values.get("confirm") != "yes" or not session.signature:
                    raise ValueError("Review the import and select the confirmation checkbox.")
                try:
                    plan = install_import(self.repo, session.sources[session.key], expected=session.signature,
                                          separate=values.get("separate") == "yes", **session.options)
                except ValueError as error:
                    self.render_import(token, session, {}, notice=str(error))
                    return
                first = next(iter(plan.editions))
                session.redirect = article_url(self.repo.article_path(plan.article_id, first))
                session.sources.clear()
                session.options.clear()
                self.redirect(session.redirect)
                return
            self.render_import(token, session, values)

    def render_import(self, token, session, values, notice=""):
        source_key = values.get("source", session.key or next(iter(session.sources)))
        if source_key not in session.sources:
            raise ValueError("Select an article from the ZIP.")
        source = session.sources[source_key]
        corrections = dict(session.options.get("corrections", {})) if source_key == session.key else {}
        form_errors = []
        for index, (name, data) in enumerate(source.editions.items()):
            if values.get("previous_source") != source_key or f"metadata_{index}" not in values:
                continue
            raw = values[f"metadata_{index}"]
            body = values.get(f"body_{index}", "").replace("\r\n", "\n").replace("\r", "\n")
            try:
                if len(raw.encode("utf-8")) > 65536:
                    raise ValueError("Keep metadata under 64 KiB.")
                metadata = read_mapping(raw)
                for key in ("title", "owner", "language", "type"):
                    metadata[key] = values.get(f"{key}_{index}", "").strip()
                corrections[name] = metadata, body
            except (ValueError, RecursionError) as error:
                form_errors.append((name, str(error)))
        mode = values.get("mode", session.options.get("mode", "new"))
        target = values.get("update_target" if mode == "update" else "preserve_target",
                            session.options.get("target", "")).strip()
        request = {"mode": mode, "target": target, "corrections": corrections}
        with TemporaryDirectory(prefix="kbforge-import-preview-") as staging:
            staged = Path(staging)
            plan = inspect_import(self.repo, source, staged, **request)
            previews = []
            if plan.article_id and not any(level == "Error" for level, _, _ in plan.findings):
                for language, (metadata, body) in plan.editions.items():
                    path = self.repo.article_path(plan.article_id, language)
                    rendered = render_body(self.repo, path, body, lambda _: None, staged=staged)
                    previews.append(branded_article(self.repo, path, article=(metadata, body), rendered=rendered))
        session.key = source_key
        session.options = request
        session.signature = "" if form_errors else plan.signature

        editors = []
        type_options = [("", "Select a type")] + [(kind, obj.get("label", kind))
                                                  for kind, obj in self.repo.templates.items()]
        languages = [("", "Select a language")] + [(lang, lang) for lang in self.repo.config["languages"]]
        for index, (name, contents) in enumerate(source.editions.items()):
            initial = mapped_editions(self.repo, Source({name: contents}, {}), {}, [])[0]
            original, body = corrections[name] if name in corrections else (
                next(iter(initial.values())) if initial else portable_markdown(contents)
            )
            basic = {key: original.get(key, "") for key in ("title", "owner", "language", "type")}
            additional = {key: value for key, value in original.items() if key not in basic}
            metadata_text = json.dumps(additional, ensure_ascii=False, indent=2)
            if any(file == name for file, _ in form_errors):
                metadata_text = values[f"metadata_{index}"]
                basic = {key: values.get(f"{key}_{index}", "") for key in basic}
                body = values[f"body_{index}"]
            editors.append(f"""<details class="create-section"><summary>{esc(name)}</summary>
<div class="create-fields">
<label>Title <input name="title_{index}" value="{esc(basic['title'])}"></label>
<label>Owner <input name="owner_{index}" value="{esc(basic['owner'])}"></label>
<label>Language <select name="language_{index}">{options(languages, basic['language'])}</select></label>
<label>Document type <select name="type_{index}">{options(type_options, basic['type'])}</select></label></div>
<label for="import-metadata-{index}">Additional and custom metadata (JSON)</label>
<textarea id="import-metadata-{index}" name="metadata_{index}" rows="10" spellcheck="false">
{esc(metadata_text)}</textarea>
<label for="import-body-{index}">Markdown</label>
<textarea id="import-body-{index}" name="body_{index}" rows="10">
{esc(body)}</textarea></details>""")
        candidates = {}
        for path, metadata, _, error in self.repo.scan():
            if not error:
                candidates.setdefault(path.parent.name, f"{path.parent.name} · {metadata.get('title', '')}")
        candidate_options = options([("", "Select an article"), *candidates.items()], target if mode == "update" else "")
        modes = [("new", "Import as new"), ("preserve", "Preserve existing ID"), ("update", "Update an existing article")]
        findings = [*plan.findings, *(("Error", file, error) for file, error in form_errors)]
        findings_html = table(("Level", "Edition", "Finding"), findings) if findings else "<p>Validation passed.</p>"
        duplicates = ""
        if plan.duplicates:
            duplicates = "<h2>Possible duplicates</h2>" + table(
                ("Article", "Reason"), [(key, "; ".join(reasons)) for key, reasons in plan.duplicates]
            )
        confirm = ""
        if not form_errors and plan.permitted(separate=True) and not notice:
            separate = (
                '<label><input type="checkbox" name="separate" value="yes" required> Import separately despite the duplicate findings</label>'
                if mode != "update" and plan.duplicates else ""
            )
            confirm = f"""<form method="post" action="/import">
{self.form_token()}{hidden("stage", token)}{hidden("action", "confirm")}
{separate}<label><input type="checkbox" name="confirm" value="yes" required> Confirm this import</label>
<button type="submit">{"Confirm update" if mode == "update" else "Confirm import"}</button></form>"""
        self.page("Preview import", f"""<h1>Preview import</h1>
<p>Proposed ID <strong>{esc(plan.article_id or 'Choose an ID')}</strong>. This preview does not reserve an ID.</p>
{f'<p role="alert">{esc(notice)}</p>' if notice else ''}
<form class="create-card" method="post" action="/import">{self.form_token()}
{hidden("stage", token)}{hidden("previous_source", source_key)}
<div class="create-fields"><label>Source article <select name="source">{options([(item, item) for item in session.sources], source_key)}</select></label>
<label>Import mode <select name="mode">{options(modes, mode)}</select></label>
<label>ID to preserve <input name="preserve_target" value="{esc(target if mode == 'preserve' else '')}" placeholder="Use the source ID"></label>
<label>Article to update <select name="update_target">{candidate_options}</select></label></div>
<p>Review the editions, fix validation findings, then select Refresh preview. An update keeps other editions and takes a snapshot.</p>
{''.join(editors)}
<button type="submit">Refresh preview</button><button type="submit" class="secondary" name="action" value="cancel">Cancel import</button></form>
<h2>Validation</h2>{findings_html}{duplicates}
{confirm}<h2>Rendered editions</h2>{''.join(previews)}""", publication=True)

    def download_authoring_spec(self, values):
        locale = "zh-CN" if values.get("language") == "zh-CN" else "en-US"
        self.send_content(authoring_spec(self.repo, locale), content_type="text/markdown; charset=utf-8",
                          disposition=f'attachment; filename="kbforge-authoring-spec-v1-{locale}.md"')

    def trash_index(self, _):
        rows = []
        for article_id, title, count in list_trash(self.repo):
            query = urlencode({"id": article_id})
            rows.append(f"<li><strong>{esc(title)}</strong> · {esc(article_id)} · {count} editions "
                        f'<a href="/manage?{esc(query)}&amp;action=restore">Restore</a> · '
                        f'<a href="/manage?{esc(query)}&amp;action=delete">Permanently delete</a></li>')
        self.page("Trash", f"<h1>Trash</h1><p>Trashed articles remain in collection backups.</p>"
                  f"{'<ul>' + ''.join(rows) + '</ul>' if rows else '<p>Trash is empty.</p>'}")

    def manage_article(self, values):
        article_id = values.get("id", "")
        action = values.get("action", "")
        plan = lifecycle_preview(self.repo, article_id, action)
        labels = {"trash": "Move to trash", "restore": "Restore article", "delete": "Permanently delete",
                  "retire": "Retire article", "reassign": "Assign next article ID"}
        assets = ", ".join(plan["assets"]) or "None"
        references = table(("Article", "Language", "Reference"),
                           [(key, language, ", ".join(kinds)) for key, language, kinds in plan["incoming"]])
        published = ", ".join(plan["publications"]) or "None detected"
        incomplete = (f'<p>Some editions could not be checked for links: {esc(", ".join(plan["unreadable"]))}.</p>'
                      if plan["unreadable"] else "")
        changes = (f'<p>Proposed new ID <strong>{esc(plan["new_id"])}</strong>. Files to update:</p><ul>'
                   + "".join(f"<li>{esc(file)}</li>" for file in plan["changes"]) + "</ul>"
                   if plan["new_id"] else "")
        self.page(labels[action], f"""<h1>{labels[action]}</h1>
<p>Article ID <strong>{esc(article_id)}</strong></p>
{table(("Language", "Title", "Status"), plan["editions"])}
<p>Assets · {esc(assets)}</p><h2>Incoming references</h2>
{references if plan["incoming"] else '<p>None detected.</p>'}{incomplete}{changes}
<p>Active managed publications · {esc(published)}</p>
<p>Existing published copies retain their content. Republish managed destinations or replace distributed static exports as needed.</p>
<p>{"References will be updated where supported." if action == "reassign" else "Incoming references remain unchanged."}
The old ID stays reserved.</p>
<form method="post" action="/manage">{self.form_token()}{hidden("id", article_id)}{hidden("action", action)}
{hidden("signature", plan["signature"])}
<label><input type="checkbox" name="confirm" value="yes" required> I confirm this collection change</label>
<button type="submit">{labels[action]}</button>
<a class="button secondary" href="{'/trash' if action in ('restore', 'delete') else '/catalog'}">Cancel</a></form>""")

    def manage_confirm(self, values):
        if values.get("confirm") != "yes":
            raise ValueError("Review and explicitly confirm this action.")
        with self.server.write_lock:
            action = values.get("action", "")
            article_id = apply_lifecycle(self.repo, values.get("id", ""), action, values.get("signature", ""))
        if action in ("restore", "reassign", "retire"):
            path = next(iter(sorted(self.repo.path("articles", article_id).glob("*.md"))))
            self.redirect(article_url(path))
        else:
            self.redirect("/trash")

    def diagnostics(self, _):
        result = diagram_status(smoke=self.command == "POST")
        fields = "".join(f"<dt>{esc(name)}</dt><dd><pre>{esc(value)}</pre></dd>" for name, value in result.items())
        self.page("Diagram diagnostics", f"""<h1>Diagram diagnostics</h1><dl>{fields}</dl>
<p>Windows uses Chrome in Program Files or the current user's installation. On macOS use Chrome in Applications.
Linux can use Chrome or Chromium on PATH. Install Node.js 22.12 or later and run npm ci with the KB Forge lockfile.</p>
<p>Persist local paths in the local settings file above using the keys node, chrome, and dependencies. Restart the workspace after changing them.</p>
<form method="post" action="/diagnostics">{self.form_token()}<button>Run offline rendering checks</button></form>""")
